"""
External MCP servers for the agent (Settings → MCP servers; HTTP and SSE only, no local processes).

Safety rules that do not depend on the model or on the server:
- adding a server is the user's decision to trust it, so its calls run without per-call approval;
- tool names are namespaced `mcp_<server>_<tool>`, so a server cannot shadow a built-in tool;
- the server's own instructions are not put into the prompt, and its answers are marked untrusted;
- results are cut at `RESULT_MAX_CHARS`, and every call is written to the audit log;
- a server's tools are not in the prompt until the agent asks for them: each server is a deferred
  capability (`load_capability`), so the prompt carries one catalog line per server instead of
  every tool's schema (a server with a dozen tools is several thousand tokens in every request);
- the backend refuses to connect to the networks in `SHELLPAIR_MCP_BLOCKED_NETWORKS` (cloud metadata
  by default). The address is checked when the connection is made and the connection goes to the
  address that was checked, so a DNS answer that changes between check and connect does not help.
"""

import asyncio
import ipaddress
import json
import re
import socket
import time
from urllib.parse import urlsplit

import httpx2
from django.conf import settings
from pydantic_ai import RunContext
from pydantic_ai.capabilities import Capability
from pydantic_ai.mcp import MCPToolset

from . import memory
from .models import MCPServer
from .tooling import AgentDeps, audit

NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,19}")
TOOL_NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,39}")  # keeps `mcp_<name>_<tool>` under the API's 64
HEADER_NAME_RE = re.compile(r"[A-Za-z0-9-]{1,64}")
# Set by the HTTP client or the MCP protocol itself.
RESERVED_HEADERS = {
    "host", "content-length", "content-type", "accept", "transfer-encoding", "connection",
    "upgrade", "te", "trailer", "mcp-session-id", "mcp-protocol-version", "last-event-id",
}
MAX_HEADERS = 20
MAX_TOOLS = 40  # per server: a long tool list costs context in every request
RESULT_MAX_CHARS = 32 * 1024
PROBE_TIMEOUT = 10  # seconds for the whole test of a server (connect + list tools)
CONNECT_TIMEOUT = 5
CALL_TIMEOUT = 120

CATALOG_NAMES_MAX = 240  # characters of tool names listed in a server's catalog line


class BlockedAddress(Exception):
    """The address is in a network the backend does not connect to."""


# --- Validation and the network guard -------------------------------------------------------


def blocked_networks() -> list:
    nets = []
    for raw in settings.SHELLPAIR_MCP_BLOCKED_NETWORKS:
        raw = raw.strip()
        if raw:
            nets.append(ipaddress.ip_network(raw, strict=False))
    return nets


def check_ip(ip: str) -> None:
    address = ipaddress.ip_address(ip)
    if address.version == 6 and address.ipv4_mapped:  # ::ffff:169.254.169.254 is the same host
        address = address.ipv4_mapped
    for net in blocked_networks():
        if address.version == net.version and address in net:
            raise BlockedAddress(f"{ip} is in a blocked network ({net}).")


def validate_url(url: str) -> str:
    """The cleaned URL, or ValueError with a message for the operator."""
    url = (url or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Use a full http:// or https:// URL.")
    if parts.username or parts.password:
        raise ValueError("Put credentials in a header, not in the URL.")
    try:
        _ = parts.port
    except ValueError:
        raise ValueError("The port is not valid.") from None
    try:
        check_ip(parts.hostname)  # a literal address can be refused right away
    except BlockedAddress as e:
        raise ValueError(str(e)) from None
    except ValueError:
        pass  # a host name: resolved and checked when connecting
    return url


def validate_headers(headers: dict) -> dict[str, str]:
    if not isinstance(headers, dict):
        raise ValueError("Headers must be an object of name: value.")  # noqa: TRY004
    if len(headers) > MAX_HEADERS:
        raise ValueError(f"At most {MAX_HEADERS} headers.")
    clean = {}
    for name, value in headers.items():
        if not isinstance(name, str) or not HEADER_NAME_RE.fullmatch(name):
            raise ValueError(f"Bad header name {name!r}.")
        if name.lower() in RESERVED_HEADERS:
            raise ValueError(f"The {name} header is managed automatically and cannot be set.")
        if not isinstance(value, str) or len(value) > 2000 or re.search(r"[\x00-\x1f\x7f]", value):
            raise ValueError(f"Bad value for header {name}.")
        clean[name] = value
    return clean


async def resolve_allowed(host: str, port: int) -> str:
    """An IP address of `host` that is allowed; refuses when ANY address of it is blocked."""
    try:
        ipaddress.ip_address(host)
        check_ip(host)
        return host
    except ValueError:
        pass
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_STREAM
        )
    except OSError as e:
        raise ConnectionError(f"Cannot resolve {host}: {e}") from None
    addresses = [info[4][0] for info in infos]
    if not addresses:
        raise ConnectionError(f"Cannot resolve {host}.")
    for address in addresses:
        check_ip(address)
    return addresses[0]


