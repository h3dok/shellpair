"""
Network checks from the ShellPair server itself: ping, traceroute, DNS, port and network scans,
HTTP and TLS. They run in the backend's network namespace, so they see what ShellPair sees, its
WireGuard tunnels included, and need no host.

The model gives values, never a command line or a flag: every program gets an argument list built
here (no shell) from checked values, and runs as `nobody` with an empty environment, so it holds
none of the backend's secrets. Addresses in `SHELLPAIR_MCP_BLOCKED_NETWORKS` (cloud metadata by
default) are refused: a name is resolved here and the program is given the checked address.
"""

import asyncio
import ipaddress
import os
import re
import shutil
import signal
import ssl
import subprocess
import time
from contextlib import suppress
from datetime import UTC, datetime
from typing import Literal

import httpx2
from cryptography import x509
from pydantic_ai import ModelRetry, RunContext

from . import mcp_client, memory
from .tooling import AgentDeps, ToolRefused, audit

TIMEOUT = 120  # seconds, for the slowest check (a scan)
TLS_TIMEOUT = 20
HTTP_TIMEOUT = 20
OUTPUT_MAX_CHARS = 32 * 1024
BODY_MAX_BYTES = 2000
NOBODY = 65534
# A scan of more than this takes longer than a tool call should.
MIN_PREFIX = 22

# A host name; it never starts with "-", so no program takes it for an option.
HOST_RE = re.compile(r"[A-Za-z0-9_]([A-Za-z0-9_.-]{0,252})?")
DNS_NAME_RE = re.compile(r"(?!-)[A-Za-z0-9_*./-]{1,253}")
PORTS_RE = re.compile(r"\d{1,5}(-\d{1,5})?(,\d{1,5}(-\d{1,5})?)*")

RecordType = Literal[
    "A", "AAAA", "CNAME", "MX", "NS", "TXT", "SOA", "SRV", "PTR", "CAA", "DS", "DNSKEY"
]
StartTLS = Literal["", "smtp", "imap", "pop3", "ftp", "ldap", "postgres", "xmpp"]


# --- Checking the values --------------------------------------------------------------------


async def resolve(target: str) -> str:
    """The address to give to a program for `target` (a host name or an IP address)."""
    target = target.strip()
    try:
        ipaddress.ip_address(target)
        valid = "%" not in target  # no IPv6 zone
    except ValueError:
        valid = bool(HOST_RE.fullmatch(target))
    if not valid:
        raise ToolRefused(f"{target!r} is not a host name or an IP address.")
    try:
        return await mcp_client.resolve_allowed(target, 0)
    except (mcp_client.BlockedAddress, ConnectionError) as e:
        raise ToolRefused(str(e)) from e


def check_port(port: int) -> int:
    if not 1 <= port <= 65535:
        raise ToolRefused(f"{port} is not a port.")
    return port


def check_ports(ports: str) -> str:
    ports = ports.replace(" ", "")
    if len(ports) > 500 or not PORTS_RE.fullmatch(ports):
        raise ToolRefused('ports is a list like "22,80,8000-8100".')
    for part in ports.split(","):
        first, _, last = part.partition("-")
        if check_port(int(first)) > check_port(int(last or first)):
            raise ToolRefused(f"The range {part} is backwards.")
    return ports


def check_network(cidr: str) -> str:
    try:
        network = ipaddress.ip_network(cidr.strip(), strict=False)
    except ValueError:
        raise ToolRefused(f"{cidr!r} is not a network like 10.0.0.0/24.") from None
    if network.version != 4 or network.prefixlen < MIN_PREFIX:
        raise ToolRefused(f"Give an IPv4 network of /{MIN_PREFIX} or smaller.")
    for blocked in mcp_client.blocked_networks():
        if blocked.version == 4 and network.overlaps(blocked):
            raise ToolRefused(f"{network} overlaps a blocked network ({blocked}).")
    return str(network)


# --- Running a program ----------------------------------------------------------------------


