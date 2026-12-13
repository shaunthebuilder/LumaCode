import asyncio
import json
import shutil
import struct
import zlib
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.oxml.ns import qn

from lumacode import mcp_http
from lumacode.office import deck

FIX = Path(__file__).parent / "fixtures" / "deck_all.json"


def png(path, w=64, h=40):
    raw = b"".join(b"\x00" + bytes([200, 120, 80]) * w for _ in range(h))
    def chunk(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def project(tmp_path, theme="warm", mutate=None):
    spec = json.loads(FIX.read_text())
    spec["theme"] = theme
    if mutate:
        mutate(spec)
    (tmp_path / "deck.json").write_text(json.dumps(spec))
    png(tmp_path / "pic.png")
    return spec


@pytest.mark.parametrize("theme", ["warm", "cool", "mono", "ink"])
def test_every_layout_every_theme(tmp_path, theme):
    spec = project(tmp_path, theme)
    assert {s["layout"] for s in spec["slides"]} == set(deck.LAYOUTS)
    r = deck.build("deck.json", "out/deck.pptx", root=tmp_path)
    assert r["slides"] == len(spec["slides"])
    prs = Presentation(r["path"])
    assert len(prs.slides) == len(spec["slides"])
    assert all(sl.has_notes_slide and sl.notes_slide.notes_text_frame.text for sl in prs.slides)
    kinds = {i["kind"] for i in deck.check("out/deck.pptx", root=tmp_path)["issues"]}
    assert not kinds & {"integrity", "em_dash", "font", "font_size", "weak_title", "duplicate_title"}, kinds


def test_check_flags_bad_spec(tmp_path):
    def bad(spec):
        spec["slides"][3]["items"] = ["A very long bullet that keeps going and going " * 14] * 5
        spec["slides"][5]["title"] = "Short title"
        spec["slides"][2]["notes"] = "Big pause — then go"
    project(tmp_path, mutate=bad)
    r = deck.build("deck.json", "bad.pptx", root=tmp_path)
    assert any(w.startswith("slide 4 (bullets)") for w in r["warnings"])
    issues = deck.check("bad.pptx", root=tmp_path)["issues"]
    got = {(i["slide"], i["kind"]) for i in issues}
    assert (3, "em_dash") in got and (4, "overflow") in got and (6, "weak_title") in got
    assert any(i["kind"] == "too_many_words" for i in issues)


def test_validation_errors_are_named(tmp_path):
    def bad(spec): spec["slides"][4]["series"][0]["values"] = [1, 2, 3]
    project(tmp_path, mutate=bad)
    with pytest.raises(ValueError, match=r"slide 5 \(chart\): series 'Days to close' has 3 values for 4 categories"):
        deck.build("deck.json", "x.pptx", root=tmp_path)


def test_path_escape_refused(tmp_path):
    proj = tmp_path / "p"
    proj.mkdir()
    project(proj)
    (proj / "link").symlink_to(tmp_path)
    for spec, out in [("deck.json", "../x.pptx"), ("../deck.json", "x.pptx"), ("deck.json", "link/x.pptx"),
                      ("deck.json", "/etc/x.pptx")]:
        with pytest.raises(ValueError, match="outside the project"):
            deck.build(spec, out, root=proj)


class Sess:
    def __init__(self, d, kind):
        self.meta = {"dir": str(d), "kind": kind}
        self.events = []

    async def emit(self, k, data):
        self.events.append((k, data))


def call(sess, method, params=None):
    return asyncio.run(mcp_http.handle(sess, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}))


def test_every_kind_lists_the_same_tools(tmp_path):
    names = {k: [t["name"] for t in call(Sess(tmp_path, k), "tools/list")["result"]["tools"]]
             for k in mcp_http.KINDS}
    assert "deck_build" in names["write"] and names["write"] == names["build"] == names["research"]
    assert "mcp__luma__deck_check" in mcp_http.core("write")
    assert all(len(d["description"].split()) < 60 for d in mcp_http.TOOL_DEFS)


