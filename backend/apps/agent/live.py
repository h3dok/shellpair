"""
Events to every browser that has a session open (`SessionConsumer`, the `/ws/sessions/<id>/`
WebSocket). The conversation and the agent run are the backend's (`runs.py`); these only tell a
browser that something changed:

  {"type": "run", "state": "running" | "idle" | "waiting" | "interrupted"}
  {"type": "queued", "items": ["..."]}     messages waiting for the run in progress
  {"type": "panes", "panes": [...], "hidden": [...], "attached": [...]}   what is open in the
                                           tab, hidden from or given to the agent changed
  {"type": "hosts"}                        the agent got one more host (`request_host`)
"""

from channels.layers import get_channel_layer


def group(session_id: str) -> str:
    return f"session.{session_id}"


async def publish(session_id: str, event: dict) -> None:
    layer = get_channel_layer()
    if layer is not None:
        await layer.group_send(group(session_id), {"type": "session.event", "event": event})
