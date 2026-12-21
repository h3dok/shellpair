"""Keep a long-silent event stream alive."""

import asyncio
from collections.abc import AsyncIterator

# A proxy (the Next.js dev server cuts a response after 30 s without a byte) or a load balancer drops
# a connection that stays quiet. The model can be silent for a minute while it thinks or writes a
# long tool call (Anthropic sends the arguments of a tool call in large pieces, not token by token).
HEARTBEAT_SECONDS = 15
# An SSE comment: clients (the AI SDK's included) skip it, a proxy sees traffic.
HEARTBEAT = ": keepalive\n\n"


async def with_heartbeat(
    stream: AsyncIterator[str], interval: float = HEARTBEAT_SECONDS
) -> AsyncIterator[str]:
    """Pass `stream` through, adding a comment line whenever it has been quiet for `interval` s."""
    pending: asyncio.Future | None = None
    try:
        while True:
            if pending is None:
                pending = asyncio.ensure_future(anext(stream))
            done, _ = await asyncio.wait({pending}, timeout=interval)
            if not done:  # still waiting for the next chunk: the wait is not cancelled
                yield HEARTBEAT
                continue
            chunk, pending = pending, None
            try:
                value = chunk.result()
            except StopAsyncIteration:
                return
            yield value
    finally:
        if pending is not None:  # let the cancelled read finish before the stream is closed
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        aclose = getattr(stream, "aclose", None)
        if aclose is not None:
            await aclose()
