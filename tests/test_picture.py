"""picture_build: a drawing or a page as one .png of an exact size, and the visual-assets skill it belongs to."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from lumacode import appcheck, config, crafts, mcp_http, skills

chrome = pytest.mark.skipif(not Path("/Applications/Google Chrome.app").exists(), reason="needs Chrome")
CSS = ":root{--paper:#ff0000}\n:root[data-theme=\"cool\"]{--paper:#0000ff}"
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 200"{}><!-- a -- b --><rect width="400" height="200" fill="var(--paper)"/>{}</svg>'


def _px(p, at=(5, 5)):
    with Image.open(p) as im:
        return im.size, im.convert("RGBA").getpixel(at)


@chrome
def test_svg_keeps_its_size_and_takes_the_theme(tmp_path):
    (tmp_path / "a.svg").write_text(SVG.format("", '<text x="20" y="100" font-size="20">Fine</text>'))
    r = appcheck.to_picture("a.svg", "out/a.png", tmp_path, CSS)
    assert r["pixels"] == "800x400" and r["problems"] == [] and _px(r["path"]) == ((800, 400), (255, 0, 0, 255))
    assert _px(appcheck.to_picture("a.svg", "b.png", tmp_path, CSS, "cool", width=200, scale=1)["path"]) == ((200, 100), (0, 0, 255, 255))
    (tmp_path / "c.svg").write_text(SVG.format(' data-theme="cool"', ""))  # the theme the drawing names itself
    assert _px(appcheck.to_picture("c.svg", "c.png", tmp_path, CSS)["path"])[1] == (0, 0, 255, 255)


@chrome
def test_page_is_as_tall_as_its_content(tmp_path):
    (tmp_path / "sub").mkdir()
    Image.new("RGB", (10, 10), "lime").save(tmp_path / "sub" / "dot.png")
    (tmp_path / "sub" / "p.html").write_text('<!doctype html><link rel=stylesheet href="../templates/tokens.css"><body style="margin:0">'
                                             '<img src="dot.png" style="display:block"><div style="height:690px"></div>')
    r = appcheck.to_picture("sub/p.html", "p.png", tmp_path, CSS, width=500, scale=1, transparent=True)
    assert r["pixels"] == "500x700" and r["problems"] == []  # the example's own style link isn't a problem
    assert _px(r["path"])[1] == (0, 255, 0, 255) and _px(r["path"], (5, 500))[1][3] == 0


@chrome
def test_problems_a_reader_would_see(tmp_path):
    t = '<text x="{}" y="{}" font-size="{}">{}</text>'
    (tmp_path / "a.svg").write_text(SVG.format("", t.format(20, 50, 8, "tiny one") + t.format(350, 90, 20, "runs far off")
                                               + t.format(20, 150, 20, "first label") + t.format(40, 154, 20, "second label")))
    small, off, over = (next(p for p in appcheck.to_picture("a.svg", "a.png", tmp_path)["problems"] if k in p)
                        for k in ("too small", "runs off", "lie on each other"))
    assert "tiny one (8.0 px)" in small and "runs far off" in off and "first label / second label" in over and "tiny" not in over
    # big type set tight above its caption isn't an overlap
    (tmp_path / "b.html").write_text('<!doctype html><body><div style="font:60px/1 serif">38%</div><div style="font:16px serif">reached it</div>')
    assert appcheck.to_picture("b.html", "b.png", tmp_path)["problems"] == []


@chrome
def test_stays_in_the_project_and_offline(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "secret.png").write_bytes(b"x")
    (tmp_path / "in" / "a.html").write_text('<!doctype html><body>Hi<img src="https://example.com/x.png"><img src="file:///etc/hosts">')
    assert any("example.com" in p or "x.png" in p for p in appcheck.to_picture("a.html", "a.png", tmp_path / "in")["problems"])
    for src, out in (("../secret.svg", "a.png"), ("a.html", "../a.png"), ("a.html", "a.jpg"), ("none.html", "a.png")):
        with pytest.raises(ValueError):
            appcheck.to_picture(src, out, tmp_path / "in")
    with pytest.raises(ValueError, match="4000"):
        appcheck.to_picture("a.html", "a.png", tmp_path / "in", width=9000)


@chrome
def test_a_link_in_the_project_does_not_open_a_file_outside(tmp_path):
    root = tmp_path / "in"
    (root / "sub").mkdir(parents=True)
    (tmp_path / "f.txt").write_text("OUTSIDE")
    (root / "real.txt").write_text("INSIDE")
    (root / "out.txt").symlink_to(tmp_path / "f.txt")
    (root / "ok.txt").symlink_to(root / "real.txt")
    (root / "a.html").write_text("<!doctype html><body><p id=o></p><script>for (const f of ['out.txt', 'ok.txt']) "
                                 "fetch(f).then(r => r.text()).then(t => o.append(t))</script>")
    said = lambda t: appcheck.check("a.html", root, [{"wait_ms": 500}, {"expect_text": t}])["steps"][-1]["ok"]
    assert said("INSIDE") and not said("OUTSIDE")


@chrome
def test_a_missing_picture_is_a_problem_not_a_crash(tmp_path):
    (tmp_path / "sub").mkdir()
    Image.new("RGB", (10, 10), "lime").save(tmp_path / "sub" / "dot.png")
    (tmp_path / "sub" / "d.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
                                            '<image href="dot.png" width="100" height="100"/><image href="gone.png" width="9" height="9"/></svg>')
    r = appcheck.to_picture("sub/d.svg", "d.png", tmp_path)
    assert _px(r["path"], (50, 50))[1] == (0, 255, 0, 255) and len(r["problems"]) == 1 and "sub/gone.png didn't load (HTTP 404)" in r["problems"][0]
    (tmp_path / "p.html").write_text('<!doctype html><body><p>Hello there</p><img src="gone.png">')
    assert any("gone.png didn't load" in p for p in appcheck.to_pdf("p.html", "p.pdf", tmp_path)["problems"])


@pytest.fixture
def skill(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    t = tmp_path / "data" / "skills" / "visual-assets" / "templates"
    (t / "fonts").mkdir(parents=True)
    (t / "fonts" / "fonts.css").write_text("")
    (t / "tokens.css").write_text(CSS)
    (t.parent / "SKILL.md").write_text("---\nname: visual-assets\ndescription: d\n---\n")
    skills.save_registry({"visual-assets": {"source": "user", "kinds": ["write"]}})
    return tmp_path


def test_the_tool_is_there_only_with_its_skill(skill):
    names = lambda: [d["name"] for d in mcp_http.tool_defs()]
    assert "picture_build" in names() and "- picture_build:" in mcp_http.render_tools()
    skills.save_registry({"visual-assets": {"source": "user", "kinds": []}})
    assert "picture_build" not in names() and "picture_build" not in mcp_http.render_tools()


@chrome
def test_the_tool_shows_the_picture(skill):
    root, seen = skill / "p", []
    root.mkdir()
    (root / "a.svg").write_text(SVG.format("", ""))

    async def emit(kind, data):
        seen.append((kind, data["kind"]))
    s = SimpleNamespace(meta={"dir": str(root)}, emit=emit)

    def call(**args):
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "picture_build", "arguments": args}}
        return asyncio.run(mcp_http.handle(s, msg))["result"]
    r = call(path="a.svg", out_path="a.png", theme="cool")
    assert json.loads(r["content"][0]["text"])["pixels"] == "800x400" and r["content"][1]["type"] == "image" and seen == [("artifact", "png")]
    assert _px(root / "a.png")[1] == (0, 0, 255, 255)
    assert "There are: warm, cool" in call(path="a.svg", out_path="a.png", theme="neon")["content"][0]["text"]
    assert call(path="a.svg", out_path="a.png", width="wide")["isError"]


def test_our_instructions_name_only_what_runs_here():
    s = skills.load_skill(skills.ADAPTED / "visual-assets", "user", skills.available_tools(), skill_md_only=True)
    assert s.verdict != "incompatible" and "picture_build" in (skills.ADAPTED / "visual-assets" / "SKILL.md").read_text()
    assert s.desc_tokens < 110


def test_hide_and_show(tmp_path, monkeypatch):
    from lumacode.daemon import Daemon
    monkeypatch.setattr(config, "DATA", tmp_path)
    orig, fix = skills.discover, Path(__file__).parent / "fixtures"
    fix = next(p.parent.parent.parent for p in fix.rglob("plain/SKILL.md"))
    monkeypatch.setattr(skills, "discover", lambda *a, **k: orig(fix, available=k.get("available", skills.HARNESS_TOOLS)))
    crafts.save_settings({"voice_skill": "v"})
    H = {"X-Luma-Token": "t", "Host": "127.0.0.1:7788"}

    async def go():
        c = TestClient(TestServer(Daemon(token="t").app()))
        await c.start_server()

        async def hidden():
            return {x["name"] for x in await (await c.get("/skills", headers=H)).json() if x["hidden"]}
        try:
            assert await hidden() == set()
            assert (await c.post("/skills/plain/hide", headers=H)).status == 200
            assert await hidden() == {"plain"} and crafts.load_settings() == {"voice_skill": "v", "hidden_skills": ["plain"]}
            assert (await c.post("/skills/plain/install", headers=H)).status == 200
            assert await hidden() == set()  # an installed skill always shows
            assert (await c.post("/skills/plain/show", headers=H)).status == 200
            assert crafts.load_settings()["hidden_skills"] == []
        finally:
            await c.close()
    asyncio.run(go())