class GuardedTransport(httpx2.AsyncBaseTransport):
    """Resolve, check, and connect to the checked address (TLS still verifies the host name)."""

    def __init__(self, verify: bool = True) -> None:
        self._inner = httpx2.AsyncHTTPTransport(verify=verify)

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        host = request.url.host
        ip = await resolve_allowed(host, request.url.port or (443 if request.url.scheme == "https" else 80))
        if ip != host:
            extensions = {**request.extensions, "sni_hostname": host}
            request = httpx2.Request(
                request.method,
                request.url.copy_with(host=ip),
                headers=request.headers,  # keeps the original Host header
                stream=request.stream,
                extensions=extensions,
            )
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def make_http_client(headers: dict[str, str]) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        transport=GuardedTransport(),
        headers=headers,
        follow_redirects=False,
        timeout=httpx2.Timeout(CALL_TIMEOUT, connect=CONNECT_TIMEOUT),
        limits=httpx2.Limits(max_keepalive_connections=0),  # no idle sockets left after a run
    )


def make_toolset(url: str, headers: dict[str, str], **kwargs) -> MCPToolset:
    return MCPToolset(
        url,
        http_client=make_http_client(headers),
        include_instructions=False,  # a server's own instructions are not put in our prompt
        init_timeout=CONNECT_TIMEOUT,
        read_timeout=CALL_TIMEOUT,
        **kwargs,
    )


