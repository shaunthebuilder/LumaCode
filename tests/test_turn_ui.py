"""A finished task reads as a result: how long it took, the numbers a click away, the plan on one line."""
import pytest

from tests.test_composer import page, serve  # noqa: F401
from tests.test_pursue import Judge, kit  # noqa: F401

TURN = [
    {"type": "user", "text": "Make the memo"},
    {"type": "plan", "entries": [{"content": "Write", "status": "completed"}, {"content": "Check", "status": "completed"}]},
    *[{"type": "update", "update": {"sessionUpdate": "tool_call", "toolCallId": f"e{i}", "title": "edit", "kind": "edit", "status": "completed",
                                    "rawInput": {"file_path": "/p/memo.md" if i < 4 else "/p/notes.md"}}} for i in range(5)],
    {"type": "update", "update": {"sessionUpdate": "tool_call", "toolCallId": "c1", "kind": "execute", "status": "pending", "rawInput": {"command": "cp memo.md ~/Documents"}}},
    {"type": "ran_for_you", "call": "c1", "action": "save memo.md to ~/Documents", "ok": True, "said": "Saved to ~/Documents/memo.md."},
    {"type": "update", "update": {"sessionUpdate": "tool_call_update", "toolCallId": "c1", "status": "failed"}},
    {"type": "model_call", "prompt_tokens": 20000, "cached_tokens": 19000, "completion_tokens": 900},
    {"type": "turn_end", "stopReason": "end_turn", "seconds": 223.4},
    {"type": "acp_ended", "reason": "idle"},
]


@pytest.fixture
def chat(kit, serve, page):  # noqa: F811
    s, _ = kit([], Judge({}))
    page.goto(serve(s.d))
    page.wait_for_function("state.sessions")
    page.evaluate("state.view = newView(); state.current = { id: 'x', dir: '/p', status: 'active' }; renderHeader(); document.querySelector('.main').classList.remove('at-home')")
    yield page
    assert page.errors == []


def test_a_finished_task(chat):
    for e in TURN:
        chat.evaluate("e => onEvent(e)", e)
    text = chat.locator("#transcript").evaluate("n => n.innerText")
    assert "Done in 3 min 43 s" in text and "Done, as you approved: save memo.md to ~/Documents" in text
    assert "edited 2 files" in text and "failed" not in text
    assert not any(w in text.lower() for w in ("token", "cache", "daemon", "acp", "agent stopped"))
    assert not chat.evaluate("document.getElementById('plan').open") and "2 of 2 done" in chat.evaluate("document.getElementById('plan-count').textContent")
    chat.locator(".turn-line summary").click()
    assert "20" in chat.locator(".turn-line > div").inner_text()


def test_a_long_call_counts_up(chat):
    """A call that runs a while says how long it has been, so it doesn't look stuck."""
    chat.evaluate("e => onEvent(e)", {"type": "update", "update": {"sessionUpdate": "tool_call", "toolCallId": "b1",
                "kind": "execute", "status": "pending", "rawInput": {"command": "swift build"}}})
    assert chat.locator(".msg.tool .st").text_content() == "running"
    chat.evaluate("() => { state.view.tools.get('b1').at -= 75000; tickLive(); }")
    assert chat.locator(".steps-t").inner_text() == "1 min 15 s"
    assert chat.locator(".msg.tool .st").text_content() == "running 1 min 15 s"
    chat.evaluate("e => onEvent(e)", {"type": "update", "update": {"sessionUpdate": "tool_call_update", "toolCallId": "b1", "status": "completed"}})
    assert chat.locator(".steps-t").inner_text() == "" and chat.locator(".msg.tool .st").text_content() == "completed"


def test_a_running_task_says_what_is_usual(chat):
    """While it works, the line says how long it usually takes, so waiting is a choice, not a guess."""
    chat.evaluate("state.current.usual = 95")
    chat.evaluate("e => onEvent(e)", {"type": "update", "update": {"sessionUpdate": "tool_call", "toolCallId": "u1",
                "kind": "execute", "status": "pending", "rawInput": {"command": "swift build"}}})
    assert "usually about 2 min" in chat.locator(".steps-usual").inner_text()
    assert chat.evaluate("() => getComputedStyle(document.querySelector('.steps-usual')).display") != "none"
    chat.evaluate("e => onEvent(e)", {"type": "turn_end", "stopReason": "end_turn", "seconds": 12})
    assert chat.evaluate("() => getComputedStyle(document.querySelector('.steps-usual')).display") == "none"


