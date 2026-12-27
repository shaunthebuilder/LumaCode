import asyncio
import json
import shutil
import struct
import zlib
from pathlib import Path

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from pptx import Presentation

from lumacode import mcp_http
from lumacode.office import deck, doc, theme as themes

FIX = Path(__file__).parent / "fixtures"


def png(path, w=40, h=24):
    raw = b"".join(b"\x00" + bytes([200, 100, 60]) * w for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def project(tmp, theme="warm"):
    spec = json.loads((FIX / "doc_all.json").read_text())
    spec["theme"] = theme
    (tmp / "memo.json").write_text(json.dumps(spec))
    png(tmp / "chart.png")
    return spec


class Sess:
    def __init__(self, d, kind):
        self.meta, self.plan, self.events = {"dir": str(d), "kind": kind}, [], []

    async def emit(self, k, data):
        self.events.append((k, data))


def call(s, method, params=None):
    return asyncio.run(mcp_http.handle(s, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}))


@pytest.mark.parametrize("theme", ["blue", "warm", "cool", "mono"])
def test_every_block_every_theme(tmp_path, theme):
    spec = project(tmp_path, theme)
    r = doc.build("memo.json", "memo.docx", tmp_path)
    assert r["blocks"] == len(spec["blocks"])
    d = Document(str(tmp_path / "memo.docx"))
    styles = [p.style.name for p, _ in doc._all_paras(d)]
    assert {"Title", "Heading 1", "Heading 2", "Heading 3", "List Bullet", "List Number", "Quote"} <= set(styles)
    assert len(d.tables) == 3 and len(d.inline_shapes) == 1
    xml = d.element.xml
    assert "TOC \\o" in xml and "NUMPAGES" in d.sections[0].footer._element.xml


def test_check_flags_bad_spec(tmp_path):
    spec = project(tmp_path)
    spec["blocks"] = [{"type": "heading", "level": 1, "text": "Intro"},
                      {"type": "para", "text": "**Fake heading**"},
                      {"type": "para", "text": "Costs rose — sharply. TODO add numbers."},
                      {"type": "heading", "level": 3, "text": "Deep"}]
    (tmp_path / "bad.json").write_text(json.dumps(spec))
    doc.build("bad.json", "bad.docx", tmp_path)
    r = doc.check("bad.docx", tmp_path)
    txt = " ".join(r["issues"])
    assert not r["ok"] and r["pages"] >= 1
    assert "em dash" in txt and "placeholder 'TODO'" in txt and "looks like a heading" in txt and "skips" in txt


def test_validation_errors_are_named(tmp_path):
    (tmp_path / "x.json").write_text(json.dumps({"title": "t", "blocks": [{"type": "table", "columns": ["a"], "rows": [["1", "2"]]}]}))
    with pytest.raises(ValueError, match="block 1 \\(table\\): row 1 has 2 cells"):
        doc.build("x.json", "x.docx", tmp_path)


def test_revise_tracked_changes(tmp_path):
    project(tmp_path)
    doc.build("memo.json", "memo.docx", tmp_path)
    r = doc.revise("memo.docx", "memo-r.docx", [
        {"find": "1.2M for the second", "replace": "1.4M for the second", "comment": "spans runs"},
        {"find": "Audit found no control gaps", "replace": "Audit found one minor gap", "comment": "per audit"},
        {"find": "Retire the shared inbox", "replace": ""},
        {"find": "not in the document", "replace": "x"}], root=tmp_path)
    assert len(r["applied"]) == 3 and r["not_found"] == ["not in the document"]
    d = Document(str(tmp_path / "memo-r.docx"))
    body = d.element.body
    assert len(body.findall(".//" + qn("w:ins"))) == 2 and len(body.findall(".//" + qn("w:del"))) == 3
    ids = [e.get(qn("w:id")) for e in body.iter(qn("w:ins"), qn("w:del"))]
    assert len(set(ids)) == len(ids)
    assert len(list(d.comments)) == 2


