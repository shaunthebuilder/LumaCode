"""The model sees what it built: whole pages, PDFs, drawings, games in play and Mac apps, with the picture in the result."""
import asyncio
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from lumacode import appcheck, macshot, mcp_http, proof, pursue, vision

chrome = pytest.mark.skipif(not Path("/Applications/Google Chrome.app").exists(), reason="needs Chrome")
A4 = "<style>@page{size:A4;margin:0}body{margin:0;font:12pt Arial}.page{height:297mm;overflow:hidden;break-after:page;padding:20mm;box-sizing:border-box}</style>"


def _html(tmp, name, body):
    (tmp / name).write_text(f"<!doctype html><html><head><meta charset=utf-8><title>t</title></head><body>{body}</body></html>")
    return name


def _pages(*bodies):
    return A4 + "".join(f"<section class=page>{b}</section>" for b in bodies)


@chrome
def test_check_photographs_the_whole_page(tmp_path):
    _html(tmp_path, "long.html", "<h1>Top</h1><div style='height:2200px'></div><h1 id=end style='background:#f00;height:300px'>End</h1>")
    r = appcheck.check("long.html", tmp_path)
    assert r["layout"]["screens"] == 4 and [Path(p).name for p in r["pictures"]] == ["page-1.jpg", "page-2.jpg", "page-phone.jpg"]
    one, last = (Image.open(p).convert("RGB") for p in r["pictures"][:2])
    assert one.size == (1280, 2 * 822) and any(c[0] > 240 and c[1] < 20 for _, c in last.getcolors(1 << 24))  # to the very end
    _html(tmp_path, "short.html", "<p>hi</p>")
    r = appcheck.check("short.html", tmp_path)
    w, h = Image.open(r["screenshot"]).size  # the desktop, and the phone beside it
    assert r["layout"]["screens"] == 1 and "pictures" not in r and 1600 < w < 1700 and h < 830


@chrome
def test_check_scrolls_the_pane_of_an_app_that_fills_the_window(tmp_path):
    _html(tmp_path, "app.html", "<style>body{margin:0}main{height:100vh;overflow:auto}</style><main><div style='height:2000px'>x</div></main>")
    assert appcheck.check("app.html", tmp_path)["layout"]["screens"] == 3


@chrome
def test_check_shows_where_the_actions_ended(tmp_path):
    _html(tmp_path, "a.html", "<div style='height:1500px'></div><button id=b onclick=\"this.textContent='Saved'\">Save</button><div style='height:900px'></div>")
    r = appcheck.check("a.html", tmp_path, [{"click": "#b"}])
    assert r["steps"][0]["ok"] and r["layout"]["screens"] == 3 and len(r["pictures"]) == 3  # four screens, one more than the page has, then the phone


@chrome
@pytest.mark.parametrize("wrap", ["%s", "<style>body{margin:0}main{height:100vh;overflow:auto}</style><main>%s</main>"])
def test_no_row_is_photographed_twice(tmp_path, wrap):
    """The last screen can't scroll its full height; Haiku took the rows it repeated for products listed twice."""
    rows = "".join(f"<div style='height:100px;background:rgb({i * 10},0,200)'></div>" for i in range(1, 20))
    _html(tmp_path, "r.html", wrap % f"<div style='width:600px'>{rows}</div>")
    r = appcheck.check("r.html", tmp_path)
    seen = []
    for p in r["pictures"][:-1]:
        im = Image.open(p).convert("RGB")
        for y in range(6, im.height, 12):  # two readings alike are a row, one alone is the edge between two
            a, b = im.getpixel((300, y - 6)), im.getpixel((300, y))
            if a[1] < 25 and a[2] > 170 and b[1] < 25 and b[2] > 170 and (n := round(a[0] / 10)) == round(b[0] / 10) and seen[-1:] != [n]:
                seen.append(n)
    assert seen == list(range(1, 20))


@chrome
def test_a_table_that_can_be_swiped_is_said_to_be(tmp_path):
    """A picture can't show it, and Haiku called the cut-off column a fault on good pages."""
    row = "<tr>" + "".join(f"<td style='padding:12px'>Column {i}</td>" for i in range(9)) + "</tr>"
    said = "On the phone, 1 table or box can be swiped sideways"
    _html(tmp_path, "t.html", f"<div style='overflow-x:auto'><table>{row}</table></div>")
    r = appcheck.check("t.html", tmp_path)
    assert r["on_a_phone"].startswith(said) and said in vision.collect("t.html", tmp_path)[2]
    assert said in proof.note([("t.html", {"checked": r["checked"], "phone": r["on_a_phone"]}, [], True)], [], {}, [])
    _html(tmp_path, "u.html", f"<div style='overflow:hidden'><table>{row}</table></div>")  # this one really is cut off
    r = appcheck.check("u.html", tmp_path)
    assert "on_a_phone" not in r and r["problems"]


