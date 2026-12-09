import asyncio
import json
import shutil
import struct
import zlib
from pathlib import Path

import pytest
from docx import Document
from docx.oxml.ns import qn
from pptx import Presentation

from lumacode import mcp_http
from lumacode.office import deck, doc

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


@pytest.mark.parametrize("theme", ["warm", "cool", "mono"])
def test_every_block_every_theme(tmp_path, theme):
    spec = project(tmp_path, theme)
    r = doc.build("memo.json", "memo.docx", tmp_path)
    assert r["blocks"] == len(spec["blocks"])
    d = Document(str(tmp_path / "memo.docx"))
    styles = [p.style.name for p in d.paragraphs]
    assert {"Title", "Heading 1", "Heading 2", "Heading 3", "List Bullet", "List Number", "Quote"} <= set(styles)
    assert len(d.tables) == 2 and len(d.inline_shapes) == 1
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
    assert "error" in call(Sess(tmp_path, "build"), "tools/call", {"name": "doc_build", "arguments": {}})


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
    accent = doc.THEMES["warm"]["accents"][0].lstrip("#")
    assert d.styles["Title"].element.xpath("string(./w:pPr/w:pBdr/w:bottom/@w:color)") == accent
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