def test_mcp_deck_build_and_refusals(tmp_path):
    project(tmp_path)
    s = Sess(tmp_path, "write")
    r = call(s, "tools/call", {"name": "deck_build", "arguments": {"spec_path": "deck.json", "out_path": "d.pptx"}})
    assert not r["result"]["isError"] and json.loads(r["result"]["content"][0]["text"])["slides"] == 31
    assert s.events[0][0] == "artifact"
    r = call(s, "tools/call", {"name": "deck_check", "arguments": {"path": "../../etc/passwd"}})
    assert r["result"]["isError"] and "outside" in r["result"]["content"][0]["text"]
    r = call(Sess(tmp_path, "research"), "tools/call", {"name": "deck_build", "arguments": {}})
    assert "spec_path" in r["result"]["content"][0]["text"]  # refused for its arguments, not for the kind of chat


def test_no_shape_has_a_shadow(tmp_path):
    from pptx import Presentation
    from pptx.oxml.ns import qn
    project(tmp_path)
    deck.build("deck.json", "out.pptx", tmp_path)
    n = 0
    for sl in Presentation(str(tmp_path / "out.pptx")).slides:
        for sp in sl.shapes._spTree.iter(qn("p:sp")):
            if sp.find(qn("p:spPr")).find(qn("a:prstGeom")) is None:
                continue
            n += 1
            eff = sp.find(qn("p:spPr")).find(qn("a:effectLst"))
            assert eff is not None and len(eff) == 0, sp.xpath("string(.//p:cNvPr/@name)")
            ref = sp.find(qn("p:style"))
            assert ref is None or ref.find(qn("a:effectRef")).get("idx") == "0"
    assert n > 0


OLD_SLIDE6 = {"layout": "chart", "title": "The pilot cut time to first value from 18 days to 6", "type": "bar",
              "categories": ["Days to first value", "Onboarding calls", "Never value in 60 days", "Day-30 NPS"],
              "series": [{"name": "Current flow", "values": [18, 4.3, 30, 14]},
                         {"name": "Guided setup pilot", "values": [6, 1.6, 9, 38]}],
              "takeaway": "Every metric moved", "source": "Pilot"}


def _one(tmp_path, *slides):
    (tmp_path / "d.json").write_text(json.dumps({"title": "T", "slides": list(slides)}))
    r = deck.build("d.json", "d.pptx", root=tmp_path)
    return Presentation(r["path"])


def test_summary_and_scorecard(tmp_path):
    prs = _one(tmp_path,
               {"layout": "summary", "title": "Guided setup protects 2.2M in ARR", "ask": "Approve 1.2M",
                "reasons": [{"head": "Churn", "text": "17.9%"}, {"head": "Pilot", "text": "6 days"}]},
               {"layout": "scorecard", "title": "The pilot beat control on every metric",
                "columns": ["Metric", "Before", "After"],
                "rows": [["Days", "18", "6", "-12 days"], ["Late fixes", "2", "3", "+1", "bad"]], "highlight_col": 2})
    s1 = [sh.text_frame.text for sh in prs.slides[0].shapes if sh.has_text_frame]
    assert "Approve 1.2M" in s1 and "1" in s1 and "2" in s1 and "Churn" in s1
    runs = {sh.text_frame.text: sh.text_frame.paragraphs[0].runs[0].font
            for sh in prs.slides[1].shapes if sh.has_text_frame and sh.text_frame.text}
    assert runs["-12 days"].bold and runs["-12 days"].color.rgb != runs["+1"].color.rgb
    with pytest.raises(ValueError, match="reasons"):
        _one(tmp_path, {"layout": "summary", "title": "x y z w", "reasons": []})


def test_bar_reversed_with_data_labels(tmp_path):
    prs = _one(tmp_path, {"layout": "chart", "title": "Three steps cause most tickets", "type": "bar",
                          "categories": ["A", "B", "C"], "series": [{"name": "s", "values": [41, 27, 19]}],
                          "number_format": "0"})
    ch = next(sh for sh in prs.slides[0].shapes if sh.has_chart).chart
    assert ch.category_axis.reverse_order is True
    assert ch.plots[0].has_data_labels and ch.plots[0].data_labels.number_format == "0"
    assert ch.value_axis.visible is False


