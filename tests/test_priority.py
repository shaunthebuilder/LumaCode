"""Your message goes ahead of a goal or loop: its calls wait, and one that's only thinking gives up its place."""
import asyncio
import json
import time
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from lumacode import gateway
from lumacode.gateway import Gateway


def sse(**delta):
    return b"data: " + json.dumps({"choices": [{"index": 0, "delta": delta}]}).encode() + b"\n\n"


def chat(sid, run=False):
    s = SimpleNamespace(id=sid, meta={"dir": "/p", **({"run": {"status": "running"}} if run else {})}, busy=run, turn_t0=None,
                        events_out=[], used_tokens=0)

    async def emit(kind, data):
        s.events_out.append(kind)
    s.emit = emit
    return s


async def kit(order, first):
    """A model that thinks (or writes) slowly for the loop's chat and answers yours at once. first: the loop's first delta."""
    async def answer(req):
        who = (await req.json())["messages"][-1]["content"]
        order.append(who)
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(req)
        if who == "loop":
            for _ in range(30 if order.count("loop") == 1 else 1):
                await resp.write(sse(**first))
                await asyncio.sleep(0.02)
        await resp.write(sse(content=f"{who} done") + b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
        return resp
    app = web.Application()
    app.router.add_post("/v1/chat/completions", answer)
    up = TestServer(app)
    await up.start_server()
    d = SimpleNamespace(sessions={"loop": chat("loop", True), "you": chat("you")})
    gw = Gateway(d, upstream=str(up.make_url("/v1")))
    c = TestClient(TestServer(gw.app()))
    await c.start_server()

    async def say(who):
        async with c.post(f"/s/{who}/v1/chat/completions", json={"stream": True, "messages": [{"role": "user", "content": who}]}) as r:
            return await r.text()
    return gw, d, c, up, say


def run(first, body):
    async def go():
        order = []
        gw, d, c, up, say = await kit(order, first)
        try:
            return await body(gw, d, say, order)
        finally:
            await c.close()
            await up.close()
            await gw.http.close()
            assert gw.gate.busy == 0 and gw.gate.cut is None
    return asyncio.run(go())


def test_a_loop_that_is_thinking_steps_aside_and_still_finishes():
    async def body(gw, d, say, order):
        loop = asyncio.create_task(say("loop"))
        await asyncio.sleep(0.15)
        t0 = time.monotonic()
        mine = await say("you")
        assert time.monotonic() - t0 < 0.3 and "you done" in mine
        assert "loop done" in await loop and order == ["loop", "you", "loop"]
        assert d.sessions["loop"].events_out == ["model_call"]
    run({"reasoning_content": "hm "}, body)


def test_a_loop_that_is_writing_is_left_to_finish():
    async def body(gw, d, say, order):
        loop = asyncio.create_task(say("loop"))
        await asyncio.sleep(0.15)
        await say("you")
        await loop
        assert order == ["loop", "you"]
    run({"content": "x"}, body)


def test_a_loop_waits_while_your_agent_is_between_calls(monkeypatch):
    monkeypatch.setattr(gateway, "YIELD_FOR", 0.6)

    async def body(gw, d, say, order):
        d.sessions["you"].busy = True
        await say("you")
        loop = asyncio.create_task(say("loop"))
        await asyncio.sleep(0.2)
        await say("you")
        assert order == ["you", "you"]
        await loop  # you've gone quiet, perhaps on an approval: it carries on
        assert order[-1] == "loop"
    run({"content": "x"}, body)


def test_only_so_many_interruptions(monkeypatch):
    monkeypatch.setattr(gateway, "MAX_CUTS", 0)

    async def body(gw, d, say, order):
        loop = asyncio.create_task(say("loop"))
        await asyncio.sleep(0.15)
        await say("you")
        await loop
        assert order == ["loop", "you"]
    run({"reasoning_content": "hm "}, body)
