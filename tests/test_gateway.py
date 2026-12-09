import asyncio
import copy
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from lumacode.focus import est_tokens
from lumacode.gateway import CARD_HEAD, Gateway, build_card, parse_sse, prepare_request

FIX = Path(__file__).parent / "fixtures" / "splash_sse_tail.txt"
CARD = build_card("Create app.py printing 2+2 and run it", "write app.py", 3, 14200)


def _body(tools=True):
    b = {"model": "m", "stream": True, "messages": [{"role": "system", "content": "sys"},
                                                    {"role": "user", "content": "hi"}]}
    if tools:
        b["tools"] = [{"type": "function", "function": {"name": "shell"}}]
    return b


def test_focus_appended_last_as_user_without_touching_client():
    body = _body()
    snap = copy.deepcopy(body)
    out = prepare_request(body, CARD, "medium")
    assert body == snap and len(body["messages"]) == 2
    assert out["messages"] is not body["messages"]
    last = out["messages"][-1]
    assert last["role"] == "user" and last["content"].startswith("[Harness reminder")
    assert out["messages"][:-1] == snap["messages"]
    assert out["parallel_tool_calls"] is False
    assert out["stream_options"]["include_usage"] is True
    assert out["reasoning_effort"] == "medium"


def test_no_tools_passes_untouched():
    body = _body(tools=False)
    assert prepare_request(body, CARD, "medium") == body


def test_card_shape_and_size():
    assert CARD.startswith(CARD_HEAD)
    assert "call 3 this turn, context 14K of 72K" in CARD
    long = build_card("x " * 400, "y " * 300, 1, 0)
    assert est_tokens(long) < 120 and est_tokens(CARD) < 120


def test_usage_parsed_from_recorded_sse_tail():
    st = parse_sse(FIX.read_text().splitlines())
    r = st.result(focus_tokens=40)
    assert r["prompt_tokens"] == 34 and r["completion_tokens"] == 52
    assert r["reasoning_tokens"] == 29 and r["cached_tokens"] == 0 and r["focus_tokens"] == 40


def test_unknown_sid_404():
    class D:
        sessions = {}

    async def go():
        async with TestClient(TestServer(Gateway(D()).app())) as c:
            r1 = await c.post("/s/nope/v1/chat/completions", json=_body())
            r2 = await c.get("/s/nope/v1/models")
            return r1.status, r2.status
    assert asyncio.run(go()) == (404, 404)