def test_doc_import_round_trip(tmp_path):
    spec = project(tmp_path)
    doc.build("memo.json", "memo.docx", tmp_path)
    r = doc.doc_import("memo.docx", tmp_path)
    got = json.loads(Path(r["path"]).read_text())
    assert got["title"] == spec["title"] and r["blocks"]["heading"] == 4
    for k in ("table", "callout", "bullets", "numbered", "image", "toc", "quote", "pagebreak"):
        assert k in r["blocks"], k
    doc.build("memo.doc.json", "again.docx", tmp_path)


def test_deck_import_round_trip(tmp_path):
    shutil.copy(FIX / "deck_all.json", tmp_path / "deck.json")
    png(tmp_path / "photo.png")
    spec = json.loads((tmp_path / "deck.json").read_text())
    for s in spec["slides"]:
        if s.get("path"):
            png(tmp_path / s["path"])
    deck.build("deck.json", "d.pptx", tmp_path)
    a = deck.deck_import("d.pptx", tmp_path)
    one = json.loads(Path(a["path"]).read_text())
    deck.build("d.deck.json", "e.pptx", tmp_path)
    two = json.loads(Path(deck.deck_import("e.pptx", tmp_path)["path"]).read_text())
    assert len(one["slides"]) == len(two["slides"]) == len(Presentation(str(tmp_path / "d.pptx")).slides)
    assert [s["title"] for s in one["slides"]] == [s["title"] for s in two["slides"]]
    assert "Cycle time fell every month of the pilot" in [s["title"] for s in one["slides"]]
    ch = [s for s in one["slides"] if s["layout"] == "chart"]
    orig = [s for s in spec["slides"] if s["layout"] == "chart"]
    assert ch and [se["values"] for se in ch[0]["series"]] == [se["values"] for se in orig[0]["series"]]
    assert ch == [s for s in two["slides"] if s["layout"] == "chart"]


def test_mcp_doc_tools_and_path_escape(tmp_path):
    project(tmp_path)
    s = Sess(tmp_path, "write")
    names = [t["name"] for t in call(s, "tools/list")["result"]["tools"]]
    assert {"doc_build", "doc_revise", "deck_import"} <= set(names)
    assert all(len(d["description"].split()) < 60 for d in mcp_http.TOOL_DEFS)
    r = call(s, "tools/call", {"name": "doc_build", "arguments": {"spec_path": "memo.json", "out_path": "m.docx"}})
    assert not r["result"]["isError"] and s.events[0][1]["kind"] == "docx"
    for name, args in [("doc_check", {"path": "../../etc/passwd"}),
                       ("doc_build", {"spec_path": "memo.json", "out_path": "../evil.docx"}),
                       ("doc_revise", {"path": "m.docx", "out_path": "/tmp/x.docx", "changes": [{"find": "a", "replace": "b"}]}),
                       ("deck_import", {"path": "../x.pptx"})]:
        r = call(s, "tools/call", {"name": name, "arguments": args})
        assert r["result"]["isError"] and "outside" in r["result"]["content"][0]["text"], name
    assert "spec_path" in call(Sess(tmp_path, "build"), "tools/call", {"name": "doc_build", "arguments": {}})["result"]["content"][0]["text"]


def test_numbered_lists_restart_and_styling(tmp_path):
    from docx import Document
    spec = project(tmp_path)
    spec["blocks"] += [{"type": "numbered", "items": ["a", "b"]}, {"type": "para", "text": "x"},
                       {"type": "numbered", "items": ["c", "d"]}]
    (tmp_path / "memo.json").write_text(json.dumps(spec))
    doc.build("memo.json", "out.docx", tmp_path)
    d = Document(str(tmp_path / "out.docx"))
    ids = [p._p.xpath("string(./w:pPr/w:numPr/w:numId/@w:val)") for p in d.paragraphs if p.style.name == "List Number"]
    groups = list(dict.fromkeys(ids))
    assert len(groups) >= 2 and all(groups)
    num = d.part.numbering_part.element
    for g in groups:
        assert num.xpath(f'string(./w:num[@w:numId="{g}"]/w:lvlOverride/w:startOverride/@w:val)') == "1"
    assert not d.styles["Title"].element.xpath("./w:pPr/w:pBdr")
    foot = d.sections[0].footer.paragraphs[0]._p
    assert all(r.xpath("string(./w:rPr/w:sz/@w:val)") == "18" for r in foot.xpath("./w:r"))
    assert any(t._tbl.tblPr.xpath("string(./w:tblBorders/w:insideH/@w:sz)") == "4" for t in d.tables)


