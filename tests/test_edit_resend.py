"""Editing your last message: its turn leaves the chat, and the next one starts from before it."""
import asyncio

from lumacode import daemon as dm, memory, pursue
from tests.test_composer import page, serve  # noqa: F401
from tests.test_pursue import Judge, kit  # noqa: F811


def test_rewind_drops_the_last_turn_and_the_agents_view(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "SESSIONS", tmp_path / "sessions")
    monkeypatch.setattr(memory, "log", lambda *a, **k: None)

    async def go():
        d = dm.Daemon(token="ab" * 16)
        s = d.create(str(tmp_path / "p"), "t")
        await s._heard("make the deck", [])
        await s._heard("no, make it blue", [])
        s.acp_sid = "a1"
        s.mcp_waited = True
        await s.rewind()
        kept = [dm._event(l) for l in s.events.read_text().splitlines()]
        assert [e["type"] for e in kept] == ["user", "acp_ended", "notice"], kept
        assert kept[0]["text"] == "make the deck" and kept[2]["text"]
        assert s.acp is None and s.acp_sid is None and not s.mcp_waited, "the model's own view has to go too"
        said = pursue.history(s)
        assert "blue" not in said and "make the deck" in said
        assert s.meta["goal"] == "make the deck", "the goal outlives the turn it started"
        await s.rewind()  # the last message left: nothing to carry forward
        assert "goal" not in s.meta and pursue.history(s) == ""
    asyncio.run(go())


def test_the_edit_button_puts_the_message_back_in_the_box(kit, serve, page):  # noqa: F811
    s, _ = kit([], Judge({}))
    page.goto(serve(s.d))
    page.evaluate("openSession('s1')")
    page.wait_for_function("!document.getElementById('input').disabled")
    page.evaluate("e => onEvent(e)", {"type": "user", "text": "make the deck"})
    page.evaluate("e => onEvent(e)", {"type": "turn_end", "stopReason": "end_turn", "seconds": 12})
    btn = page.locator(".msg.user .re-edit")
    assert btn.count() == 1 and btn.is_visible()
    btn.click()
    assert page.locator("#input").input_value() == "make the deck"
    assert page.evaluate("att.here.rewind") is True
    assert page.evaluate("att.here.note") and page.errors == []