def test_only_what_changed_is_shown_again(tmp_path):
    import types
    s, files = types.SimpleNamespace(), [str(tmp_path / f"page-{n}.jpg") for n in (1, 2, "phone")]
    for i, f in enumerate(files):
        Image.new("RGB", (40, 40), (i * 60, 0, 0)).save(f)
    kinds = lambda: [b.get("text") or b["type"] for b in mcp_http.new_pictures(s, files)]
    first = kinds()
    assert first[1:] == ["image"] * 3 and "then on a phone" in first[0]
    assert kinds() == ["It looks exactly as it did the last time you checked."]
    Image.new("RGB", (40, 40), (0, 200, 0)).save(files[1])
    again = kinds()
    assert again[1:] == ["image"] and "Here: page-2. The other 2 look exactly" in again[0]


@chrome
def test_review_gets_every_screen_the_phone_and_a_game_in_play(tmp_path):
    _html(tmp_path, "w.html", "<h1>Hi</h1><div style='height:1500px'></div>")
    kind, pics, note = vision.collect("w.html", tmp_path)
    assert kind == "web" and [p.name for p in pics] == ["look-1.png", "look-2.png", "look-phone.png"] and "Picture 3 is the same page on a phone" in note
    (tmp_path / "g.html").write_text("<!doctype html><style>body{margin:0}</style><canvas id=c></canvas><script>const c=document.getElementById('c'),"
                                     "x=c.getContext('2d');c.width=innerWidth;c.height=innerHeight;let t=0;(function f(){t++;x.fillStyle='#000';"
                                     "x.fillRect(0,0,c.width,c.height);x.fillStyle='#0f0';x.fillRect(t*9%c.width,200,99,99);requestAnimationFrame(f)})()</script>")
    kind, pics, _ = vision.collect("g.html", tmp_path)
    assert kind == "game" and pics[0].name == "review.jpg"
    with pytest.raises(ValueError, match="failed"):
        vision.collect("w.html", tmp_path, [{"expect_text": "never there"}])


@chrome
def test_pdf_build_reports_what_print_gets_wrong(tmp_path):
    _html(tmp_path, "b.html", _pages("<h1>One</h1><p>Plenty of text on the cover of this one.</p>",
                                     "<h2>Specs</h2><p style='font-size:6pt'>Far too small to read on paper</p><small style='font-size:7pt'>And this</small><div style='height:400mm'></div>", "")
          + "<img src='https://example.com/x.jpg'>")
    r = appcheck.to_pdf("b.html", "out/b.pdf", tmp_path)
    text = " ".join(r["problems"])
    assert (tmp_path / "out/b.pdf").read_bytes()[:5] == b"%PDF-" and r["pages"] >= 3 and Path(r["screenshot"]).is_file()
    assert "'Far too small to read on paper' 6 pt, 'And this' 7 pt." in text and "'Specs' cuts off" in text and "Page 3 is almost empty" in text and "only files in the project" in text
    kind, pics, _ = vision.collect("out/b.pdf", tmp_path)
    assert kind == "pdf" and len(pics) == r["pages"]
    with pytest.raises(ValueError, match="must end in .pdf"):
        appcheck.to_pdf("b.html", "b.txt", tmp_path)
    with pytest.raises(ValueError, match="outside the project"):
        appcheck.to_pdf("b.html", "../b.pdf", tmp_path)


@chrome
def test_pdf_build_good_page_has_no_problems_and_gets_margins(tmp_path):
    _html(tmp_path, "m.html", "<h1>Memo</h1><p>One paragraph of ordinary text, at the usual size.</p>")
    r = appcheck.to_pdf("m.html", "m.pdf", tmp_path)
    assert r["problems"] == [] and r["pages"] == 1
    im = Image.open(tmp_path / ".luma/render/m.pdf/page-1.png").convert("L")
    assert im.crop((0, 0, 40, im.height)).getextrema()[0] > 250  # no @page rule, so nothing touches the paper's edge


@pytest.mark.skipif(not (shutil.which("soffice") or Path("/opt/homebrew/bin/soffice").exists()), reason="needs LibreOffice")
def test_pdf_build_from_word(tmp_path):
    from docx import Document
    d = Document()
    d.add_paragraph("Hello from Word")
    d.save(tmp_path / "w.docx")
    assert appcheck.to_pdf("w.docx", "w.pdf", tmp_path)["pages"] == 1 and (tmp_path / "w.pdf").is_file()


