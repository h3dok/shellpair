"""
`/ws/sessions/<id>/`: server → client events about one session (see `live.py`); the client sends
nothing. On connect it gets where the session stands:

  {"type": "state", "run_state": "running", "queued": []}
"""

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from . import live, runs
from .models import AgentSession


class SessionConsumer(AsyncJsonWebsocketConsumer):
    session_id = ""

    async def connect(self) -> None:
        user = self.scope["user"]
        self.session_id = self.scope["url_route"]["kwargs"]["session_id"]
        if not user.is_authenticated:
            await self.close(code=4401)
            return
        await runs.sweep()
        state = await self._state()
        if state is None:
            await self.close(code=4404)
            return
        await self.channel_layer.group_add(live.group(self.session_id), self.channel_name)
        await self.accept()
        await self.send_json({"type": "state", "run_state": state[0], "queued": state[1]})

    async def disconnect(self, code: int) -> None:
        if self.session_id:
            await self.channel_layer.group_discard(live.group(self.session_id), self.channel_name)

    async def session_event(self, message: dict) -> None:
        await self.send_json(message["event"])

    @database_sync_to_async
    def _state(self) -> tuple[str, list] | None:
        return (
            AgentSession.objects.filter(pk=self.session_id)
            .values_list("run_state", "queued")
            .first()
        )