def _tspec(hl):
    return {"title": "t", "blocks": [
        {"type": "heading", "text": "Options"},
        {"type": "para", "text": "Intro."},
        {"type": "table", "columns": ["Option", "Description", "Cost"],
         "rows": [["A: hold", "Keep the current setup running with no changes at all for now", "10"],
                  ["B: extend", "Extend the pilot to two more regions over the next quarter", "25"]],
         "highlight_row": hl}]}


def _hot(tmp_path, hl):
    (tmp_path / "t.json").write_text(json.dumps(_tspec(hl)))
    doc.build("t.json", "t.docx", tmp_path)
    tb = Document(str(tmp_path / "t.docx")).tables[0]
    return [i for i, r in enumerate(tb.rows[1:], 1) if r.cells[0].paragraphs[0].runs[0].bold], tb


def test_table_highlight_one_based_and_text(tmp_path):
    assert _hot(tmp_path, 2)[0] == [2]
    assert _hot(tmp_path, 1)[0] == [1]
    assert _hot(tmp_path, "b: EXT")[0] == [2]
    for bad in (0, 3, "zzz"):
        (tmp_path / "t.json").write_text(json.dumps(_tspec(bad)))
        with pytest.raises(ValueError, match="highlight_row"):
            doc.build("t.json", "t.docx", tmp_path)


def test_table_rows_keep_together_and_widths(tmp_path):
    _, tb = _hot(tmp_path, 1)
    trs = [r._tr.trPr for r in tb.rows]
    assert all(t.find(qn("w:cantSplit")) is not None for t in trs)
    assert trs[0].find(qn("w:tblHeader")) is not None and trs[1].find(qn("w:tblHeader")) is None
    grid = [int(g.get(qn("w:w"))) for g in tb._tbl.tblGrid.findall(qn("w:gridCol"))]
    tot = sum(grid)
    assert grid[1] > 2 * grid[0] and grid[0] >= grid[2] and grid[2] >= 0.12 * tot - 2
    assert [c.width for c in tb.rows[1].cells][1] > tb.rows[1].cells[2].width
    paras = Document(str(tmp_path / "t.docx")).paragraphs
    h = [p for p in paras if p.style.name.startswith("Heading")]
    assert h and all(p.paragraph_format.keep_with_next for p in h)
    assert [p for p in paras if p.text == "Intro."][0].paragraph_format.keep_with_next


# ---------- themed blocks, covers, contents ----------

FLOW = {"kind": "flow", "steps": [{"label": "Collect"}, {"label": "Match"}, {"label": "Post"}]}
CHART = {"type": "chart", "chart": "bar",
         "categories": ["North", "South"], "series": [{"name": "Days", "values": [4, 6]}]}


def make(tmp_path, blocks, **top):
    (tmp_path / "s.json").write_text(json.dumps({"title": "Plan", "blocks": blocks, **top}))
    r = doc.build("s.json", "s.docx", tmp_path)
    return Document(str(tmp_path / "s.docx")), r


def fill(cell):
    return cell._tc.xpath("string(./w:tcPr/w:shd/@w:fill)")


def role(name, theme="blue"):
    return themes.get(theme)[name].lstrip("#")


def color(run):
    return str(run.font.color.rgb)


def text_block(t="Body."):
    return {"type": "para", "text": t}


