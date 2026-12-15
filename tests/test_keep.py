"""A build never wipes what someone changed in the file since: it refuses, and the edit tools do the change instead."""
import json
import os

import pytest
from docx import Document
from pptx import Presentation

from lumacode.office import deck, doc, keep, sheet, sheet_edit

DECK = {"title": "Close", "slides": [{"layout": "title", "title": "Close faster"}, {"layout": "bullets", "title": "What changes", "items": ["Start early", "Review daily"]}]}
DOC = {"title": "Memo", "blocks": [{"type": "para", "text": "Approve by 22 December. The close moves on 22 December."}, {"type": "para", "text": "For the finance team."}]}
SHEET = {"title": "Budget", "sheets": [{"name": "Budget", "type": "table", "columns": [{"name": "Month", "type": "text"}, {"name": "Food", "type": "number"}], "rows": [["Jan", 15000], ["Feb", 15000]]}]}


def spec(root, name, d):
    (root / name).write_text(json.dumps(d))
    return name


def copies(root):
    return sorted(p.name for p in (root / ".luma/backups").glob("*")) if (root / ".luma/backups").exists() else []


def test_a_deck_changed_by_hand_is_not_built_over(tmp_path):
    s = spec(tmp_path, "deck.json", DECK)
    assert "backup" not in deck.build(s, "a.pptx", tmp_path)
    r = deck.build(s, "a.pptx", tmp_path)  # untouched, so it may be built again, and the old one is kept
    assert os.path.exists(r["backup"]) and oct((tmp_path / "a.pptx").stat().st_mode)[-3:] == "644"
    p = Presentation(tmp_path / "a.pptx")
    next(x for x in p.slides[0].shapes if x.has_text_frame and "Close faster" in x.text_frame.text).text_frame.text = "By hand"
    p.save(tmp_path / "a.pptx")
    before = (tmp_path / "a.pptx").read_bytes()
    with pytest.raises(ValueError, match="deck_edit"):
        deck.build(s, "a.pptx", tmp_path)
    assert (tmp_path / "a.pptx").read_bytes() == before
    deck.build(s, "b.pptx", tmp_path)  # a fresh version goes to a new name
    deck.deck_edit("a.pptx", [{"op": "replace_text", "slide": "all", "find": "Start early", "replace": "Start on day 1"}], None, tmp_path)
    with pytest.raises(ValueError):  # the spec doesn't know about the edit either
        deck.build(s, "a.pptx", tmp_path)
    assert "By hand" in "".join(x.text_frame.text for x in Presentation(tmp_path / "a.pptx").slides[0].shapes if x.has_text_frame)


def test_a_document_changed_by_hand_is_edited_in_place(tmp_path):
    s = spec(tmp_path, "doc.json", DOC)
    doc.build(s, "m.docx", tmp_path)
    d = Document(tmp_path / "m.docx")
    run = next(r for p in d.paragraphs for r in p.runs if "finance team" in r.text)
    run.text = run.text.replace("finance team", "leadership team")
    d.save(tmp_path / "m.docx")
    with pytest.raises(ValueError, match="doc_revise"):
        doc.build(s, "m.docx", tmp_path)
    r = doc.revise("m.docx", None, [{"find": "22 December", "replace": "5 January", "all": True}], root=tmp_path, track=False)
    text = "\n".join(p.text for p in Document(tmp_path / "m.docx").paragraphs)
    assert r["replaced"] == 2 and text.count("5 January") == 2 and "22 December" not in text and "leadership team" in text
    assert "w:ins" not in Document(tmp_path / "m.docx").element.xml and os.path.exists(r["backup"])


def test_a_workbook_edited_by_another_chat_is_not_built_over(tmp_path):
    s = spec(tmp_path, "b.sheet.json", SHEET)
    sheet.build(s, "b.xlsx", tmp_path)
    sheet_edit.edit("b.xlsx", [{"op": "set", "sheet": "Budget", "cell": "B2", "value": 16000}], None, tmp_path)
    with pytest.raises(ValueError, match="sheet_edit"):
        sheet.build(s, "b.xlsx", tmp_path)
    assert len(copies(tmp_path)) == 1


