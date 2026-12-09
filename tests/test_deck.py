import asyncio
import json
import shutil
import struct
import zlib
from pathlib import Path

import pytest
from pptx import Presentation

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
    assert any("bullet list" in w for w in r["warnings"])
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


def test_tools_list_per_kind(tmp_path):
    names = {k: [t["name"] for t in call(Sess(tmp_path, k), "tools/list")["result"]["tools"]]
             for k in mcp_http.KINDS}
    assert "deck_build" in names["write"] and "deck_build" not in names["research"]
    assert names["write"] != names["research"]
    assert "mcp__luma__deck_check" in mcp_http.core("write") and "deck_check" not in mcp_http.core("build")
    assert all(len(d["description"].split()) < 60 for d in mcp_http.TOOL_DEFS)


def test_mcp_deck_build_and_refusals(tmp_path):
    project(tmp_path)
    s = Sess(tmp_path, "write")
    r = call(s, "tools/call", {"name": "deck_build", "arguments": {"spec_path": "deck.json", "out_path": "d.pptx"}})
    assert not r["result"]["isError"] and json.loads(r["result"]["content"][0]["text"])["slides"] == 17
    assert s.events[0][0] == "artifact"
    r = call(s, "tools/call", {"name": "deck_check", "arguments": {"path": "../../etc/passwd"}})
    assert r["result"]["isError"] and "outside" in r["result"]["content"][0]["text"]
    r = call(Sess(tmp_path, "research"), "tools/call", {"name": "deck_build", "arguments": {}})
    assert "error" in r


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
