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


def _turn(i, text="x" * 400):
    return [{"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": "t", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": f"c{i}", "content": text}]


def test_each_call_only_adds_to_the_last_so_the_cache_holds():
    msgs, cards, prev, sent = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}], [], [], 0
    for i in range(12):
        card = f"{CARD_HEAD} step {i // 4}"
        out = prepare_request({"messages": msgs, "tools": [{}]}, card, cards=cards)["messages"]
        assert out[:len(prev)] == prev and [m for m in out if m not in [{"role": "user", "content": c[2]} for c in cards]] == msgs
        assert prepare_request({"messages": msgs, "tools": [{}]}, card, cards=cards)["messages"] == out  # a retry
        prev, msgs = out, msgs + _turn(i)
    assert [c[2][-1] for c in cards] == ["0", "1", "2"]  # only when it's news


def test_a_far_card_is_repeated_and_a_rewritten_history_starts_again():
    msgs, cards = [{"role": "user", "content": "go"}], []
    place = lambda: prepare_request({"messages": msgs, "tools": [{}]}, CARD, cards=cards)["messages"]
    place()
    msgs = msgs + _turn(1, "word " * 5000)
    assert place()[-1]["content"] == CARD and len(cards) == 2
    msgs = [{"role": "user", "content": "go"}, {"role": "user", "content": "summary so far"}]
    out = place()
    assert len(cards) == 1 and [m["content"] for m in out] == ["go", CARD, "summary so far"]
    msgs = [{"role": "user", "content": "summary"}]
    assert [m["content"] for m in place()] == ["summary", CARD]


def test_two_chats_share_their_opening():
    from lumacode.gateway import shared_first
    from lumacode.memory import CHAT_MARK

    def chat(sid):
        head = f"../../data/sessions/{sid}/qwen-home/"
        return [{"role": "system", "content": f"Rules.\n\n---\n\n--- Context from: {head}HARNESS.md ---\n## User profile\nShort answers.\n{CHAT_MARK}\n"
                 f"project folder /p/{sid}\n## Task state\nnone\n--- End of Context from: {head}HARNESS.md ---\n--- Context from: {head}lang.md ---\nEnglish"},
                {"role": "user", "content": "hi"}]
    a, b = shared_first(chat("1")), shared_first(chat("2"))
    assert a[0] == b[0] and "profile" in a[0]["content"] and "English" in a[0]["content"] and "/p/" not in a[0]["content"]
    assert a[1]["role"] == "user" and "project folder /p/1" in a[1]["content"] and "Task state" in a[1]["content"] and a[2:] == chat("1")[1:]
    assert shared_first([{"role": "user", "content": "hi"}]) == [{"role": "user", "content": "hi"}]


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