def test_a_failed_build_leaves_the_old_file(tmp_path, monkeypatch):
    s = spec(tmp_path, "deck.json", DECK)
    deck.build(s, "a.pptx", tmp_path)
    before = (tmp_path / "a.pptx").read_bytes()
    monkeypatch.setattr(deck.slides, "draw", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        deck.build(s, "a.pptx", tmp_path)
    monkeypatch.undo()
    with pytest.raises(RuntimeError), keep.building(tmp_path / "a.pptx", tmp_path) as (tmp, _):
        tmp.write_text("half")
        raise RuntimeError
    assert (tmp_path / "a.pptx").read_bytes() == before and not list(tmp_path.glob(".luma-*"))
    deck.build(s, "a.pptx", tmp_path)
    with pytest.raises(ValueError), keep.building(tmp_path / "a.pptx", tmp_path) as (tmp, _):  # saved by hand meanwhile
        tmp.write_text("new")
        (tmp_path / "a.pptx").write_text("mine")
    assert (tmp_path / "a.pptx").read_text() == "mine"


def test_files_it_never_built_and_a_damaged_record(tmp_path):
    (tmp_path / "a.docx").write_text("theirs")
    with pytest.raises(ValueError):
        keep.guard(tmp_path / "a.docx", tmp_path)
    (tmp_path / ".luma").mkdir()
    (tmp_path / ".luma/built.json").write_text("{oops")
    with pytest.raises(ValueError):
        keep.guard(tmp_path / "a.docx", tmp_path)
    keep.guard(tmp_path / "new.docx", tmp_path)


def test_copies_are_limited_and_kept_apart(tmp_path):
    (tmp_path / "x").mkdir()
    for n in ("a.docx", "a-b.docx", "x/a.docx"):
        (tmp_path / n).write_text("first " + n)
        keep.backup(tmp_path / n, tmp_path)
    assert keep.backup(tmp_path / "a.docx", tmp_path) and len(copies(tmp_path)) == 3  # the same again isn't copied twice
    for i in range(25):
        (tmp_path / "a.docx").write_text(f"v{i}")
        last = keep.backup(tmp_path / "a.docx", tmp_path)
    assert last.read_text() == "v24" and len(copies(tmp_path)) == keep.KEEP + 2
    assert sum("first a-b" in p.read_text() or "first x/a" in p.read_text() for p in (tmp_path / ".luma/backups").iterdir()) == 2


def test_revise_across_formatting_and_twice_in_a_paragraph(tmp_path):
    d = Document()
    p = d.add_paragraph("Close in ")
    p.add_run("March").bold = True
    p.add_run(" 2027, then March again\tend")
    d.add_table(1, 1).cell(0, 0).text = "March"
    d.sections[0].footer.paragraphs[0].text = "Plan for March"
    d.save(tmp_path / "d.docx")
    ch = [{"find": "in March 2027", "replace": "in April 2027", "comment": "why"}, {"find": "March", "replace": "March (new)", "all": True}]
    r = doc.revise("d.docx", "plain.docx", ch, root=tmp_path, track=False)
    e = Document(tmp_path / "plain.docx")
    assert r["replaced"] == 4 and e.paragraphs[0].text == "Close in April 2027, then March (new) again\tend"
    assert e.tables[0].cell(0, 0).text == "March (new)" and e.sections[0].footer.paragraphs[0].text == "Plan for March (new)"
    r = doc.revise("d.docx", "tracked.docx", ch, root=tmp_path)
    x = Document(tmp_path / "tracked.docx").element.xml
    assert r["replaced"] == 4 and x.count("<w:ins ") == 3 and "delText" in x and "backup" not in r
    r = doc.revise("d.docx", None, [{"find": "nowhere", "replace": "x"}], root=tmp_path)
    assert r["not_found"] == ["nowhere"] and not copies(tmp_path)
