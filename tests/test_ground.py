"""Figures a document carries that no source the model had contains come back with the build result."""
import asyncio
import json

from lumacode import drafts, ground, mcp_http


class Sess:
    def __init__(self, d, latest=""):
        self.meta = {"dir": str(d), "latest": latest}
        self.plan, self.events = [], []

    async def emit(self, kind, data):
        self.events.append((kind, data))


def call(s, name, args):
    r = asyncio.run(mcp_http.handle(s, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                        "params": {"name": name, "arguments": args}}))
    assert not r["result"]["isError"], r
    return json.loads(r["result"]["content"][0]["text"])


def project(tmp, notes, spec, name="memo.json"):
    (tmp / "notes.md").write_text(notes)
    (tmp / name).write_text(json.dumps(spec))
    return name


def memo(text):
    return {"title": "Decision memo", "blocks": [{"type": "heading", "level": 1, "text": "Recommendation"},
                                                 {"type": "para", "text": text}]}


def test_a_memo_with_figures_no_source_has(tmp_path):
    name = project(tmp_path, "Close took 11 days in October. The vendor quote is 40,000 dollars.",
                   memo("Close fell to 11 days. The quote is 40,000 dollars. Phase two needs 1.2M, decided by "
                        "20 December 2026."))
    r = call(Sess(tmp_path, "Write a decision memo from notes.md."), "doc_build", {"spec_path": name, "out_path": "memo.docx"})
    assert r["ungrounded"] == ["1.2M", "20 December 2026"]
    assert "1.2M" in r["note"] and "rebuild" in r["note"]


def test_a_deck_with_figures_no_source_has(tmp_path):
    name = project(tmp_path, "Matching is 33 per cent faster.", {"title": "Onboarding", "slides": [
        {"layout": "title", "title": "Redesign onboarding", "subtitle": "For the leadership team"},
        {"layout": "bullets", "title": "Matching is 33% faster", "items": ["Match", "Query", "Approve"]}]}, "deck.json")
    r = call(Sess(tmp_path, "Make a deck from brief.md."), "deck_build", {"spec_path": name, "out_path": "deck.pptx"})
    assert "ungrounded" not in r  # every figure here came from the brief


def test_a_deck_with_a_number_nobody_gave(tmp_path):
    name = project(tmp_path, "Matching is 33 per cent faster.", {"title": "Onboarding", "slides": [
        {"layout": "bullets", "title": "It pays back in 9.5M", "items": ["Match", "Query", "Approve"]}]}, "deck.json")
    r = call(Sess(tmp_path, "Make a deck from brief.md."), "deck_build", {"spec_path": name, "out_path": "deck.pptx"})
    assert r["ungrounded"] == ["9.5M"]


def test_a_figure_worked_out_from_two_sources_is_grounding():
    corpus = "Attendance was 50 and then 59, on a budget of 40,000."
    assert ground.ungrounded("Attendance rose 18 per cent on a 40,000 budget.", corpus) == []
    assert ground.ungrounded("Attendance rose 25 per cent.", corpus) == ["25 per cent"]


def test_a_draft_with_a_figure_nobody_gave(tmp_path, monkeypatch):
    monkeypatch.setattr(drafts, "voice_faults", lambda d: asyncio.sleep(0, result=[]))
    (tmp_path / "thread.md").write_text("The vendor quote is 40,000 dollars for the first year.")
    r = call(Sess(tmp_path, "Reply to the vendor thread."), "draft",
             {"format": "email", "subject": "Quote", "text": "Thanks for the quote of 40,000 dollars. We can commit "
                                                             "to 180,000 dollars for the whole programme."})
    assert r["ungrounded"] == ["180,000"]


def test_a_build_with_no_sources_is_left_alone(tmp_path):
    name = project(tmp_path, "", memo("Phase two needs 1.2M."), "memo.json")
    (tmp_path / "notes.md").unlink()
    r = call(Sess(tmp_path), "doc_build", {"spec_path": name, "out_path": "memo.docx"})
    assert "ungrounded" not in r and r["blocks"] == 2

def test_every_source_file_is_read_not_just_the_newest(tmp_path):
    import os
    (tmp_path / "a_sales.csv").write_text("region,revenue\nnorth,48500\n")
    (tmp_path / "b_brief.md").write_text("Write a memo.")
    os.utime(tmp_path / "b_brief.md", (4_000_000_000, 4_000_000_000))
    s = Sess(tmp_path)
    s.meta["goal"] = ""
    assert ground.ungrounded("North revenue was 48,500 last year.", ground.corpus(tmp_path, s)) == []


def test_a_long_list_of_source_numbers_is_all_matched():
    corpus = " ".join(str(10000 + i * 7) for i in range(200))
    assert ground.ungrounded("We saw 10700 units.", corpus) == []


def test_what_the_owner_said_earlier_grounds_a_figure(tmp_path, monkeypatch):
    from lumacode import pursue
    monkeypatch.setattr(pursue, "asks", lambda sess: ["Revenue was 61,200 in March"])
    c = ground.corpus(tmp_path, Sess(tmp_path))
    assert "61,200" in c and ground.ungrounded("We made 61,200.", c) == []
