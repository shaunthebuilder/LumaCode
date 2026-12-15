"""Finding a chat by what was said in it, and the words inside a chat."""
import json
import time

import pytest

from lumacode import search
from tests.test_composer import page, serve  # noqa: F401
from tests.test_pursue import Judge, kit  # noqa: F401
from tests.test_turn_ui import chat  # noqa: F401


def write(p, *events):
    p.write_text("".join(json.dumps(e) + "\n" for e in events))
    return p


def says(t):
    return {"type": "update", "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": t}}}


def test_what_is_found(tmp_path):
    a = write(tmp_path / "a", {"type": "user", "text": "Draft the memo on vendor rebates", "attachments": ["attachments/Q3 rebates.xlsx"]},
              {"type": "update", "update": {"sessionUpdate": "agent_thought_chunk", "content": {"text": "secret plan"}}},
              says("The rebate is "), says("**4.2%** of spend\nthis year."), {"type": "files", "files": ["/p/memo.docx"]}, {"type": "turn_end"})
    b = write(tmp_path / "b", {"type": "user", "text": "spend less time, and rebate nothing"}, {"type": "draft", "subject": "Hello", "text": "Dear Alex"})
    chats = [("b", b), ("a", a)]
    go = lambda q: [(h["id"], h["who"]) for h in search.find(chats, q)]
    assert go("of spend this") == [("a", "Reply")]  # across pieces and a line break
    assert go("rebate spend") == [("b", "You"), ("a", "Reply")]
    assert go("memo.docx") == [("a", "File")] and go("q3 reb") == [("a", "File")] and go("dear alex") == [("b", "Draft")]
    assert go("secret plan") == go("x") == go("") == []
    hit = search.find(chats, "Vendor  Rebates")[0]
    assert hit["find"] == "vendor rebates" and "vendor rebates" in hit["line"]
    write(b, {"type": "user", "text": "now about pelicans"})
    assert go("pelicans") == [("b", "You")] and go("dear alex") == []


def test_a_year_of_chats_is_quick(tmp_path):
    chats = [(str(i), write(tmp_path / str(i), *[says(f"word{i} and more text " * 40), {"type": "user", "text": "go on " * 50}] * 40)) for i in range(150)]
    search.find(chats, "")
    t = time.monotonic()
    assert [h["id"] for h in search.find(chats, "word77 and")] == ["77"]
    assert time.monotonic() - t < 0.5


def test_find_in_a_chat(chat):
    chat.evaluate("e => onEvent(e)", {"type": "user", "text": "budget"})
    chat.evaluate("e => onEvent(e)", says("The **bud**get is fixed.\n\nNo budget, no memo."))
    chat.evaluate("e => onEvent(e)", {"type": "turn_end", "stopReason": "end_turn", "seconds": 3})
    chat.keyboard.press("Meta+f")
    chat.locator("#find-input").fill("Budget")
    count = lambda: chat.locator("#find-count").inner_text()
    assert count() == "1 of 3"
    chat.keyboard.press("Shift+Enter")
    assert count() == "3 of 3" and chat.evaluate("[...CSS.highlights.get('found')].map(String)") == ["budget"] * 3
    chat.locator("#find-input").fill("pelican")
    assert count() == "Not found"
    chat.keyboard.press("Escape")
    assert not chat.locator("#find").is_visible() and chat.evaluate("CSS.highlights.size") == 0
