"""
SessionHub: owns live SSH connections and terminals for this process.

A terminal belongs to a workspace tab (an agent session) under a key. WebSockets and the agent
only attach to it; a browser disconnect or tab switch never closes it. Each terminal keeps a
scrollback buffer that is replayed on attach.
"""

import asyncio
import contextlib
import logging
import shlex
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import asyncssh

from . import load, ssh
from .shell import PROBE, Shell, TerminalError

log = logging.getLogger(__name__)

SCROLLBACK_BYTES = 512 * 1024
UNUSED_SECONDS = 24 * 60 * 60


def host_of(key: str) -> int:
    """The host of a terminal key: `"7"` and `"7:2"` are terminals on host 7."""
    return int(key.split(":")[0])

# Events delivered to subscribers: ("data", bytes), ("exit", int | None),
# ("agent", {"state": "running" | "idle", "command": str}) or ("load", dict | None), see `load.py`.
Event = tuple[str, object]

@dataclass
class ExecResult:
    exit_status: int | None
    stdout: str
    stderr: str
    truncated: bool
    timed_out: bool
    cwd: str = ""


@dataclass(eq=False)
class TerminalSession:
    id: str
    host_id: int
    # The workspace tab (agent session) it is a tile of, and its key there (`SessionHub.terminal`).
    session_id: str
    key: str
    conn: asyncssh.SSHClientConnection
    process: asyncssh.SSHClientProcess
    scrollback: bytearray = field(default_factory=bytearray)
    subscribers: set[asyncio.Queue[Event]] = field(default_factory=set)
    closed: bool = False
    exit_status: int | None = None
    last_used: float = field(default_factory=time.monotonic)
    load: dict | None = None
    shell: Shell = field(init=False)
    _pump_task: asyncio.Task | None = None
    _setup_task: asyncio.Task | None = None

    def __post_init__(self) -> None:
        self.shell = Shell(emit=self.emit, send=self._send)
        self.shell.listeners.append(self._agent_event)

    def _agent_event(self, state: str, command: str) -> None:
        for q in self.subscribers:
            q.put_nowait(("agent", {"state": state, "command": command}))

    def set_load(self, load: dict | None) -> None:
        self.load = load
        for q in self.subscribers:
            q.put_nowait(("load", load))

    def attach(self) -> tuple[bytes, asyncio.Queue[Event]]:
        """Snapshot + subscribe atomically (no await in between)."""
        queue: asyncio.Queue[Event] = asyncio.Queue()
        self.subscribers.add(queue)
        if self.load is not None and not self.closed:
            queue.put_nowait(("load", self.load))
        if self.closed:
            queue.put_nowait(("exit", self.exit_status))
        elif (run := self.shell.run_state) is not None:
            queue.put_nowait(("agent", {"state": "running", "command": run.command}))
        return bytes(self.scrollback), queue

    def detach(self, queue: asyncio.Queue[Event]) -> None:
        self.subscribers.discard(queue)
        self.last_used = time.monotonic()

    def _send(self, data: bytes) -> None:
        if not self.closed:
            self.process.stdin.write(data)

    def write(self, data: bytes) -> None:
        """Keys typed by the operator."""
        self.shell.operator_input(data)
        self._send(data)

    def resize(self, cols: int, rows: int) -> None:
        if not self.closed:
            self.process.change_terminal_size(cols, rows)

    def emit(self, data: bytes) -> None:
        """Append output to scrollback and fan out to subscribers (also used for mirroring)."""
        self.scrollback += data
        self.last_used = time.monotonic()
        if len(self.scrollback) > SCROLLBACK_BYTES:
            del self.scrollback[: len(self.scrollback) - SCROLLBACK_BYTES]
        for q in self.subscribers:
            q.put_nowait(("data", data))

    async def _pump(self) -> None:
        try:
            while chunk := await self.process.stdout.read(65536):
                self.shell.feed(chunk)
        except (asyncssh.Error, OSError) as e:
            log.info("session %s stream ended: %s", self.id, e)
        finally:
            self.closed = True
            self.shell.close()
            self.exit_status = self.process.exit_status
            for q in self.subscribers:
                q.put_nowait(("exit", self.exit_status))


