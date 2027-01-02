"""Finished text goes to the user as a draft card: nothing on disk, one card per text, changed in place."""
import asyncio
import json

import pytest

from lumacode import drafts, mcp_http


class Sess:
    def __init__(self, d="/nonexistent"):
        self.meta, self.plan, self.events = {"dir": str(d)}, [], []

    async def emit(self, k, data):
        self.events.append((k, data))


def draft(s, **args):
    m = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "draft", "arguments": args}}
    r = asyncio.run(mcp_http.handle(s, m))["result"]
    return r["content"][0]["text"] if r["isError"] else json.loads(r["content"][0]["text"])


MAIL = "Hi Sam,\n\nCan you send the file by Thursday 12 March? I need it for the board.\n\nThanks,\nAda"


def test_a_draft_is_an_event_and_no_file(tmp_path):
    s = Sess(tmp_path)
    r = draft(s, text=MAIL, format="email", subject="Q3 file", to="Sam")
    assert r == {"id": "d1", "version": 1, "note": r["note"]}
    (kind, ev), = s.events
    assert kind == "draft" and ev["text"] == MAIL and (ev["id"], ev["v"], ev["subject"], ev["to"]) == ("d1", 1, "Q3 file", "Sam")
    assert ev["words"] == 19 and ev["notes"] == [] and list(tmp_path.iterdir()) == []


def test_faults_are_named_and_length_is_not_one():
    r = draft(Sess(), text="I hope this email finds you well — quick one. Please do not hesitate to ask.", format="email")
    joined = " ".join(r["fix"])
    assert "dash" not in joined and "hope this email finds you" in joined and "greeting" in joined and "subject" in joined
    assert "fix" not in draft(Sess(), text="Sam,\n\n" + "We agreed the plan. " * 120, format="email", subject="Plan")
    assert "fix" not in draft(Sess(), text="Ship it on Friday.", format="message")


def test_a_change_keeps_what_the_call_leaves_out():
    s = Sess()
    draft(s, text=MAIL, format="email", subject="Q3 file", to="Sam")
    r = draft(s, id="d1", text=MAIL.replace("Thursday", "**Friday**"))
    assert (r["id"], r["version"]) == ("d1", 2)
    ev = s.events[-1][1]
    assert ev["subject"] == "Q3 file" and ev["format"] == "email" and "**Friday**" in ev["text"] and len(s.meta["drafts"]) == 1


@pytest.mark.parametrize("second, same", [
    ({"text": "Something else entirely, short.", "subject": "Re: Q3 file", "to": "sam", "format": "email"}, True),
    ({"text": MAIL.replace("board", "audit"), "subject": "Q3 file, needed Thursday", "to": "Sam", "format": "email"}, True),
    ({"text": MAIL.replace("board", "audit")}, True),
    ({"text": MAIL.replace("Sam", "Lee"), "subject": "Q3 file", "to": "Lee", "format": "email"}, False),
    ({"text": "Team, the board met today and agreed the plan for next year.", "format": "message"}, False),
])
def test_without_an_id_a_new_version_is_recognised(second, same):
    s = Sess()
    draft(s, text=MAIL, format="email", subject="Q3 file", to="Sam")
    assert (draft(s, **second)["id"] == "d1") is same


def test_titled_options_stay_apart():
    s, a = Sess(), "We shipped the new search today. It finds what you mean, not what you type."
    assert draft(s, text=a, format="post", title="Option 1")["id"] == "d1"
    assert draft(s, text=a + " Try it.", format="post", title="Option 2")["id"] == "d2"


def test_address_lines_and_fences_leave_the_text():
    s = Sess()
    draft(s, text="```markdown\n**Subject:** Q3 file\nTo: Sam\n\nHi Sam,\nAll good.\n```", format="email")
    ev = s.events[0][1]
    assert (ev["subject"], ev["to"]) == ("Q3 file", "Sam") and ev["text"] == "Hi Sam,\nAll good."
    draft(s, text="To: be honest, it's late.", format="message")
    assert s.events[1][1]["text"].startswith("To: be honest")


def test_bad_input_is_refused():
    assert "text must be" in draft(Sess(), text="  ") and "only the address lines" in draft(Sess(), text="Subject: x", format="email")


def test_recap_and_said_carry_the_newest_text():
    s = Sess()
    draft(s, text=MAIL, format="email", subject="Q3 file", to="Sam")
    draft(s, id="d1", text="Hi Sam,\n\nNever mind.")
    assert "Never mind." in drafts.recap(s.meta) and "board" not in drafts.recap(s.meta) and "[Draft d1, email]\nSubject: Q3 file\nTo: Sam\n" in drafts.said(s.meta)
    assert drafts.recap({}) == ""


def test_small_things_are_mended_without_asking_the_model():
    s = Sess()
    r = draft(s, text="Hi Sam,\n\nIn order to ship — and soon — we need 10–12 days prior to launch.\n\n> their words — kept", format="email", subject="Plan")
    assert "fix" not in r
    assert s.events[0][1]["text"] == "Hi Sam,\n\nTo ship, and soon, we need 10–12 days before launch.\n\n> their words — kept"


def test_faults_are_sent_back_once_a_turn():
    s = Sess()
    bad = "Hi Sam,\n\nPlease do not hesitate to ask."
    assert "fix" in draft(s, text=bad, format="email", subject="Plan")
    assert "fix" not in draft(s, id="d1", text=bad)
    s.turn_since = 5
    assert "fix" in draft(s, id="d1", text=bad)


def test_the_owners_checker_runs_in_the_tool(tmp_path, monkeypatch):
    sc = tmp_path / "skills" / "mine" / "scripts"
    sc.mkdir(parents=True)
    (sc / "check.py").write_text("import sys\nt = sys.stdin.read()\nprint('1 sentence')\nprint('- idiom that does not travel: \"circle back\"\\n- vague: soon')")
    (sc.parent / "SKILL.md").write_text("---\nname: mine\ndescription: x\n---\nBe plain.")
    (tmp_path / "skills.json").write_text(json.dumps({"mine": {"kinds": ["write"], "source": "user"}}))
    (tmp_path / "settings.json").write_text('{"voice_skill": "mine"}')
    monkeypatch.setattr(drafts.config, "DATA", tmp_path)
    assert draft(Sess(), text=MAIL, format="email", subject="Q3")["fix"] == ['idiom that does not travel: "circle back"']
    assert "fix" not in draft(Sess(), text=MAIL, format="post")


def test_a_fix_sends_only_the_words_that_change():
    s = Sess()
    draft(s, text=MAIL, format="email", subject="Q3 file", to="Sam")
    r = draft(s, id="d1", edits=[{"find": "Thursday 12 March", "replace": "Friday 13 March"}])
    assert r["version"] == 2 and s.events[-1][1]["text"] == MAIL.replace("Thursday 12 March", "Friday 13 March")
    assert "isn't in the draft" in draft(s, id="d1", edits=[{"find": "Monday", "replace": "Friday"}]) and len(s.events) == 2
    assert "edits need the id" in draft(s, edits=[{"find": "a", "replace": "b"}])