@pytest.mark.parametrize("cover", ["band", "page", "none"])
def test_covers(tmp_path, cover):
    d, _ = make(tmp_path, [text_block()], cover=cover, kicker="Decision", subtitle="Sub", author="Ops", date="Today")
    title = [p for p, _ in doc._all_paras(d) if p.style.name == "Title"]
    assert [p.text for p in title] == ["Plan"] and len(d.tables) == (cover != "none")
    assert ("PAGE" in d.sections[0].first_page_footer._element.xml) == (cover != "page")
    assert d.sections[0].different_first_page_header_footer and d.sections[0].header.paragraphs[0].text == "Plan"
    if cover != "none":
        assert fill(d.tables[0].cell(0, 0)) == role("dark") and color(title[0].runs[0]) == role("on_dark")
    if cover == "page":
        assert d.tables[0].rows[0].height / d.sections[0].page_height == pytest.approx(0.6, abs=0.01)
        assert d.element.body.xpath('.//w:br[@w:type="page"]') and title[0].runs[0].font.size.pt == 34
    assert doc.check("s.docx", tmp_path)["issues"] == []


def test_bluf_memo(tmp_path):
    weak = [{"type": "heading", "level": 1, "text": "Background"},
            text_block("Over the past quarter the team reviewed several options."),
            text_block("The pilot cut cycle time.")]
    d, _ = make(tmp_path, weak, title="Decision memo")
    r = doc.check("s.docx", tmp_path)
    assert any("bottom line" in i for i in r["issues"])
    d, _ = make(tmp_path, [text_block("Recommend approving the pilot expansion now.")], title="Proposal")
    assert doc.check("s.docx", tmp_path)["issues"] == []
    d, _ = make(tmp_path, weak, title="Quarterly update")
    assert doc.check("s.docx", tmp_path)["issues"] == []


def test_weak_ask_close(tmp_path):
    head = [{"type": "heading", "level": 1, "text": "Recommendation"}, text_block("Recommend expanding the pilot now.")]
    steps = [{"type": "heading", "level": 1, "text": "Next steps"}, text_block("Let me know your thoughts.")]
    d, _ = make(tmp_path, head + steps, title="Decision memo")
    issues = doc.check("s.docx", tmp_path)["issues"]
    assert any("weak ask" in i for i in issues) and any("no date" in i for i in issues)
    d, _ = make(tmp_path, head + [{"type": "heading", "level": 1, "text": "Next steps"},
                                  text_block("Approve by 20 March, CFO.")], title="Decision memo")
    assert doc.check("s.docx", tmp_path)["issues"] == []
    d, _ = make(tmp_path, head + steps, title="Quarterly update")
    assert doc.check("s.docx", tmp_path)["issues"] == []


def test_status_block(tmp_path, monkeypatch):
    monkeypatch.setattr(doc, "_pages", lambda p, root, words: (1, "estimate"))  # no LibreOffice needed here
    five = {"type": "status", "status": "Green: both entities closed on day six",
            "achieved": "Cycle time down to 3 days in North.", "next": ["Ship the matcher", "Name approvers"],
            "risks": "Supplier data is late; the old process stays on standby.", "need": "Approve by 20 March."}
    d, r = make(tmp_path, [five])
    assert r["warnings"] == [] and doc.check("s.docx", tmp_path)["issues"] == []
    tb = d.tables[0]
    assert [row.cells[0].text for row in tb.rows] == ["Status", "Achieved", "Next", "Risks", "Need"]
    assert tb.rows[0].cells[1].text == five["status"] and fill(tb.rows[0].cells[1]) == role("tint_positive")
    assert color(tb.rows[0].cells[1].paragraphs[0].runs[0]) == role("positive")
    assert [p.text for p in tb.rows[2].cells[1].paragraphs] == five["next"]
    for bad, why in (({"next": ["a", "b", "c", "d"]}, "1 to 3"), ({"need": "Legal sign-off when asked"}, "dated ask")):
        (tmp_path / "s.json").write_text(json.dumps({"title": "Plan", "blocks": [{**five, **bad}]}))
        with pytest.raises(ValueError, match=why):
            doc.build("s.json", "s.docx", tmp_path)
    (tmp_path / "s.json").write_text(json.dumps({"title": "Plan", "blocks": [{**five, "need": "Nothing"}]}))
    assert doc.build("s.json", "s.docx", tmp_path)["warnings"] == []
    assert doc.check("s.docx", tmp_path)["issues"] == []


