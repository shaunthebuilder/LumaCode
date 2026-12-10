import json
import shutil
from pathlib import Path

import pytest
from pptx import Presentation

from lumacode.office import deck

FIX = Path(__file__).resolve().parents[1] / "eval" / "battery" / "fixtures" / "deck-iterate" / "quarterly.pptx"


@pytest.fixture
def proj(tmp_path):
    shutil.copy(FIX, tmp_path / "q.pptx")
    return tmp_path


def _sig(sl):
    return [(sh.name, sh.text_frame.text if sh.has_text_frame else None) for sh in sl.shapes]


def test_edit_keeps_template(proj):
    before = Presentation(str(proj / "q.pptx"))
    masters = [l.name for m in before.slide_masters for l in m.slide_layouts]
    n0 = len(before.slides)
    ops = [{"op": "set_title", "slide": i, "text": f"Takeaway {i}"} for i in range(1, n0 + 1) if i != 2]
    ops += [{"op": "chart", "slide": 3, "type": "column", "categories": ["Jan", "Feb", "Mar"],
             "series": [{"name": "Revenue", "values": [1.2, 1.4, 1.7]}], "takeaway": "Revenue grew every month"},
            {"op": "add_slide", "after": n0, "title": "Next steps", "items": ["Approve", "Hire"]},
            {"op": "replace_text", "slide": "all", "find": "zzz-not-there", "replace": "x"}]
    r = deck.deck_edit("q.pptx", ops, root=proj)
    assert r["slides"] == n0 + 1 and Path(r["backup"]).is_file()
    assert r["not_found"] and r["not_found"][0]["what"] == "zzz-not-there"
    after = Presentation(str(proj / "q.pptx"))
    assert len(after.slides) == n0 + 1
    assert [l.name for m in after.slide_masters for l in m.slide_layouts] == masters
    s3 = after.slides[2]
    assert any(getattr(s, "has_chart", False) and s.has_chart for s in s3.shapes)
    assert not [s for s in s3.placeholders if s.placeholder_format.idx != 0]
    assert _sig(after.slides[1]) == _sig(before.slides[1])
    assert after.slides[0].shapes.title.text == "Takeaway 1"
    last = after.slides[-1]
    assert last.shapes.title.text == "Next steps" and last.slide_layout.name == "Title and Content"
    assert not any(i["kind"] == "font" for i in deck.check("q.pptx", proj)["issues"])


def test_order_and_errors(proj):
    with pytest.raises(ValueError, match=r"op 1 \(chart\): 3 values for 4 categories"):
        deck.deck_edit("q.pptx", [{"op": "chart", "slide": 3, "type": "bar", "categories": list("abcd"),
                                   "series": [{"name": "x", "values": [1, 2, 3]}]}], root=proj)
    t = [s.shapes.title.text for s in Presentation(str(proj / "q.pptx")).slides]
    r = deck.deck_edit("q.pptx", [{"op": "delete_slide", "slide": 1}, {"op": "notes", "slide": 4, "text": "hi"},
                                  {"op": "move_slide", "slide": 2, "to": 3}], out_path="o.pptx", root=proj)
    assert r["backup"] is None
    got = Presentation(str(proj / "o.pptx")).slides
    assert [s.shapes.title.text for s in got] == [t[2], t[3], t[1]] + t[4:]
    assert got[1].notes_slide.notes_text_frame.text == "hi"


def test_import_no_title_dupes(proj):
    r = deck.deck_import("q.pptx", root=proj)
    assert r["template"] == "own" and "deck_edit" in r["summary"] and r["slide_sizes"]["width_in"] > 0
    for s in json.loads(Path(r["path"]).read_text())["slides"]:
        assert all(deck._norm(x) != deck._norm(s["title"]) for x in s.get("items", []))


LONG = "Quarterly revenue grew fourteen percent as enterprise renewals offset slower new logo growth"


def test_effective_size_title():
    prs = Presentation(str(FIX))
    t = prs.slides[1].shapes.title
    assert deck.effective_font_size(t, t.text_frame.paragraphs[0], None) == 44


def test_long_title_fitted(proj):
    assert len(LONG.split()) == 13
    r = deck.deck_edit("q.pptx", [{"op": "set_title", "slide": 2, "text": LONG}], root=proj)
    assert r["fitted"] and r["fitted"][0]["slide"] == 2
    t = Presentation(str(proj / "q.pptx")).slides[1].shapes.title
    assert all(x.font.size is not None and x.font.size.pt <= 32 for p in t.text_frame.paragraphs for x in p.runs)
    assert not [i for i in deck.check("q.pptx", proj)["issues"] if i["slide"] == 2 and i["kind"] in ("overflow", "collision")]


def test_long_title_unfitted_flagged(proj):
    r = deck.deck_edit("q.pptx", [{"op": "set_title", "slide": 2, "text": LONG}], root=proj, fit=False)
    assert r["fitted"] == []
    assert [i for i in deck.check("q.pptx", proj)["issues"] if i["slide"] == 2 and i["kind"] == "overflow"]