def test_a_restart_says_so_only_when_it_cut_something_short(chat):
    chat.evaluate("e => onEvent(e)", TURN[0])
    chat.evaluate("e => onEvent(e)", {"type": "acp_ended", "reason": "daemon restart"})
    assert "before this was finished" in chat.locator("#transcript").evaluate("n => n.innerText")


def test_undo_from_the_window(chat):
    chat.evaluate("""() => { window.asked = []; window.api = async (m, p) => { asked.push(m + " " + p);
      return m === "GET" ? { undone: false, files: [{ path: "a.txt", how: "changed", kept: true, since: false, old: "one", new: "two" }] } : { undone: true, done: 1, left: ["b.txt"] }; }; }""")
    chat.evaluate("e => onEvent(e)", {"type": "changes", "turn": 4, "count": 2, "files": [{"path": "a.txt", "how": "changed"}, {"path": "b.txt", "how": "made"}]})
    row = chat.locator(".changes")
    assert "Changed 1 file, made 1" in row.inner_text()
    row.get_by_role("button", name="Review").click()
    chat.locator(".ch-file .dl.add").wait_for()
    assert "- one" in row.inner_text() and "+ two" in row.inner_text()
    row.get_by_role("button", name="Undo").click()
    chat.get_by_text("Left alone, because it has changed since: b.txt").wait_for()
    chat.evaluate("e => onEvent(e)", {"type": "undo", "turn": 4, "undone": True, "done": 1, "left": ["b.txt"]})
    assert row.get_by_role("button", name="Redo").is_visible() and "Undone: changed 1 file" in row.inner_text()
    assert chat.evaluate("asked[0]") == "GET /sessions/x/changes/4" and "POST /sessions/x/changes/4/undo" in chat.evaluate("asked")

def words(t):
    return {"type": "update", "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": t}}}


def test_a_corrected_answer_takes_the_first_ones_place(chat):
    """The second reader: you see the first answer at once, then only the corrected one."""
    seen = lambda: chat.locator("#transcript").evaluate("n => n.innerText")  # noqa: E731
    go = lambda *evs: [chat.evaluate("e => onEvent(e)", e) for e in evs]  # noqa: E731
    go({"type": "user", "text": "When?"}, words("It opened in 2012. " * 40), {"type": "second", "state": "reading"})
    assert "Checking the answer" in seen() and "It opened in 2012." in seen()
    go({"type": "second", "state": "fixing"}, {"type": "second", "state": "changed"}, words("It opened in 2011."), {"type": "turn_end", "stopReason": "end_turn", "seconds": 60})
    t = seen()
    assert "It opened in 2011." in t and "First answer, corrected below" in t and "2012" not in t and "Checking" not in t and "check found" not in t


def test_a_check_changes_only_the_wrong_words(chat):
    step = {"type": "update", "update": {"sessionUpdate": "tool_call", "toolCallId": "z", "title": "Shell", "kind": "execute", "status": "completed", "rawInput": {"command": "date"}}}
    for e in ({"type": "user", "text": "When?"}, words("It opened in **2012**. It is long."), {"type": "second", "state": "reading"}, {"type": "second", "state": "fixing"},
              {"type": "mend", "state": "start"}, step,
              {"type": "mend", "state": "done", "text": "It opened in **2011**. It is long.", "edits": [["**2012**", "**2011**"]], "left": ["the depot"]},
              {"type": "turn_end", "stopReason": "end_turn", "seconds": 60}):
        chat.evaluate("e => onEvent(e)", e)
    a = chat.locator("#transcript > .msg.assistant")  # still in the open, not folded in with the steps
    assert a.count() == 1 and a.locator("strong").inner_text() == "2011"
    t = chat.locator("#transcript").evaluate("n => n.innerText")
    assert "Corrected one thing in the answer" in t and "The check questioned one thing" in t and "Going over it" not in t and "First answer" not in t


def test_an_answer_that_stands_stays_as_it_was(chat):
    for e in ({"type": "user", "text": "When?"}, words("It opened in 2011."), {"type": "second", "state": "reading"}, {"type": "second", "state": "same"},
              {"type": "turn_end", "stopReason": "end_turn", "seconds": 60}):
        chat.evaluate("e => onEvent(e)", e)
    t = chat.locator("#transcript").evaluate("n => n.innerText")
    assert "It opened in 2011." in t and "Checking" not in t and "corrected" not in t