def test_cover_default(tmp_path):
    heads = [{"type": "heading", "text": f"H{i}"} for i in range(4)]
    assert len(make(tmp_path, heads)[0].tables) == 1
    assert len(make(tmp_path, heads[:3])[0].tables) == 0
    assert len(make(tmp_path, heads[:1], subtitle="s")[0].tables) == 1


def test_kpis(tmp_path):
    d, _ = make(tmp_path, [{"type": "kpis", "items": [
        {"value": "42%", "label": "Auto", "delta": "+3", "good": True},
        {"value": 7, "label": "Days", "delta": "+1", "good": False},
        {"value": "9", "label": "Teams", "delta": "flat"}]}])
    cells = d.tables[0].rows[0].cells
    assert len(cells) == 5 and [fill(c) for c in cells] == [role("card"), "", role("card"), "", role("card")]
    assert [color(c.paragraphs[2].runs[0]) for c in cells[::2]] == [role("positive"), role("negative"), role("muted")]
    v = cells[0].paragraphs[0].runs[0]
    assert v.text == "42%" and v.font.size.pt == 22 and v.bold
    assert cells[0]._tc.xpath("string(./w:tcPr/w:tcBorders/w:top/@w:sz)") == "12"


def test_figures_captions_and_alt_text(tmp_path):
    png(tmp_path / "p.png")
    d, _ = make(tmp_path, [{"type": "figure", **FLOW, "caption": "How it runs"}, {**CHART, "width_in": 4},
                           {"type": "image", "path": "p.png", "caption": "Figure 9: A photo"}])
    alt = [x.get("descr") for x in d.element.body.iter(qn("wp:docPr"))]
    assert alt == ["How it runs", "chart figure: North, South, Days", "Figure 9: A photo"]
    caps = [p for p in d.paragraphs if p.style.name == "Caption"]
    assert [p.text for p in caps] == ["Figure 1: How it runs", "Figure 2: A photo"]
    assert "SEQ Figure" in caps[0]._p.xml
    assert d.paragraphs[[p.text for p in d.paragraphs].index(caps[0].text) - 1].paragraph_format.keep_with_next
    assert d.inline_shapes[1].width.inches == pytest.approx(4, abs=0.01)
    assert not [f for f in tmp_path.rglob("*.png") if f.name != "p.png"]


def test_alt_text_is_capped(tmp_path):
    steps = [{"label": f"Step {i} " + "word " * 20} for i in range(4)]
    assert len(", ".join(doc._labels({"steps": steps}))) > 250
    png(tmp_path / "p.png")
    d, _ = make(tmp_path, [{"type": "image", "path": "p.png", "caption": "long " * 90}])
    assert len(next(d.element.body.iter(qn("wp:docPr"))).get("descr")) == 250


def test_columns_and_code(tmp_path):
    d, _ = make(tmp_path, [
        {"type": "columns", "left": {"heading": "For", "items": ["a", "b"]}, "right": {"text": "Against"}},
        {"type": "code", "lang": "python", "text": "def f():\n    return  1\n"}])
    left, _, right = d.tables[0].rows[0].cells
    assert [p.text for p in left.paragraphs] == ["For", "a", "b"] and right.text == "Against"
    assert color(left.paragraphs[0].runs[0]) == role("accent") and fill(left) == fill(right) == role("card")
    run = d.tables[1].cell(0, 0).paragraphs[1].runs[0]
    assert run.text == "def f():\n    return  1" and run.font.size.pt == 9 and run.font.name == "Menlo"
    assert fill(d.tables[1].cell(0, 0)) == role("tint_neutral")


