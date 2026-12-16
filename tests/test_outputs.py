"""Requested output files, and the one reminder when a turn ends without writing them."""
import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

from lumacode import outputs
from lumacode.daemon import Session


def test_requested_outputs():
    assert outputs.requested_outputs("Write brief.md: the answer in five bullets first") == ["brief.md"]
    assert outputs.requested_outputs("Read notes.md and summarise it for Ada") == []
    assert outputs.requested_outputs("Save the memo as out/memo.docx and the deck to deck.pptx") == \
        ["out/memo.docx", "deck.pptx"]
    assert outputs.requested_outputs("fetch https://example.com/page.html then write it up") == []


def test_missing_outputs(tmp_path):
    assert outputs.missing_outputs("Write brief.md now", tmp_path) == ["brief.md"]
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "brief.md").write_text("x")
    assert outputs.missing_outputs("Write brief.md now", tmp_path) == []
    (tmp_path / "plan.md").write_text("x")
    assert outputs.missing_outputs("Create plan.md and draft memo.docx", tmp_path) == ["memo.docx"]


def _fake(tmp_path, stops):
    events, prompts = [], []

    async def emit(kind, data):
        events.append((kind, data))

    async def request(method, params):
        prompts.append(params["prompt"][0]["text"])
        return {"stopReason": stops.pop(0)}
    s = SimpleNamespace(id="s1", meta={"dir": str(tmp_path)}, acp_sid="a1", emit=emit,
                        acp=SimpleNamespace(request=request))
    return s, events, prompts


def test_one_reminder_when_file_missing(tmp_path):
    s, events, prompts = _fake(tmp_path, ["end_turn"])
    stop = asyncio.run(Session._follow_up(s, "Write brief.md with sources", "end_turn"))
    assert stop == "end_turn" and len(prompts) == 1 and "brief.md" in prompts[0]
    assert events == [("notice", {"text": "Asked the model to save brief.md"})]


def test_no_reminder_when_written_or_cancelled(tmp_path):
    (tmp_path / "brief.md").write_text("done")
    s, events, prompts = _fake(tmp_path, [])
    assert asyncio.run(Session._follow_up(s, "Write brief.md", "end_turn")) == "end_turn"
    assert asyncio.run(Session._follow_up(s, "Write other.md", "cancelled")) == "cancelled"
    assert prompts == [] and events == []


def test_refusal_gets_a_note_then_reminder(tmp_path):
    s, events, prompts = _fake(tmp_path, ["end_turn", "end_turn"])
    s.last_deny = ("glob /home", "search outside the project folder")
    stop = asyncio.run(Session._follow_up(s, "Write brief.md", "end_turn"))
    assert stop == "end_turn" and len(prompts) == 2
    assert "was blocked: search outside the project folder" in prompts[0] and "brief.md" in prompts[1]
    assert s.last_deny is None


def test_reviewer_refusal_note_carries_the_reason(tmp_path):
    s, events, prompts = _fake(tmp_path, ["end_turn"])
    s.last_deny, s.sent_back = ("shell in /p: ssh splash", "no such machine was mentioned"), True
    assert asyncio.run(Session._follow_up(s, "Which version of Splash is installed?", "end_turn")) == "end_turn"
    assert len(prompts) == 1 and "no such machine was mentioned" in prompts[0]
    assert events == []  # the refusal already has its own line in the transcript


def test_the_files_a_turn_links_under_its_reply(tmp_path):
    def put(name, age=0):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
        os.utime(p, (1000 - age, 1000 - age))
        return str(p.resolve())
    names = lambda since=900, reply="": [Path(p).name for p in outputs.to_open(tmp_path, since, reply)]
    assert names() == []
    put("tool.py"), put("before.pdf", age=500)
    assert names() == ["tool.py"], "a script is the result when nothing else is"
    put("notes.md"), put("chart.png")
    assert sorted(names()) == ["chart.png", "notes.md"]
    put("my page.html"), put(".luma/render/app.png"), put("attachments/in.docx")
    assert names() == ["my page.html"], "pictures and notes are parts of the page; checks and attachments aren't results"
    assert names(reply="Made `my page.html` from notes.md.") == ["my page.html", "notes.md"]
    put("build/Clock.app/Contents/MacOS/Clock"), put("Timer.app/Contents/MacOS/Timer"), put("Timer.app/Contents/Resources/help.html")
    assert set(names()) == {"Clock.app", "Timer.app", "my page.html"}


def test_a_build_spec_is_not_linked_beside_its_result(tmp_path):
    for name in ("deck.pptx", "deck.json"):
        (tmp_path / name).write_text("x")
    spec = str((tmp_path / "deck.json").resolve())
    names = lambda drop=(): [Path(p).name for p in outputs.to_open(tmp_path, 0, "deck.pptx from deck.json", drop=drop)]
    assert names(drop=[spec]) == ["deck.pptx"], "the spec a tool used for itself is no result link"
    assert names() == ["deck.pptx", "deck.json"]


def test_build_specs_are_kept_out_of_the_files_link(tmp_path):
    events = []

    async def emit(kind, data):
        events.append((kind, data))
    s = SimpleNamespace(id="s1", meta={"dir": str(tmp_path)}, emit=emit, tools={},
                        reply="built deck.pptx", spec_files=[])
    u = {"sessionUpdate": "tool_call", "toolCallId": "c1", "status": "completed",
         "_meta": {"toolName": "deck_build"}, "rawInput": {"spec_path": "deck.json"}}
    asyncio.run(Session.on_notify(s, "session/update", {"update": u}))
    assert s.spec_files == [str((tmp_path / "deck.json").resolve())]
    (tmp_path / "deck.pptx").write_text("x")
    asyncio.run(Session.show_files(s, 0))
    assert events[-1] == ("files", {"files": [str((tmp_path / "deck.pptx").resolve())]})
