import asyncio
import json
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from lumacode.gateway import (EMPTY_MSG, LOOP_MSG, TEXT_TOOL_MSG, Gate, Gateway, backoff_delays,
                        looping)

RESEARCH = Path(__file__).resolve().parents[2] / "research"


def sse(*deltas, finish="stop"):
    out = []
    for d in deltas:
        out.append({"choices": [{"index": 0, "delta": d, "finish_reason": None}]})
    out.append({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
    out.append({"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    return "".join(f"data: {json.dumps(o)}\n\n" for o in out).encode() + b"data: [DONE]\n\n"


def chunks(text, n=50, key="content"):
    return [{key: text[i:i + n]} for i in range(0, len(text), n)]


class S:
    def __init__(self, prio=0):
        self.meta, self.events = {"priority": prio}, []

    async def emit(self, kind, data):
        self.events.append((kind, data))


class D:
    def __init__(self):
        self.sessions = {"a": S(), "b": S(1)}


async def run(script, body=None, statuses=None):
    """script: list of bytes responses for successive upstream calls; returns (client text, reqs, sess)."""
    reqs, statuses = [], list(statuses or [])

    async def up(r):
        reqs.append(await r.json())
        if statuses:
            return web.Response(status=statuses.pop(0))
        return web.Response(body=script[min(len(reqs) - 1 - 0, len(script) - 1)],
                            content_type="text/event-stream")
    upapp = web.Application()
    upapp.router.add_post("/v1/chat/completions", up)
    async with TestServer(upapp) as us:
        g = Gateway(D(), upstream=str(us.make_url("/v1")))
        waits = []

        async def nosleep(d):
            waits.append(d)
        g.sleep = nosleep
        async with TestClient(TestServer(g.app())) as c:
            b = body or {"model": "m", "stream": True, "messages": [{"role": "user", "content": "hi"}],
                         "tools": [{"type": "function", "function": {"name": "shell"}}]}
            r = await c.post("/s/a/v1/chat/completions", json=b)
            txt = await r.read()
        await g.stop()
        return r.status, txt, reqs, g.d.sessions["a"], waits


def test_looping_detector():
    assert looping("I should check the file again. " * 300)
    prose = "".join(p.read_text() for p in sorted(RESEARCH.glob("*.md")))[:10000]
    assert len(prose) == 10000
    for i in range(1000, 10001, 1000):
        assert not looping(prose[:i])


def test_loop_trips_and_retries():
    loop = sse(*chunks("Wait, let me reconsider the options. ", key="reasoning_content") * 0,
               *chunks("Wait, let me reconsider the options. " * 200, key="reasoning_content"))
    good = sse({"content": "Done."})
    st, txt, reqs, s, _ = asyncio.run(run([loop, good]))
    assert st == 200 and len(reqs) == 2 and reqs[1]["messages"][-1]["content"] == LOOP_MSG
    assert b"Done." in txt and any(k == "stream_guard" for k, _ in s.events)


def test_loop_gives_up_after_two_trips():
    loop = sse(*chunks("again and again and again! " * 300))
    st, txt, reqs, s, _ = asyncio.run(run([loop]))
    assert len(reqs) == 3 and txt.rstrip().endswith(b"data: [DONE]")


def test_prose_stream_passes_byte_identical():
    prose = "".join(p.read_text() for p in sorted(RESEARCH.glob("*.md")))[:10000]
    raw = sse(*chunks(prose))
    st, txt, reqs, s, _ = asyncio.run(run([raw]))
    assert txt == raw and len(reqs) == 1


def test_normal_tool_call_passes_byte_identical():
    raw = sse({"content": "Running it."},
              {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "shell", "arguments": "{}"}}]},
              finish="tool_calls")
    st, txt, reqs, s, _ = asyncio.run(run([raw]))
    assert txt == raw and len(reqs) == 1


def test_empty_stop_retries_once():
    empty = sse({"reasoning_content": "hmm"})
    st, txt, reqs, s, _ = asyncio.run(run([empty, empty]))
    assert len(reqs) == 2 and reqs[1]["messages"][-1]["content"] == EMPTY_MSG


def test_text_tool_call_retries_and_is_not_forwarded():
    bad = sse({"content": '<tool_call>{"name": "shell", "arguments": {"cmd": "ls"}}</tool_call>'})
    good = sse({"content": "ok"})
    st, txt, reqs, s, _ = asyncio.run(run([bad, good]))
    assert len(reqs) == 2 and reqs[1]["messages"][-1]["content"] == TEXT_TOOL_MSG
    assert b"tool_call>" not in txt and b'"ok"' in txt


def test_backoff_then_success_and_give_up():
    good = sse({"content": "hi"})
    st, txt, reqs, s, waits = asyncio.run(run([good], statuses=[503, 502]))
    assert st == 200 and waits == [2, 4] and [k for k, _ in s.events].count("model_wait") == 2
    assert list(backoff_delays()) == [2, 4, 8, 16] + [30] * 19
    st, txt, reqs, s, waits = asyncio.run(run([good], statuses=[503] * 40))
    assert st == 503 and sum(waits) <= 600


def test_gate_orders_interactive_first():
    async def go():
        g, order = Gate(1), []
        await g.acquire(0)

        async def w(name, prio):
            await g.acquire(prio)
            order.append(name)
            g.release()
        ts = [asyncio.create_task(w("bg1", 1)), asyncio.create_task(w("bg2", 1))]
        await asyncio.sleep(0)
        ts.append(asyncio.create_task(w("ui", 0)))
        await asyncio.sleep(0)
        g.release()
        await asyncio.gather(*ts)
        return order, g.busy
    assert asyncio.run(go()) == (["ui", "bg1", "bg2"], 0)