class SessionHub:
    def __init__(self) -> None:
        self._connections: dict[int, asyncssh.SSHClientConnection] = {}
        self._connect_locks: dict[int, asyncio.Lock] = {}
        # Hosts whose inventory settings changed; may be added from any thread.
        self._stale: set[int] = set()
        # Connections something other than a terminal is using right now (SFTP, a transfer).
        self._leases: dict[asyncssh.SSHClientConnection, int] = {}
        # (session id, terminal key) -> its terminal. The backend owns them: a browser attaches.
        self.terminals: dict[tuple[str, str], TerminalSession] = {}
        self._open_locks: dict[tuple[str, str], asyncio.Lock] = {}
        # The load monitor of each connection that has a terminal.
        self._monitors: dict[asyncssh.SSHClientConnection, asyncio.Task] = {}

    def invalidate(self, host_id: int) -> None:
        """
        Inventory changed (address, credential…): the next session/command reconnects with
        the new settings. Thread-safe; open sessions keep running on their old connection.
        """
        self._stale.add(host_id)

    async def get_connection(self, host_id: int) -> asyncssh.SSHClientConnection:
        """One multiplexed SSH connection per host (PTYs, SFTP, the shell probe)."""
        lock = self._connect_locks.setdefault(host_id, asyncio.Lock())
        async with lock:
            if host_id in self._stale:
                self._stale.discard(host_id)
                old = self._connections.pop(host_id, None)
                if old is not None and not self._in_use(old):
                    old.close()
            conn = self._connections.get(host_id)
            if conn is not None and not conn.is_closed():
                return conn
            target = await ssh.load_target(host_id)
            conn = await ssh.connect(target)
            self._connections[host_id] = conn
            return conn

    @contextlib.asynccontextmanager
    async def lease(self, host_id: int) -> AsyncIterator[asyncssh.SSHClientConnection]:
        """
        The host's connection for work that is not a terminal (SFTP, a transfer). While it is held,
        closing the host's last terminal leaves the connection open.
        """
        conn = await self.get_connection(host_id)
        self._leases[conn] = self._leases.get(conn, 0) + 1
        try:
            yield conn
        finally:
            if self._leases[conn] > 1:
                self._leases[conn] -= 1
            else:
                del self._leases[conn]
                # A connection replaced meanwhile (`invalidate`) was kept open only for us.
                if self._connections.get(host_id) is not conn and not self._in_use(conn):
                    conn.close()

    async def terminal(
        self, session_id: str, key: str, cols: int = 80, rows: int = 24
    ) -> TerminalSession:
        """
        The terminal `key` of a session (a workspace tab), opened if it is not running: `"7"` is
        the first terminal on host 7, the one the agent types into; `"7:2"` … are more on that
        host. The operator's browser and the agent get the same shell by asking for the same key.
        """
        lock = self._open_locks.setdefault((session_id, key), asyncio.Lock())
        async with lock:
            await self._reap()
            found = self.terminals.get((session_id, key))
            if found is not None and not found.closed:
                return found
            if found is not None:  # its shell exited: a new one takes its place
                await self.close(session_id, key)
            host_id = host_of(key)
            conn = await self.get_connection(host_id)
            process = await conn.create_process(
                term_type="xterm-256color", term_size=(cols, rows), encoding=None
            )
            session = TerminalSession(
                id=uuid.uuid4().hex,
                host_id=host_id,
                session_id=session_id,
                key=key,
                conn=conn,
                process=process,
            )
            session._pump_task = asyncio.create_task(session._pump())
            session._setup_task = asyncio.create_task(self._setup(session))
            self.terminals[(session_id, key)] = session
            return session

    async def _setup(self, session: TerminalSession) -> None:
        """Find out what shell this is and teach it the marks the agent needs (see `shell.py`)."""
        try:
            kind, posix = "", False
            with contextlib.suppress(Exception):
                result = await asyncio.wait_for(session.conn.run(PROBE, check=False), 8)
                posix = result.exit_status == 0
                if posix:
                    kind = str(result.stdout or "").strip()
            if kind in ("bash", "zsh"):
                await session.shell.install(kind)
            else:
                await session.shell.learn_prompt()
        except Exception:
            log.exception("terminal %s: shell integration failed", session.id)
        finally:
            session.shell.finish_setup()
        # Not on a device CLI: the probe failed there.
        if posix and session.conn not in self._monitors:
            self._monitors[session.conn] = asyncio.create_task(self._monitor(session.conn))

    async def _monitor(self, conn: asyncssh.SSHClientConnection) -> None:
        """Tell the terminals of a connection the load of their host while there are any."""

        def watching() -> list[TerminalSession]:
            return [t for t in self.terminals.values() if t.conn is conn and not t.closed]

        try:
            async with contextlib.aclosing(load.samples(conn)) as samples:
                async for sample in samples:
                    terminals = watching()
                    if not terminals:
                        break
                    for terminal in terminals:
                        terminal.set_load(sample)
        except (asyncssh.Error, OSError, ValueError) as e:
            log.info("load monitor ended: %s", e)
        finally:
            del self._monitors[conn]
            for terminal in watching():
                terminal.set_load(None)

    def find(self, session_id: str, key: str) -> TerminalSession | None:
        found = self.terminals.get((session_id, key))
        return found if found is not None and not found.closed else None

    def of_session(self, session_id: str) -> list[TerminalSession]:
        return [t for (sid, _), t in self.terminals.items() if sid == session_id and not t.closed]

    async def agent_run(
        self,
        session_id: str | None,
        host_id: int,
        command: str,
        *,
        key: str | None = None,
        timeout: float = 300,
        sudo: bool = False,
        wait: bool = True,
    ) -> ExecResult:
        """
        The agent's command: typed into a terminal of the host in its session (`key`, by default
        the first one), the one the operator sees as a tile, so it shares the shell with them: `cd`, exports and an open
        `configure` mode persist. The terminal is opened when it is not running; nobody has to be
        watching. When it cannot be driven (no bash/zsh marks and no recognizable prompt)
        `TerminalError` says so. `TerminalBusy` is raised when the operator is in the middle of
        something.
        """
        if session_id is None:  # a run without a session has no terminal (and must not get one)
            raise TerminalError("This run has no session tab, so there is no terminal to use.")
        try:
            session = await self.terminal(session_id, key or str(host_id))
        except (ssh.ConnectError, ssh.HostKeyMismatch) as e:
            raise TerminalError(f"The terminal on this host could not be opened: {e}") from e
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(session.shell.ready.wait(), 20)
        if session.closed:
            raise TerminalError("The terminal on this host was just closed; run the command again.")
        if session.shell.mode not in ("marks", "prompt"):
            raise TerminalError(
                "This terminal cannot be driven: its shell prints no prompt marks and no "
                "prompt was recognized. Use read_terminal to see what it shows, or ask the "
                "operator to bring it to a prompt."
            )
        command_line, password = command, None
        if sudo and session.shell.mode == "prompt":
            raise TerminalError("This device has no sudo; run the command without it.")
        if sudo:
            target = await ssh.load_target(host_id)
            if target.username != "root":
                command_line = f"sudo sh -c {shlex.quote(command)}"
                password = target.password or ""
        result = await session.shell.run(
            command_line, timeout=timeout, sudo_password=password, wait=wait
        )
        return ExecResult(
            exit_status=result.exit_status,
            stdout=result.stdout,
            stderr=result.error,
            truncated=result.truncated,
            timed_out=result.timed_out,
            cwd=result.cwd,
        )

    async def close(self, session_id: str, key: str) -> None:
        session = self.terminals.pop((session_id, key), None)
        if session is None:
            return
        session.process.close()
        if session._pump_task:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(session._pump_task, timeout=5)
        # Close the connection once nothing uses it any more.
        conn = session.conn
        if not self._in_use(conn):
            if self._connections.get(session.host_id) is conn:
                del self._connections[session.host_id]
            conn.close()

    async def close_of(self, session_id: str, host_id: int | None = None) -> None:
        """Close the terminals of a session: all of them, or those on one host."""
        for (sid, key), terminal in list(self.terminals.items()):
            if sid == session_id and host_id in (None, terminal.host_id):
                await self.close(sid, key)

    async def _reap(self) -> None:
        """Terminals nobody watched or used for a day are closed (a tab left open somewhere)."""
        now = time.monotonic()
        for (sid, key), terminal in list(self.terminals.items()):
            idle = not terminal.subscribers and terminal.shell.run_state is None
            if idle and now - terminal.last_used > UNUSED_SECONDS:
                await self.close(sid, key)

    def _in_use(self, conn: asyncssh.SSHClientConnection) -> bool:
        return conn in self._leases or any(t.conn is conn for t in self.terminals.values())

    async def close_all(self) -> None:
        for session_id, key in list(self.terminals):
            await self.close(session_id, key)
        for conn in self._connections.values():
            conn.close()
        self._connections.clear()


hub = SessionHub()