async def run(argv: list[str], timeout: int = TIMEOUT) -> dict:
    """Start the program (no shell, no environment, not as root) and return what it printed."""
    program = shutil.which(argv[0])
    if program is None:
        raise ToolRefused(f"{argv[0]} is not installed in the backend image; rebuild it.")
    unprivileged = (
        {"user": NOBODY, "group": NOBODY, "extra_groups": []} if os.geteuid() == 0 else {}
    )
    try:
        # Popen in a thread, not asyncio's subprocess: uvloop cannot switch the user.
        process = subprocess.Popen(  # noqa: ASYNC220 (it does not block)
            [program, *argv[1:]],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env={},
            cwd="/",
            start_new_session=True,
            **unprivileged,
        )
    except OSError as e:
        raise ToolRefused(f"{argv[0]} cannot be started: {e}") from e

    def kill() -> None:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)

    timed_out = False
    try:
        try:
            output, _ = await asyncio.to_thread(process.communicate, timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill()
            output, _ = await asyncio.to_thread(process.communicate)
    finally:
        if process.poll() is None:  # the operator stopped the run
            kill()
    text = output.decode(errors="replace")
    return {
        "exit_status": None if timed_out else process.returncode,
        "timed_out": timed_out,
        "output": text[:OUTPUT_MAX_CHARS],
        "output_truncated": len(text) > OUTPUT_MAX_CHARS,
    }


async def _checked_run(
    deps: AgentDeps, tool: str, args: dict, argv: list[str], timeout: int = TIMEOUT
) -> dict:
    started = time.monotonic()
    result = await run(argv, timeout)
    await audit(
        deps,
        tool,
        args,
        exit_status=result["exit_status"],
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    return result


# --- The checks -----------------------------------------------------------------------------


async def ping(deps: AgentDeps, target: str, count: int = 4) -> dict:
    ip = await resolve(target)
    count = max(1, min(count, 20))
    argv = ["ping", "-c", str(count), "-W", "2", ip]
    return await _checked_run(deps, "ping", {"target": target, "count": count}, argv, 60)


async def traceroute(deps: AgentDeps, target: str, tcp_port: int | None = None) -> dict:
    ip = await resolve(target)
    argv = ["mtr", "-r", "-w", "-b", "-c", "5"]
    if tcp_port is not None:
        argv += ["-T", "-P", str(check_port(tcp_port))]
    args = {"target": target, "tcp_port": tcp_port}
    return await _checked_run(deps, "traceroute", args, [*argv, ip])


async def dns_lookup(
    deps: AgentDeps, name: str, record_type: str = "A", server: str = ""
) -> dict:
    name = name.strip()
    if not DNS_NAME_RE.fullmatch(name):
        raise ToolRefused(f"{name!r} is not a DNS name.")
    argv = ["dig", "+time=3", "+tries=2", "+noall", "+comments", "+answer", "+authority"]
    if server:
        argv.append(f"@{await resolve(server)}")
    try:
        ipaddress.ip_address(name)
        argv += ["-x", name]  # an address: its reverse record
    except ValueError:
        argv += ["-q", name, "-t", record_type]
    args = {"name": name, "record_type": record_type, "server": server}
    return await _checked_run(deps, "dns_lookup", args, argv, 30)


# A port that does not answer within a second is filtered; many probes at once make a scan of a
# thousand ports take seconds even then. -v: nmap prints each open port as it finds it, so a scan
# cut short still has its findings.
FIND_PORTS = [
    "nmap", "-sT", "-Pn", "-n", "-v",
    "--max-rtt-timeout", "1s", "--initial-rtt-timeout", "500ms", "--max-retries", "1",
    "--min-parallelism", "500",
]  # fmt: skip
FIND_TIMEOUT = 60
VERSION_TIMEOUT = 90
# What nmap prints besides the result: progress lines, and the fingerprints of services it could
# not name (pages of text that the agent would read for nothing).
NOISE = re.compile(
    r"(Initiating|Completed|Scanning|Discovered open port|Read data files|SF[:-]|=+NEXT SERVICE"
    r"|\d+ services? unrecognized|Service detection performed)"
)


def tidy(output: str) -> str:
    return "\n".join(line for line in output.splitlines() if not NOISE.match(line)).strip()


async def port_scan(
    deps: AgentDeps, target: str, ports: str = "", service_versions: bool = False
) -> dict:
    """In two steps: find the open ports, then (if asked) name what listens on those only."""
    ip = await resolve(target)
    family = ["-6"] if ":" in ip else []
    # -sT: a plain connect scan, which needs no raw sockets and goes through any tunnel.
    find = [*FIND_PORTS, *(["-p", check_ports(ports)] if ports else []), *family, ip]
    started = time.monotonic()
    result = await run(find, FIND_TIMEOUT)
    # Not from the table: a scan that was cut off has none.
    found = re.findall(r"^Discovered open port (\d+)/tcp", result["output"], re.MULTILINE)
    open_ports = sorted({int(port) for port in found})
    result["output"] = tidy(result["output"])
    result["open_ports"] = open_ports
    if service_versions and open_ports:
        versions = await run(
            ["nmap", "-sT", "-Pn", "-n", "-sV", "--version-light", "--host-timeout", f"{VERSION_TIMEOUT - 10}s",
             "-p", ",".join(map(str, open_ports)), *family, ip],
            VERSION_TIMEOUT,
        )  # fmt: skip
        if versions["timed_out"] or "Skipping host" in versions["output"]:
            result["versions_timed_out"] = True  # the open ports above still stand
        else:
            result["output"] = tidy(versions["output"])
    args = {"target": target, "ports": ports, "service_versions": service_versions}
    await audit(
        deps,
        "port_scan",
        args,
        exit_status=result["exit_status"],
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    return result


async def network_scan(deps: AgentDeps, network: str) -> dict:
    network = check_network(network)
    # --privileged: the image gives nmap CAP_NET_RAW, so hosts are found by ARP, ICMP and TCP
    # probes; without it nmap only knocks on ports 80 and 443.
    argv = ["nmap", "--privileged", "-sn", "-PE", "-PS22,80,443,3389", "-PA80", network]
    return await _checked_run(deps, "network_scan", {"network": network}, argv)


async def http_check(deps: AgentDeps, url: str, insecure: bool = False) -> dict:
    try:
        url = mcp_client.validate_url(url)
    except ValueError as e:
        raise ToolRefused(str(e)) from e
    started = time.monotonic()

    def elapsed() -> int:
        return int((time.monotonic() - started) * 1000)

    try:
        # Every request, redirects included, goes through the guard.
        async with (
            asyncio.timeout(HTTP_TIMEOUT),
            httpx2.AsyncClient(
                transport=mcp_client.GuardedTransport(verify=not insecure),
                follow_redirects=True,
                timeout=HTTP_TIMEOUT,
            ) as client,
            client.stream("GET", url) as response,
        ):
            body = b""
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) >= BODY_MAX_BYTES:
                    break
            result = {
                "status": response.status_code,
                "url": str(response.url),
                "redirects": [
                    {"status": r.status_code, "url": str(r.url)} for r in response.history
                ],
                "headers": dict(response.headers),
                "body_start": body[:BODY_MAX_BYTES].decode(errors="replace"),
                "time_ms": elapsed(),
            }
    except mcp_client.BlockedAddress as e:
        raise ToolRefused(str(e)) from e
    except (httpx2.HTTPError, httpx2.InvalidURL, OSError, ssl.SSLError) as e:
        # A failed check is an answer, not a refused call. (TimeoutError is an OSError.)
        result = {"error": f"{type(e).__name__}: {e}"[:500], "time_ms": elapsed()}
    await audit(
        deps,
        "http_check",
        {"url": url, "insecure": insecure},
        exit_status=1 if "error" in result else 0,
        duration_ms=elapsed(),
    )
    return result


def read_certificate(output: str) -> dict | None:
    """What `openssl s_client -showcerts` printed, as facts about the handshake and the leaf."""
    pems = re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", output, re.DOTALL)
    if not pems:
        return None
    cert = x509.load_pem_x509_certificate(pems[0].encode())
    try:
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        san = [str(n.value) for n in names]
    except x509.ExtensionNotFound:
        san = []
    verify = re.search(r"Verify return code: (\d+) \(([^)]*)\)", output)
    protocol = re.search(r"^New, (TLSv[\d.]+|SSLv\d), Cipher is (\S+)", output, re.MULTILINE)
    return {
        "protocol": protocol[1] if protocol else None,
        "cipher": protocol[2] if protocol else None,
        # The chain and the name.
        "verified": bool(verify) and verify[1] == "0",
        "verify_result": verify[2] if verify else None,
        "subject": cert.subject.rfc4514_string(),
        "issuer": cert.issuer.rfc4514_string(),
        "names": san[:100],
        "not_before": cert.not_valid_before_utc.isoformat(),
        "not_after": cert.not_valid_after_utc.isoformat(),
        "days_left": (cert.not_valid_after_utc - datetime.now(UTC)).days,
        "chain_length": len(pems),
    }


async def tls_check(deps: AgentDeps, host: str, port: int = 443, starttls: str = "") -> dict:
    host = host.strip()
    ip = await resolve(host)
    check_port(port)
    address = f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"
    argv = ["openssl", "s_client", "-connect", address, "-showcerts"]
    try:
        ipaddress.ip_address(host)
        argv += ["-noservername", "-verify_ip", host]
    except ValueError:
        argv += ["-servername", host, "-verify_hostname", host]
    if starttls:
        argv += ["-starttls", starttls]
    args = {"host": host, "port": port, "starttls": starttls}
    result = await _checked_run(deps, "tls_check", args, argv, TLS_TIMEOUT)
    certificate = read_certificate(result["output"])
    if certificate is None:
        return {"address": ip, "error": result["output"][-1500:] or "No answer in time."}
    return {"address": ip, **certificate}


# --- The tools ------------------------------------------------------------------------------


async def _tool(check, ctx: RunContext[AgentDeps], *args) -> dict:
    try:
        return await check(ctx.deps, *args)
    except ToolRefused as e:
        raise ModelRetry(str(e)) from e


def register(agent) -> None:
    @agent.instructions
    def _network_rule() -> str:
        return memory.rule("network")

    @agent.tool(name="ping")
    async def _ping(ctx: RunContext[AgentDeps], target: str, count: int = 4) -> dict:
        """
        Ping an address.

        Args:
            target: Host name or IP address.
            count: Packets to send (1-20).
        """
        return await _tool(ping, ctx, target, count)

    @agent.tool(name="traceroute")
    async def _traceroute(
        ctx: RunContext[AgentDeps], target: str, tcp_port: int | None = None
    ) -> dict:
        """
        The route to an address with the loss and latency of every hop (mtr report).

        Args:
            target: Host name or IP address.
            tcp_port: Probe with TCP to this port instead of ICMP (when ICMP is filtered).
        """
        return await _tool(traceroute, ctx, target, tcp_port)

    @agent.tool(name="dns_lookup")
    async def _dns_lookup(
        ctx: RunContext[AgentDeps], name: str, record_type: RecordType = "A", server: str = ""
    ) -> dict:
        """
        Query DNS (dig).

        Args:
            name: Domain name; an IP address gives its reverse record.
            record_type: Record type.
            server: DNS server to ask (empty: the server's own resolver).
        """
        return await _tool(dns_lookup, ctx, name, record_type, server)

    @agent.tool(name="port_scan")
    async def _port_scan(
        ctx: RunContext[AgentDeps], target: str, ports: str = "", service_versions: bool = False
    ) -> dict:
        """
        Which TCP ports of one address are open (nmap connect scan). A port that does not answer
        within a second counts as filtered.

        Args:
            target: Host name or IP address.
            ports: Like "22,80,8000-8100" (empty: the 1000 most common ports).
            service_versions: Also find out what listens on the open ports (a second step; if it
                runs out of time the result says `versions_timed_out`).
        """
        return await _tool(port_scan, ctx, target, ports, service_versions)

    @agent.tool(name="network_scan")
    async def _network_scan(ctx: RunContext[AgentDeps], network: str) -> dict:
        """
        Which addresses of a network are up (no port scan).

        Args:
            network: IPv4 network in CIDR form, /22 or smaller.
        """
        return await _tool(network_scan, ctx, network)

    @agent.tool(name="http_check")
    async def _http_check(ctx: RunContext[AgentDeps], url: str, insecure: bool = False) -> dict:
        """
        GET a URL: status, redirects, headers, the start of the body and the time it took.

        Args:
            url: http:// or https:// URL.
            insecure: Do not verify the certificate (a self-signed one).
        """
        return await _tool(http_check, ctx, url, insecure)

    @agent.tool(name="tls_check")
    async def _tls_check(
        ctx: RunContext[AgentDeps], host: str, port: int = 443, starttls: StartTLS = ""
    ) -> dict:
        """
        The certificate a server presents: names, issuer, validity, days left, whether it
        verifies, and the TLS version.

        Args:
            host: Host name or IP address.
            port: TCP port.
            starttls: For a service that switches to TLS after a plain greeting.
        """
        return await _tool(tls_check, ctx, host, port, starttls)