def test_mixed_units_flagged(tmp_path):
    _one(tmp_path, OLD_SLIDE6)
    kinds = [i for i in deck.check("d.pptx", root=tmp_path)["issues"] if i["kind"] == "mixed_units"]
    assert kinds and "scorecard" in kinds[0]["detail"]
    ok = dict(OLD_SLIDE6, categories=["Q1", "Q2", "Q3", "Q4"])
    _one(tmp_path, ok)
    assert not [i for i in deck.check("d.pptx", root=tmp_path)["issues"] if i["kind"] == "mixed_units"]


def test_onboarding_fixture_builds_clean(tmp_path):
    src = Path(__file__).parent / "fixtures" / "deck_onboarding.json"
    (tmp_path / "o.json").write_text(src.read_text())
    r = deck.build("o.json", "o.pptx", root=tmp_path)
    assert not r["warnings"], r["warnings"]
    kinds = {i["kind"] for i in deck.check("o.pptx", root=tmp_path)["issues"]}
    assert not kinds & {"mixed_units", "overflow", "font_size", "em_dash"}, kinds


def _tbl(prs):
    return [sh for sh in prs.slides[0].shapes if sh.has_table][0].table


def test_table_highlight_one_based_text_and_widths(tmp_path):
    rows = [["A: hold", "Keep the current setup running with no changes at all", "10"],
            ["B: extend", "Extend the pilot to two more regions next quarter", "25"]]
    for hl, want in ((2, 2), (1, 1), ("b: ex", 2)):
        tb = _tbl(_one(tmp_path, {"layout": "table", "title": "B wins on cost and reach", "columns": ["Option", "Description", "Cost"],
                                  "rows": rows, "highlight_row": hl}))
        hot = [r for r in (1, 2) if tb.cell(r, 0).text_frame.paragraphs[0].runs[0].font.bold]
        assert hot == [want]
    w = [c.width for c in tb.columns]
    assert w[1] > w[0] > w[2] and w[2] >= 0.11 * sum(w)
    with pytest.raises(ValueError, match="highlight_row"):
        _one(tmp_path, {"layout": "table", "title": "B wins on cost and reach", "columns": ["a", "b"],
                        "rows": [["x", "1"]], "highlight_row": 2})


def test_compare_highlight_one_based_and_text(tmp_path):
    ops = [{"name": "A: Patch", "points": ["Low cost"]}, {"name": "B: Redesign", "points": ["Halves time"]}]
    for hl in (2, "b: re"):
        _one(tmp_path, {"layout": "compare", "title": "Option B gets the most", "options": ops, "highlight": hl})
    with pytest.raises(ValueError, match="highlight"):
        _one(tmp_path, {"layout": "compare", "title": "Option B gets the most", "options": ops, "highlight": 0})


def test_lines_are_named_where_they_end(tmp_path):
    """Direct labels when the ends are far enough apart, a legend when they aren't, and few round axis steps."""
    def chart(*ends):
        spec = {"title": "Lines", "slides": [{"layout": "chart", "title": "Leeds fell every month", "type": "line",
                "categories": ["Jul", "Aug"], "series": [{"name": f"Site {i}", "values": [9.1, v]}
                                                         for i, v in enumerate(ends)]}]}
        (tmp_path / "l.json").write_text(json.dumps(spec))
        assert deck.build("l.json", "l.pptx", root=tmp_path)["warnings"] == []
        ch = next(s for s in Presentation(str(tmp_path / "l.pptx")).slides[0].shapes if s.has_chart).chart
        return ch, [e.get("val") for e in ch._chartSpace.iter(qn("c:showSerName"))]
    far, names = chart(3.9, 9.5)
    assert not far.has_legend and names.count("1") == 2
    assert (far.value_axis.minimum_scale, far.value_axis.maximum_scale, far.value_axis.major_unit) == (0, 10, 2)
    near, names = chart(3.9, 4.0)
    assert near.has_legend and "1" not in names


def test_fractions_with_a_percent_unit_are_flagged(tmp_path):
    spec = {"title": "P", "slides": [{"layout": "chart", "title": "Africa trails the others", "type": "column",
            "unit": "%", "categories": ["A", "B"], "series": [{"name": "Share", "values": [0.91, 0.55]}]}]}
    (tmp_path / "p.json").write_text(json.dumps(spec))
    assert "write 91 for 91%" in deck.build("p.json", "p.pptx", root=tmp_path)["warnings"][0]
