"""
The agent's network checks (`apps/agent/net_tools.py`): what is refused, how the programs are
started, and every check against servers of the test itself.
"""

import asyncio
import datetime as dt
import os
import shutil
import ssl
from contextlib import asynccontextmanager

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from apps.agent import net_tools
from apps.agent.agent import agent
from apps.agent.models import ToolCallAudit
from apps.agent.tooling import AgentDeps, ToolRefused

from .conftest import SSH_HOST, requires_ssh

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(not shutil.which("nmap"), reason="the network programs are not installed"),
]


@pytest.mark.parametrize("target", ["-iL", "--script=x", "a b", "a;id", "", "$(id)", "fe80::1%eth0"])
async def test_a_target_is_never_an_option(target):
    with pytest.raises(ToolRefused):
        await net_tools.resolve(target)


@pytest.mark.parametrize("target", ["169.254.169.254", "::ffff:169.254.169.254", "2852039166"])
async def test_cloud_metadata_is_refused(target):
    with pytest.raises(ToolRefused):
        await net_tools.ping(AgentDeps(), target)


@pytest.mark.parametrize("ports", ["0", "70000", "80-22", "22;id", "-sU", "1-", ""])
def test_bad_ports(ports):
    with pytest.raises(ToolRefused):
        net_tools.check_ports(ports)


@pytest.mark.parametrize("network", ["10.0.0.0/8", "2001:db8::/64", "169.254.169.0/24", "web1", "-iL"])
def test_bad_networks(network):
    with pytest.raises(ToolRefused):
        net_tools.check_network(network)


@pytest.mark.skipif(os.geteuid() != 0, reason="needs root to switch to nobody")
async def test_programs_get_no_root_and_no_environment(monkeypatch):
    monkeypatch.setenv("SHELLPAIR_TEST_SECRET", "x")
    assert (await net_tools.run(["id", "-u"]))["output"].strip() == "65534"
    assert (await net_tools.run(["env"]))["output"] == ""


async def test_a_slow_program_is_killed():
    result = await net_tools.run(["sleep", "5"], timeout=1)
    assert result["timed_out"] and result["exit_status"] is None


async def test_ping_traceroute_and_audit():
    ping = await net_tools.ping(AgentDeps(), "127.0.0.1", count=1)
    assert ping["exit_status"] == 0 and "1 received" in ping["output"]
    route = await net_tools.traceroute(AgentDeps(), "127.0.0.1")
    assert route["exit_status"] == 0 and "127.0.0.1" in route["output"]
    assert await ToolCallAudit.objects.filter(tool__in=["ping", "traceroute"]).acount() == 2


async def test_network_scan_runs_with_raw_sockets():
    result = await net_tools.network_scan(AgentDeps(), "127.0.0.1/32")
    assert result["exit_status"] == 0 and "Host is up" in result["output"]


@asynccontextmanager
async def serving(handler, tls: ssl.SSLContext | None = None):
    server = await asyncio.start_server(handler, "127.0.0.1", 0, ssl=tls)
    try:
        yield server.sockets[0].getsockname()[1]
    finally:
        server.close()


async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    path = (await reader.readline()).split()[1]
    while (await reader.readline()).strip():
        pass
    if path == b"/metadata":
        head, body = "302 Found\r\nLocation: http://169.254.169.254/latest/", b""
    elif path == b"/old":
        head, body = "301 Moved\r\nLocation: /new", b""
    else:
        head, body = "200 OK", b"hello " * 1000
    writer.write(
        f"HTTP/1.1 {head}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
        + body
    )
    await writer.drain()
    writer.close()


async def test_port_scan_finds_the_open_port():
    async with serving(answer) as port:
        result = await net_tools.port_scan(AgentDeps(), "127.0.0.1", ports=str(port))
    assert result["exit_status"] == 0 and f"{port}/tcp open" in result["output"]


