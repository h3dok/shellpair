"""The chat stream gets a comment line when the model is quiet for a while."""

import asyncio

from apps.agent import sse


async def collect(stream) -> list[str]:
    return [chunk async for chunk in stream]


async def test_a_quiet_stream_gets_heartbeats_and_keeps_its_chunks():
    async def slow():
        yield "data: one\n\n"
        await asyncio.sleep(0.35)
        yield "data: two\n\n"

    out = await collect(sse.with_heartbeat(slow(), interval=0.1))
    assert out[0] == "data: one\n\n" and out[-1] == "data: two\n\n"
    assert out.count(sse.HEARTBEAT) >= 2  # silent for 0.35 s at 0.1 s
    assert [c for c in out if c != sse.HEARTBEAT] == ["data: one\n\n", "data: two\n\n"]


async def test_a_busy_stream_gets_none():
    async def busy():
        for i in range(5):
            yield f"data: {i}\n\n"

    out = await collect(sse.with_heartbeat(busy(), interval=5))
    assert out == [f"data: {i}\n\n" for i in range(5)]


async def test_closing_early_closes_the_source():
    closed = []

    async def source():
        try:
            yield "data: a\n\n"
            await asyncio.sleep(10)
            yield "data: b\n\n"
        finally:
            closed.append(True)

    stream = sse.with_heartbeat(source(), interval=0.05)
    assert await anext(stream) == "data: a\n\n"
    assert await anext(stream) == sse.HEARTBEAT  # the source is asleep
    await stream.aclose()
    assert closed == [True]


async def test_an_error_in_the_stream_reaches_the_reader():
    async def broken():
        yield "data: a\n\n"
        raise RuntimeError("boom")

    stream = sse.with_heartbeat(broken(), interval=5)
    assert await anext(stream) == "data: a\n\n"
    try:
        await anext(stream)
    except RuntimeError as e:
        assert str(e) == "boom"
    else:
        raise AssertionError("the error was swallowed")