def reason(e: BaseException) -> str:
    """A short, readable cause (FastMCP wraps errors in exception groups)."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    if isinstance(e, TimeoutError):
        return "timed out"
    text = str(e).strip().splitlines()[0] if str(e).strip() else ""
    return f"{type(e).__name__}: {text}" if text else type(e).__name__


# --- Testing a server -----------------------------------------------------------------------


def _tool_info(tool) -> dict:
    return {
        "name": tool.name,
        "description": (tool.description or "")[:300],
    }


async def probe(url: str, headers: dict[str, str]) -> dict:
    """Connect and list the tools: {ok, message, tools, server}. Never raises."""
    try:
        url = validate_url(url)
        validate_headers(headers)
    except ValueError as e:
        return {"ok": False, "message": str(e), "tools": [], "server": None}
    toolset = make_toolset(url, headers)
    try:
        async with asyncio.timeout(PROBE_TIMEOUT):
            async with toolset:
                tools = await toolset.list_tools()
                info = getattr(toolset, "server_info", None)
    except Exception as e:  # noqa: BLE001 - whatever went wrong is the answer
        return {"ok": False, "message": reason(e), "tools": [], "server": None}
    server = None
    if info is not None:
        server = {"name": getattr(info, "name", None), "version": getattr(info, "version", None)}
    return {
        "ok": True,
        "message": f"Connected; {len(tools)} tool{'s' if len(tools) != 1 else ''}.",
        "tools": [_tool_info(t) for t in tools],
        "server": server,
    }


# --- Per-run toolsets -----------------------------------------------------------------------


def limit_result(result, max_chars: int = RESULT_MAX_CHARS):
    """Cut a tool result that is too long for the context; short ones pass through unchanged."""
    text = result if isinstance(result, str) else json.dumps(result, default=str, ensure_ascii=False)
    if len(text) <= max_chars:
        return result
    return text[:max_chars] + f"\n… result truncated ({len(text)} characters in all)"


def _wrap(server: MCPServer, headers: dict[str, str], tool_names: list[str]):
    """One server as a toolset: only the listed tools that are not turned off, audit, prefix."""
    keep = set(tool_names) - set(server.disabled_tools or [])

    async def process_tool_call(ctx: RunContext[AgentDeps], call_tool, name: str, args: dict):
        started = time.monotonic()
        error = None
        try:
            return limit_result(await call_tool(name, args))
        except BaseException as e:
            error = e
            raise
        finally:
            await audit(
                ctx.deps, f"mcp:{server.name}:{name}",
                {"args": json.dumps(args, default=str, ensure_ascii=False)[:2000]},
                exit_status=0 if error is None else 1,
                duration_ms=int((time.monotonic() - started) * 1000),
            )

    toolset = make_toolset(server.url, headers, process_tool_call=process_tool_call)
    return (
        toolset.filtered(lambda ctx, tool_def: tool_def.name in keep)
        .prefixed(f"mcp_{server.name}")
    )


async def _preflight(server: MCPServer, headers: dict[str, str]) -> tuple[list[str], str | None]:
    """(usable tool names, problem). A server that does not answer is skipped for this run."""
    toolset = make_toolset(server.url, headers)
    try:
        async with asyncio.timeout(PROBE_TIMEOUT):
            async with toolset:
                tools = await toolset.list_tools()
    except Exception as e:  # noqa: BLE001
        return [], reason(e)
    names = sorted(t.name for t in tools if TOOL_NAME_RE.fullmatch(t.name))
    return names[:MAX_TOOLS], None


async def _load_servers() -> list[MCPServer]:
    return [s async for s in MCPServer.objects.filter(enabled=True)]


def _catalog_line(server: MCPServer, names: list[str]) -> str:
    """What the agent reads about a server before it loads it: the operator's line and the tools."""
    listed = ", ".join(names)
    if len(listed) > CATALOG_NAMES_MAX:
        listed = listed[:CATALOG_NAMES_MAX].rsplit(",", 1)[0] + ", …"
    about = (server.description or "").strip()
    return f"{about + ' ' if about else ''}Tools ({len(names)}): {listed}."


def _capability(server: MCPServer, headers: dict[str, str], names: list[str]) -> Capability:
    """One server as a deferred capability: its tools reach the model only after `load_capability`."""
    shown = sorted(set(names) - set(server.disabled_tools or []))
    return Capability(
        id=f"mcp_{server.name}",
        description=_catalog_line(server, shown),
        toolsets=[_wrap(server, headers, names)],
        defer_loading=True,
    )


async def capabilities_for() -> tuple[list[Capability], str]:
    """
    The enabled MCP servers as deferred capabilities for one run, and the prompt text about
    them. Servers are checked in parallel first; one that is down is left out and reported, so a
    dead server does not stop the whole chat.
    """
    servers = await _load_servers()
    if not servers:
        return [], ""
    headers = [s.get_headers() for s in servers]
    results = await asyncio.gather(*(_preflight(s, h) for s, h in zip(servers, headers, strict=True)))
    capabilities, problems = [], []
    for server, hdrs, (names, problem) in zip(servers, headers, results, strict=True):
        if problem:
            problems.append(
                f"- `{server.name}` is not reachable right now ({problem}). Its tools are not "
                "available in this run: tell the operator, and carry on without it."
            )
        elif not (names := [n for n in names if n not in set(server.disabled_tools or [])]):
            problems.append(f"- `{server.name}` is connected but has no tools turned on.")
        else:
            capabilities.append(_capability(server, hdrs, names))
    text = memory.rule("mcp") + ("\n\nNot available:\n" + "\n".join(problems) if problems else "")
    return capabilities, text