async def test_port_scan_names_the_service_in_a_second_step():
    async def banner(reader, writer):
        writer.write(b"SSH-2.0-OpenSSH_9.9\r\n")
        await writer.drain()
        writer.close()

    async with serving(banner) as port:
        result = await net_tools.port_scan(
            AgentDeps(), "127.0.0.1", ports=f"22,{port}", service_versions=True
        )
    assert result["open_ports"] == [port]
    assert "OpenSSH" in result["output"] and "Discovered" not in result["output"]


def test_tidy_drops_progress_and_fingerprints():
    raw = (
        "Starting Nmap\nDiscovered open port 80/tcp on x\nPORT STATE\n80/tcp open http?\n"
        "3 services unrecognized despite returning data.\n"
        "==============NEXT SERVICE FINGERPRINT (SUBMIT INDIVIDUALLY)==============\n"
        "SF-Port80-TCP:V=7.95\nSF:abc\nService detection performed. Please report\nNmap done"
    )
    assert net_tools.tidy(raw) == "Starting Nmap\nPORT STATE\n80/tcp open http?\nNmap done"


async def test_a_cut_off_scan_keeps_its_findings(monkeypatch):
    async def fake(argv, timeout=0):
        if "-sV" in argv:
            return {"exit_status": 0, "timed_out": False, "output": "Skipping host x due to host timeout"}
        return {
            "exit_status": None,
            "timed_out": True,
            "output": "Scanning x\nDiscovered open port 22/tcp on x\nDiscovered open port 80/tcp on x\n",
        }

    monkeypatch.setattr(net_tools, "run", fake)
    result = await net_tools.port_scan(AgentDeps(), "127.0.0.1", service_versions=True)
    assert result["open_ports"] == [22, 80] and result["timed_out"] and result["versions_timed_out"]


async def test_http_check_follows_redirects_but_not_to_metadata():
    async with serving(answer) as port:
        base = f"http://127.0.0.1:{port}"
        result = await net_tools.http_check(AgentDeps(), f"{base}/old")
        assert result["status"] == 200 and result["url"] == f"{base}/new"
        assert result["redirects"] == [{"status": 301, "url": f"{base}/old"}]
        assert len(result["body_start"]) == net_tools.BODY_MAX_BYTES
        with pytest.raises(ToolRefused):
            await net_tools.http_check(AgentDeps(), f"{base}/metadata")
    assert "error" in await net_tools.http_check(AgentDeps(), f"{base}/gone")
    with pytest.raises(ToolRefused):
        await net_tools.http_check(AgentDeps(), "file:///etc/passwd")


def self_signed(tmp_path) -> ssl.SSLContext:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=30))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path / "server.pem"
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + cert.public_bytes(serialization.Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    return context


async def test_tls_check_reads_the_certificate(tmp_path, monkeypatch):
    async def ipv4(target):  # "localhost" is ::1 first, the server listens on IPv4
        return "127.0.0.1"

    monkeypatch.setattr(net_tools, "resolve", ipv4)
    async with serving(lambda r, w: w.close(), self_signed(tmp_path)) as port:
        result = await net_tools.tls_check(AgentDeps(), "localhost", port)
    assert result["names"] == ["localhost"] and result["days_left"] in (29, 30)
    assert result["protocol"] == "TLSv1.3"
    assert not result["verified"] and "self" in result["verify_result"]


@requires_ssh
async def test_dns_lookup():
    result = await net_tools.dns_lookup(AgentDeps(), SSH_HOST)
    assert result["exit_status"] == 0 and "NOERROR" in result["output"]


async def test_the_agent_has_the_tools():
    seen = {}

    def model(messages, info):
        returns = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        if returns:
            return ModelResponse(parts=[TextPart(returns[-1].content["output"])])
        seen["tools"] = {t.name for t in info.function_tools}
        seen["instructions"] = info.instructions
        return ModelResponse(parts=[ToolCallPart("ping", {"target": "127.0.0.1", "count": 1})])

    result = await agent.run("ping yourself", model=FunctionModel(model), deps=AgentDeps())

    assert "1 received" in result.output
    assert "## Network checks" in seen["instructions"]
    assert {
        "ping", "traceroute", "dns_lookup", "port_scan", "network_scan", "http_check", "tls_check"
    } <= seen["tools"]
