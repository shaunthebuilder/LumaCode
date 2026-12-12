import asyncio
import copy
import re
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from lumacode.focus import est_tokens
from lumacode.gateway import CARD_HEAD, CARD_MAX, Gateway, build_card, go_ahead, parse_sse, prepare_request

FIX = Path(__file__).parent / "fixtures" / "splash_sse_tail.txt"
CARD = build_card("Create app.py printing 2+2 and run it", "write app.py")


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
    assert CARD.startswith(CARD_HEAD) and "Goal: Create app.py" in CARD and "Now: write app.py" in CARD
    assert "Latest from the user" not in CARD and "Now:" not in build_card("g")
    for goal, now, latest in [("x " * 400, "y " * 300, ""), ("x" * 2000, "y" * 1000, "z" * 3000), ("a goal " * 90, "", "w " * 900), ("", "", "")]:
        c = build_card(goal, now, latest)
        assert est_tokens(c) < CARD_MAX and "em dashes" in c and "Goal:" in c


def test_card_gives_no_number_the_model_could_take_as_a_cap():
    """It read "context 75K of 72K" and "call 3 this turn" as limits and dropped work (1212-50f259)."""
    c = build_card("build a game", "add sound", "use any framework")
    assert not re.search(r"\d|budget|context|this turn", c, re.I)


def test_go_ahead_is_only_a_yes():
    for t in ("go ahead", "Yes, go ahead.", "ok", "continue please", "Keep going", "  "):
        assert go_ahead(t), t
    for t in ("make it blue", "go ahead and add sound", "yes but keep it one file", "goal: 60 fps", "Keep going in a loop"):
        assert not go_ahead(t), t


ASKS = ["Build an addictive easy to play game like galactica. 1 file HTML with superb graphics and sound.",
        "Good game. Add many more power ups. The mouse movement and the plane position have a lag.",
        "Keep going in a loop untill you are happy with the results.",
        "I'm removing the constraint that the game must be a single file. You're free to use any framework.", "go ahead"]


def test_card_follows_the_latest_request(tmp_path, monkeypatch):
    from lumacode import daemon, memory
    monkeypatch.setattr(daemon, "SESSIONS", tmp_path / "s")
    monkeypatch.setattr(memory, "PROFILE", tmp_path / "profile.md")
    (tmp_path / "s").mkdir()
    d = daemon.Daemon()
    s = d.create(str(tmp_path / "p"), "t")

    class Acp:
        alive = True

        async def request(self, *a, **k):
            return {"stopReason": "end_turn"}
    s.acp, s.acp_sid, s.mcp_waited = Acp(), "x", True

    async def go():
        cards = []
        for t in ASKS:
            await s._run_prompt(t)
            cards.append(s.gateway_card())
        return cards
    c = asyncio.run(go())
    assert "Latest" not in c[0] and "more power ups" in c[1]
    assert "removing the constraint" in c[3] and c[4] == c[3]  # "go ahead" changes nothing
    assert s.meta["goal"] == ASKS[0]  # the sidebar names the session by it
    st = (tmp_path / "p" / ".luma" / "state.md").read_text()
    assert st.count("Latest request: ") == 1 and "Latest request: I'm removing the constraint" in st and "like galactica" in st
    s.meta["loop"] = "L1"
    asyncio.run(s._run_prompt("[Harness] Make one improvement"))
    assert "[Harness] Make" not in s.gateway_card()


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
