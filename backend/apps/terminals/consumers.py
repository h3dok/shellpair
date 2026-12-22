"""
Terminal WebSocket protocol (one WS per terminal tile). The terminal belongs to the backend
(`SessionHub`): it is a pane of a workspace tab, under a key. A socket only attaches to it, and
closing the socket closes nothing; the pane is closed through the session API.

client → server
  text  {"type": "attach", "session_id": "<tab>", "key": "7", "cols": 80, "rows": 24}
                                  attach to the terminal of that pane; it is started when it is
                                  not running (a new tile, a reload after the backend restarted,
                                  Enter after its shell exited)
  text  {"type": "resize", "cols": 120, "rows": 40}
  bytes keyboard input

server → client
  text  {"type": "session", "host_id": 1}                  attached; the scrollback follows
  text  {"type": "exit", "status": 0}                      its shell ended
  text  {"type": "exit", "status": null, "gone": true}     the tab has no such pane
  text  {"type": "agent", "state": "running" | "idle", "command": "..."}   the agent is typing a
                                                                  command into this terminal
  text  {"type": "load", "load": {"cpu": 12, "memory": 41, "load": 0.8}}   the host's load, every
                                  few seconds (percent, percent, load average); null: not known
  text  {"type": "error", "message": "..."}
  bytes terminal output
"""

import asyncio
import contextlib
import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer

from .hub import TerminalSession, hub
from .ssh import ConnectError, HostKeyMismatch


class TerminalConsumer(AsyncWebsocketConsumer):
    session: TerminalSession | None = None
    queue: asyncio.Queue | None = None
    sender: asyncio.Task | None = None

    async def connect(self) -> None:
        if not self.scope["user"].is_authenticated:
            await self.close(code=4401)
            return
        await self.accept()

    async def disconnect(self, code: int) -> None:
        # Detach only: the terminal keeps running for the next viewer and for the agent.
        self._detach()

    async def receive(self, text_data: str | None = None, bytes_data: bytes | None = None) -> None:
        if bytes_data is not None:
            if self.session:
                self.session.write(bytes_data)
            return
        try:
            msg = json.loads(text_data or "{}")
        except json.JSONDecodeError:
            return await self._error("Invalid message")
        handler = {"attach": self._attach, "resize": self._resize}.get(msg.get("type"))
        if handler is None:
            return await self._error(f"Unknown message type: {msg.get('type')!r}")
        await handler(msg)

    async def _attach(self, msg: dict) -> None:
        session_id, key = str(msg.get("session_id") or ""), str(msg.get("key") or "")
        if not await self._is_pane(session_id, key):
            return await self.send(json.dumps({"type": "exit", "status": None, "gone": True}))
        try:
            session = await hub.terminal(
                session_id, key, _dim(msg.get("cols"), 80), _dim(msg.get("rows"), 24)
            )
        except (HostKeyMismatch, ConnectError) as e:
            return await self._error(str(e))
        self._detach()
        self.session = session
        snapshot, self.queue = session.attach()
        await self.send(json.dumps({"type": "session", "host_id": session.host_id}))
        if snapshot:
            await self.send(bytes_data=snapshot)
        self.sender = asyncio.create_task(self._forward(self.queue))

    @database_sync_to_async
    def _is_pane(self, session_id: str, key: str) -> bool:
        from apps.agent.models import AgentSession

        panes = AgentSession.objects.filter(pk=session_id).values_list("panes", flat=True).first()
        return key in (panes or [])

    async def _forward(self, queue: asyncio.Queue) -> None:
        while True:
            kind, payload = await queue.get()
            if kind == "data":
                await self.send(bytes_data=payload)
            elif kind == "agent":
                await self.send(json.dumps({"type": "agent", **payload}))
            elif kind == "load":
                await self.send(json.dumps({"type": "load", "load": payload}))
            else:
                await self.send(json.dumps({"type": "exit", "status": payload}))
                # The shell is over: free the socket, so Enter can attach to a new one.
                self.sender = None
                self._detach()
                return

    async def _resize(self, msg: dict) -> None:
        if self.session:
            self.session.resize(_dim(msg.get("cols"), 80), _dim(msg.get("rows"), 24))

    def _detach(self) -> None:
        if self.sender:
            self.sender.cancel()
            self.sender = None
        if self.session and self.queue:
            self.session.detach(self.queue)
        self.session = self.queue = None

    async def _error(self, message: str) -> None:
        await self.send(json.dumps({"type": "error", "message": message}))


def _dim(value, default: int) -> int:
    with contextlib.suppress(TypeError, ValueError):
        return max(1, min(int(value), 1000))
    return default
