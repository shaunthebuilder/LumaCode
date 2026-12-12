"""Requested output files, and the one reminder when a turn ends without writing them."""
import asyncio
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