def test_not_a_pdf_is_said_plainly(tmp_path):
    (tmp_path / "x.pdf").write_text("hello")
    with pytest.raises(ValueError, match="isn't a PDF"):
        vision.collect("x.pdf", tmp_path)


@chrome
def test_drawing_is_reviewed(tmp_path):
    (tmp_path / "logo.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10" fill="#f00"/></svg>')
    kind, pics, _ = vision.collect("logo.svg", tmp_path)
    assert kind == "image" and (255, 0, 0) in {c for _, c in Image.open(pics[0]).convert("RGB").getcolors(1 << 24)}


def test_review_says_how_much_it_saw(tmp_path, monkeypatch):
    for i in range(14):
        Image.new("RGB", (50, 50), "white").save(tmp_path / f"p-{i + 1}.png")
    pics = [tmp_path / f"p-{i + 1}.png" for i in range(14)]

    async def fake(path, root, focus=None, model=None, actions=None):
        return {"review": "fine\nOverall: 4/5", "images": 12, "of": 14, "pictures": [str(p) for p in pics[:12]], "type": "pdf", "score": "4"}
    monkeypatch.setattr(vision, "review", fake)

    async def emit(*a):
        pass
    out = asyncio.run(mcp_http._visual(SimpleNamespace(meta={"dir": str(tmp_path)}, emit=emit), {"path": "x.pdf"}))
    assert "reviewed 12 of 14 pictures" in out and "to p-12.png" in out


@chrome
def test_result_carries_the_picture_once(tmp_path):
    _html(tmp_path, "a.html", "<h1>Hi</h1>")
    seen = []

    async def emit(kind, data):
        seen.append((kind, data["kind"]))
    s = SimpleNamespace(meta={"dir": str(tmp_path)}, emit=emit)

    def call(name, args):
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
        return asyncio.run(mcp_http.handle(s, msg))["result"]["content"]
    first = call("app_check", {"path": "a.html"})
    assert json.loads(first[0]["text"])["ok"] and first[1]["type"] == "image" and len(first[1]["data"]) > 500
    assert "exactly as it did" in call("app_check", {"path": "a.html"})[1]["text"]
    _html(tmp_path, "a.html", "<h1>Changed</h1>")
    assert call("app_check", {"path": "a.html"})[1]["type"] == "image"
    assert call("pdf_build", {"path": "a.html", "out_path": "a.pdf"})[1]["type"] == "image" and ("artifact", "pdf") in seen


def _other_pdf(tmp):
    d = tmp.with_name(tmp.name + "-other")  # outside the project
    d.mkdir()
    _html(d, "o.html", "<p>Something else entirely</p>")
    return appcheck.to_pdf("o.html", "o.pdf", d)["path"]


@chrome
def test_goal_check_judges_the_pdf_a_page_was_written_for(tmp_path):
    work = tmp_path / "brochure"
    work.mkdir()
    _html(work, "b.html", _pages("<h1>Cover of the thing</h1>", "<h1>Page two of it</h1>"))
    sess = SimpleNamespace(meta={"dir": str(tmp_path)}, dir=tmp_path / "sess")
    run = {"since": time.time() - 60, "check": None}
    shutil.copy(_other_pdf(tmp_path), work / "downloaded.pdf")
    v = asyncio.run(pursue.look(sess, run, "t"))
    assert not v.get("printed") and Path(v["pictures"][0]).name == "t.jpg"  # a PDF that only happens to be there isn't the work

    async def emit(*a):
        pass
    sess.emit = emit
    asyncio.run(mcp_http._make(sess, "pdf_build", {"path": "brochure/b.html", "out_path": "brochure/B.pdf"}))
    v = asyncio.run(pursue.look(sess, run, "t"))
    assert [Path(p).name for p in v["pictures"]] == ["page-1.png", "page-2.png"] and v["problems"] == [] and "B.pdf: 2 pages" in v["how"]
    assert "pdf_build" in pursue.howto(v["folder"], run, ["make a brochure"], v["printed"])
    later = time.time() + 30
    os.utime(work / "b.html", (later, later))
    v = asyncio.run(pursue.look(sess, run, "t"))
    assert any("out of date" in p for p in v["problems"])


APP = """import SwiftUI
@main struct Demo: App { var body: some Scene { WindowGroup("Demo") { Color.red.frame(width: 300, height: 200) } } }
"""


@pytest.mark.skipif(not shutil.which("swift") or not macshot.SRT.exists(), reason="needs Swift and the sandbox")
def test_mac_app_is_seen(tmp_path):
    (tmp_path / "Sources/Demo").mkdir(parents=True)
    (tmp_path / "Sources/Demo/DemoApp.swift").write_text(APP)
    (tmp_path / "Package.swift").write_text('// swift-tools-version:5.9\nimport PackageDescription\nlet package = Package(name: "Demo", '
                                            'platforms: [.macOS(.v14)], targets: [.executableTarget(name: "Demo")])\n')
    with pytest.raises(ValueError, match="isn't built yet"):
        macshot.shoot(".", tmp_path)
    r = subprocess.run(["swift", "build"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-500:]
    kind, pics, _ = vision.collect("Sources/Demo/DemoApp.swift", tmp_path)
    assert kind == "mac"
    red = sum(n for n, (a, b, c) in Image.open(pics[0]).convert("RGB").getcolors(1 << 24) if a > 180 and b < 90 and c < 90)
    assert macshot.shoot(".", tmp_path)["windows"][0]["title"] == "Demo"

    async def emit(*a):
        pass
    out = asyncio.run(mcp_http._make(SimpleNamespace(meta={"dir": str(tmp_path)}, emit=emit), "app_check", {"path": ".", "actions": [{"click": "x"}]}))
    assert "no control" in out[0]["text"] and json.loads(out[0]["text"])["ok"] is False  # it was tried, and says what there is
    assert red > 20_000 and (tmp_path / ".luma/render/Demo/window-1-dark.png").is_file()
    later = time.time() + 30
    os.utime(tmp_path / "Sources/Demo/DemoApp.swift", (later, later))
    with pytest.raises(ValueError, match="changed after the last build"):
        macshot.shoot(".", tmp_path)


# ---- 2026-12-14: checking against what was asked ------------------------------
def test_what_changed_and_was_not_looked_at(tmp_path):
    import os
    import time
    from lumacode import outputs
    page, css, note = tmp_path / "index.html", tmp_path / "css" / "a.css", tmp_path / "notes.md"
    css.parent.mkdir()
    for f in (page, css, note):
        f.write_text("x")
    name = os.path.realpath(page)
    assert outputs.unseen([str(page), str(note)], {}) == {name: "app_check"}
    looks = {name: time.time() + 1}
    assert outputs.unseen([str(page), str(css)], looks) == {}
    os.utime(css, (time.time() + 9, time.time() + 9))  # a style sheet changed after the look counts for its page
    assert outputs.unseen([str(css)], looks) == {name: "app_check"}
    assert "app_check on" in outputs.look_note({name: "app_check"}) and "what the user asked for" in outputs.look_note({name: "app_check"})


def test_the_review_is_told_what_was_asked_and_shown_the_reference(tmp_path, monkeypatch):
    from PIL import Image
    from lumacode import mcp_http, vision
    for n in ("ref", "work"):
        Image.new("RGB", (40, 30), "white").save(tmp_path / f"{n}.png")
    body = vision.build_body("web", ["u1", "u2"], None, {"id": "m"}, asks="1. Make the header green", refs=1)
    text = body["messages"][0]["content"][0]["text"]
    assert "Make the header green" in text and "The first 1 picture is theirs" in text and 'Asked: ... -> yes' in text
    assert "Asked" not in vision.build_body("web", ["u1"], None, {"id": "m"})["messages"][0]["content"][0]["text"]
    (tmp_path / "events.jsonl").write_text('{"ts": "t", "type": "user", "text": "Make the header green like this"}\n')
    got = {}

    async def review(path, root, focus=None, **kw):
        got.update(kw)
        return {"review": "ok", "score": "4", "images": 1, "of": 1, "pictures": [str(tmp_path / "work.png")]}
    monkeypatch.setattr(vision, "review", review)

    class S:
        meta, events = {"dir": str(tmp_path), "pictures": ["ref.png", "gone.png"]}, tmp_path / "events.jsonl"

        async def emit(self, *a):
            pass
    s = S()
    asyncio.run(mcp_http._visual(s, {"path": "work.png"}))
    assert "header green" in got["asks"] and got["refs"] == [str(tmp_path / "ref.png")]
    assert str((tmp_path / "work.png").resolve()) in s.looks


def test_rendered_pages_come_back_as_a_picture(tmp_path):
    from PIL import Image
    from lumacode import mcp_http
    pngs = []
    for i in range(3):
        pngs.append(str(tmp_path / f"p{i}.png"))
        Image.new("RGB", (160, 90), "white").save(pngs[-1])
    s = type("S", (), {})()
    out = mcp_http._pages(s, str(tmp_path / "d.pptx"), {"pngs": pngs})
    assert [x["type"] for x in out] == ["text", "image"] and (tmp_path / "sheet.jpg").is_file()
    assert len(s.looks) == 1