def test_table_tones_total_alignment(tmp_path):
    d, _ = make(tmp_path, [{"type": "table", "caption": "Costs", "columns": ["Team", "Cost", "State"], "total": True,
                            "rows": [["A", "1,200", {"text": "Late", "tone": "negative"}], ["B", 800, "Fine"],
                                     ["All", "2,000", ""]]}])
    tb = d.tables[0]
    late = tb.cell(1, 2)
    assert fill(late) == role("tint_negative") and color(late.paragraphs[0].runs[0]) == role("negative")
    assert [tb.cell(r, 1).paragraphs[0].alignment for r in (0, 1)] == [WD_ALIGN_PARAGRAPH.RIGHT] * 2
    assert tb.cell(0, 0).paragraphs[0].alignment is None and tb.cell(3, 0).paragraphs[0].runs[0].bold
    assert tb.cell(3, 0)._tc.xpath("string(./w:tcPr/w:tcBorders/w:top/@w:color)") == role("ink")
    assert tb._tbl.tblPr.xpath("string(./w:tblBorders/w:insideV/@w:val)") == "nil" and fill(tb.cell(0, 0)) == ""
    cap = next(p for p in d.paragraphs if p.style.name == "Caption")
    assert cap.text == "Table 1: Costs" and cap._p.getnext() is tb._tbl


def test_callout_tones_and_nested_lists(tmp_path):
    tones = {"info": "info", "note": "neutral", "success": "positive", "warning": "gold",
             "warn": "gold", "risk": "negative"}
    d, _ = make(tmp_path, [{"type": "callout", "tone": t, "title": "T", "text": "x"} for t in tones]
                + [{"type": k, "items": ["a", {"text": "b", "sub": ["c"]}]} for k in ("bullets", "numbered")])
    assert [fill(t.cell(0, 0)) for t in d.tables] == [role("tint_" + v) for v in tones.values()]
    assert [p.text for p in d.paragraphs if p.style.name == "List Bullet 2"] == ["c", "c"]
    assert doc.check("s.docx", tmp_path)["issues"] == []


TOC = [{"type": "toc"}, {"type": "heading", "text": "First"}, text_block(),
       {"type": "heading", "level": 2, "text": "Detail"},
       text_block(), {"type": "pagebreak"}, {"type": "heading", "text": "Second"},
       {"type": "heading", "level": 2, "text": "Deep"},
       {"type": "heading", "level": 3, "text": "Hidden"}, text_block()]


def test_toc_has_page_numbers_and_links(tmp_path):
    d, r = make(tmp_path, TOC)
    lines = [p for p in d.paragraphs if p.style.name.startswith("toc ")]
    assert [p.text for p in lines] == ["First\t1", "Detail\t1", "Second\t2", "Deep\t2"] and r["warnings"] == []
    anchors = [a for p in lines for a in p._p.xpath("./w:hyperlink/@w:anchor")]
    assert anchors == d.element.body.xpath(".//w:bookmarkStart/@w:name") and len(set(anchors)) == 4
    kinds = d.element.body.xpath(".//w:fldChar/@w:fldCharType")
    assert kinds == ["begin", "separate", "end"] and "updateFields" not in d.settings.element.xml
    got = json.loads(Path(doc.doc_import("s.docx", tmp_path)["path"]).read_text())
    assert [b["type"] for b in got["blocks"]] == [b["type"] for b in TOC]


def test_toc_without_renderer(tmp_path, monkeypatch):
    def broken(*a, **k):
        raise ValueError("no renderer")
    monkeypatch.setattr(doc, "_render", broken)
    d, r = make(tmp_path, TOC)
    assert [p.text for p in d.paragraphs if p.style.name.startswith("toc ")] == ["First", "Detail", "Second", "Deep"]
    assert len(r["warnings"]) == 1 and "page numbers" in r["warnings"][0]


def test_typography_and_properties(tmp_path):
    d, _ = make(tmp_path, [text_block()], author="Ops")
    n, h = d.styles["Normal"], d.styles["Heading 1"]
    assert (n.font.size.pt, n.paragraph_format.line_spacing, n.paragraph_format.space_after.pt) == (10.5, 1.15, 6)
    assert (h.font.size.pt, h.paragraph_format.space_before.pt, h.paragraph_format.keep_with_next) == (17, 18, True)
    rf = h.element.rPr.rFonts
    assert {rf.get(qn(f"w:{a}")) for a in ("ascii", "hAnsi", "eastAsia", "cs")} == {themes.get("blue")["fonts"]["head"]}
    assert d.styles.element.xpath("string(.//w:rPrDefault//w:lang/@w:val)") == "en-GB"
    assert (d.core_properties.title, d.core_properties.author) == ("Plan", "Ops")


PPR = ["pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl", "numPr", "suppressLineNumbers",
       "pBdr", "shd", "tabs", "spacing", "ind", "contextualSpacing", "jc", "outlineLvl", "rPr"]
RPR = ["rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "noProof", "color", "spacing", "kern", "sz", "szCs", "lang"]


def test_element_order(tmp_path):
    """Word refuses a file whose property elements are out of schema order."""
    everything = json.loads((FIX / "doc_all.json").read_text())["blocks"] + [
        {"type": "kpis", "items": [{"value": "1", "label": "a"}, {"value": "2", "label": "b"}]},
        {"type": "columns", "left": {"items": ["a"]}, "right": {"heading": "h", "text": "b"}},
        {"type": "code", "text": "x"},
        {"type": "table", "columns": ["a", "b"], "rows": [[{"text": "x", "tone": "gold"}, 1], ["t", 2]], "total": True}]
    png(tmp_path / "chart.png")
    d, _ = make(tmp_path, everything, cover="page", kicker="k", subtitle="s")
    seen = {}
    for tag, order in (("tcPr", doc.TCPR), ("tblPr", doc.TBLPR), ("pPr", PPR), ("rPr", RPR)):
        for el in [*d.element.body.iter(qn(f"w:{tag}"))]:
            names = [k.tag.split("}")[1] for k in el]
            assert names == sorted(names, key=list(order).index) and len(set(names)) == len(names), (tag, names)
            seen[tag] = seen.get(tag, 0) + 1
    assert len(seen) == 4


@pytest.mark.parametrize("block,where", [
    ({"type": "kpis", "items": [{"value": "1", "label": "a"}]}, r"block 1 \(kpis\)"),
    ({"type": "figure", "kind": "nope"}, r"block 1 \(figure\)"),
    ({**CHART, "chart": "pie"}, r"block 1 \(chart\)"),
    ({"type": "columns", "left": {"text": "a"}}, r"block 1 \(columns\): 'right'"),
    ({"type": "code"}, r"block 1 \(code\)"),
    ({"type": "table", "columns": ["a"], "rows": [[{"text": "x", "tone": "pink"}]]}, r"block 1 \(table\): row 1: tone"),
    ({"type": "callout", "text": "x", "tone": "loud"}, r"block 1 \(callout\): tone"),
    ({"type": "bullets", "items": [{"text": "a", "sub": "b"}]}, r"block 1 \(bullets\): item 1")])
def test_bad_blocks_are_named(tmp_path, block, where):
    with pytest.raises(ValueError, match=where):
        make(tmp_path, [block])


def test_bad_theme_and_cover(tmp_path):
    for bad in ({"theme": "ink"}, {"cover": "huge"}):
        with pytest.raises(ValueError, match="spec: "):
            make(tmp_path, [text_block()], **bad)


def test_to_confirm_is_listed_not_flagged(tmp_path):
    d = Document()
    d.add_paragraph("Budget: [to confirm: finance owner]")
    d.add_paragraph("TODO later")
    d.save(str(tmp_path / "c.docx"))
    r = doc.check("c.docx", tmp_path)
    assert any("TODO" in i for i in r["issues"]) and not any("to confirm" in i for i in r["issues"])
    assert r["to_confirm"] == ["[to confirm: finance owner]"]


def test_a_chart_that_hardly_moves_and_a_half_empty_page_are_pointed_out(tmp_path):
    from PIL import Image, ImageDraw
    from lumacode.office import doc
    fig = lambda *v: {"kind": "chart", "series": [{"name": "a", "values": list(v)}]}  # noqa: E731
    assert "hardly moves" in doc._flat(fig(23.2, 22.7, 23.7, 24.5), 3)[0]
    assert not doc._flat(fig(10.8, 8.2, 5.1, 3.0), 3) and not doc._flat(fig(1, 1), 3)
    im = Image.new("RGB", (100, 1000), "white"); ImageDraw.Draw(im).rectangle((10, 100, 90, 499), fill="black"); im.save(tmp_path / "p.png")
    assert 0.49 < doc._full(tmp_path / "p.png") < 0.51
