import time
from pathlib import Path

import pytest

from lumacode import appcheck

pytestmark = pytest.mark.skipif(not Path("/Applications/Google Chrome.app").exists(), reason="needs Chrome")


def _page(tmp, name, body):
    (tmp / name).write_text(f"<!doctype html><html><head><meta charset=utf-8><title>t</title></head><body>{body}</body></html>")
    return name


def test_clean_page_ok(tmp_path):
    r = appcheck.check(_page(tmp_path, "a.html", "<p>hi</p>"), tmp_path)
    assert r["ok"], r
    assert Path(r["screenshot"]) == tmp_path / ".luma/render/a/app.png" and Path(r["screenshot"]).exists()


def test_console_error_reported(tmp_path):
    r = appcheck.check(_page(tmp_path, "b.html", "<script>console.error('boom')</script>"), tmp_path)
    assert not r["ok"] and any("boom" in e for e in r["console_errors"])


def test_external_script_blocked(tmp_path):
    r = appcheck.check(_page(tmp_path, "c.html", '<script src="https://example.com/x.js"></script>'), tmp_path)
    assert not r["ok"] and any("example.com" in f["url"] for f in r["failed_requests"])


def test_action_flow(tmp_path):
    body = ('<input id="n"><button id="go" onclick="document.getElementById(\'o\').textContent=\'Hello \'+'
            'document.getElementById(\'n\').value">Go</button><div id="o"></div>')
    acts = [{"fill": "#n", "text": "Ada"}, {"click": "#go"}, {"expect_text": "Hello Ada"}, {"reload": True},
            {"eval": "document.getElementById('o').textContent"}, {"expect_text": "never there"}]
    r = appcheck.check(_page(tmp_path, "d.html", body), tmp_path, acts)
    assert [s["ok"] for s in r["steps"]] == [True, True, True, True, True, False]
    assert r["steps"][4]["result"] == "''"


def test_a_time_is_found_whatever_space_it_has(tmp_path):
    r = appcheck.check(_page(tmp_path, "t.html", "<p>At 9:30\u202fAM, 0 done</p>"), tmp_path, [{"expect_text": "9:30 am"}, {"expect_gone": "Done"}, {"expect_gone": "9:30 AM"}])
    assert [s["ok"] for s in r["steps"]] == [True, True, False]  # browsers write a narrow space before AM


def test_settle_waits_for_animations():
    """_settle waits on running animations for at most 3 s, and never fails the check."""
    calls = []

    class Page:
        def wait_for_function(self, script, timeout=None):
            calls.append((script, timeout))

    appcheck._settle(Page())
    script, timeout = calls[0]
    assert timeout == 3000 and "getAnimations" in script and "running" in script, calls

    class Endless:
        def wait_for_function(self, script, timeout=None):
            raise TimeoutError  # what Playwright raises when an animation never ends

    appcheck._settle(Endless())

    class Broken:
        def wait_for_function(self, script, timeout=None):
            raise Exception("boom")

    appcheck._settle(Broken())


def test_settle_waits_on_a_real_page(tmp_path):
    from playwright.sync_api import sync_playwright
    fade = "<style>@keyframes a{from{opacity:0}to{opacity:1}}div{animation:a 2s}</style><div>x</div>"
    endless = "<style>@keyframes s{to{transform:rotate(1turn)}}div{animation:s 1s infinite}</style><div>x</div>"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(fade)
        t0 = time.monotonic()
        appcheck._settle(page)
        waited = time.monotonic() - t0
        running = page.evaluate("() => document.getAnimations().filter(a => a.playState === 'running').length")
        assert waited >= 1.5 and running == 0, (waited, running)
        page.set_content(endless)
        t0 = time.monotonic()
        appcheck._settle(page)  # an endless animation must not hang the check
        assert time.monotonic() - t0 < 3.5
        browser.close()


def test_mac_app_is_not_a_page(tmp_path):
    (tmp_path / "Package.swift").write_text("")
    with pytest.raises(ValueError, match="Mac app, not a page"):
        appcheck.check("Package.swift", tmp_path)


GAME = """<!doctype html><meta charset=utf-8><style>html,body{margin:0;height:100%;overflow:hidden;background:#000}canvas{display:block}</style>
<canvas id=c></canvas><button id=b style="position:fixed;left:40%;top:50%">Start</button><script>
const c=document.getElementById('c'),x=c.getContext('2d');let on=false,t=0;
function fit(){c.width=WIDTH;c.height=innerHeight}fit();addEventListener('resize',fit);
document.getElementById('b').onclick=e=>{on=true;e.target.remove()};
(function f(){x.fillStyle='#000';x.fillRect(0,0,c.width,c.height);if(on){t++;CRASH x.fillStyle='#0f0';x.fillRect((t*9)%c.width,200,220,220)}requestAnimationFrame(f)})()</script>"""


def test_play_full_window_game_has_no_problems(tmp_path):
    (tmp_path / "g.html").write_text(GAME.replace("WIDTH", "innerWidth").replace("CRASH", ""))
    r = appcheck.play("g.html", tmp_path, seconds=3)
    assert r["ok"] and r["problems"] == [], r
    assert r["facts"]["started_with"] == "Start" and r["facts"]["canvas_share"] >= 0.99 and Path(r["sheet"]).exists()


def test_play_catches_crash_after_start_and_small_canvas(tmp_path):
    (tmp_path / "g.html").write_text(GAME.replace("WIDTH", "400").replace("CRASH", "if(t>30)undefined.length;"))
    r = appcheck.play("g.html", tmp_path, seconds=3)
    text = " ".join(r["problems"])
    assert not r["ok"] and "throws errors" in text and "(line " in text and "fills only 28%" in text and "froze" in text
    assert appcheck.check("g.html", tmp_path)["ok"]  # the old check never pressed Start, so it saw nothing wrong


def test_play_ordinary_page_checks_phone_width(tmp_path):
    _page(tmp_path, "w.html", "<h1>Hi</h1><div style='width:900px'>wide</div>")
    r = appcheck.play("w.html", tmp_path, seconds=3)
    assert r["problems"] == ["The page scrolls sideways at phone width."]


# ---- the game kit ----------------------------------------------------------
KIT = Path(__file__).resolve().parents[1] / "lumacode" / "builtin_skills" / "game"


def test_kit_example_plays_without_problems(tmp_path):
    page, mark = (KIT / "kit/game.html").read_text(), "/* GAME GOES HERE */"
    assert page.count(mark) == 1
    (tmp_path / "index.html").write_text(page.replace(mark, (KIT / "kit/example.js").read_text()))
    r = appcheck.play("index.html", tmp_path, 6)
    assert r["ok"] and r["problems"] == [] and r["facts"]["canvas_share"] == 1, r


def test_guide_names_only_what_the_kit_has():
    import re
    used = set(re.findall(r"\bK\.([a-zA-Z]+)", (KIT / "SKILL.md").read_text() + (KIT / "kit/example.js").read_text()))
    page = (KIT / "kit/game.html").read_text()
    missing = [n for n in used if not re.search(rf"\bK\.{n} = |\bK = \{{[^\n]*\b{n}:", page)]
    assert used and not missing, missing


def test_actions_said_the_way_other_tools_say_them():
    from lumacode.appcheck import in_words
    for said, meant in [
        ({"click": "Save"}, [{"click": "Save"}]),
        ([{"fill": 2, "text": "Ada"}], [{"fill": 2, "text": "Ada"}]),
        ([{"type": "Ada", "into": "Name"}], [{"fill": "Name", "text": "Ada"}]),
        ([{"type": "Name", "text": "Ada"}], [{"fill": "Name", "text": "Ada"}]),
        ([{"action": "type", "selector": "#n", "text": "Ada"}], [{"fill": "#n", "text": "Ada"}]),
        ([{"type": "click", "selector": "#go"}, {"action": "press", "key": "Enter"}], [{"click": "#go"}, {"press": "Enter"}]),
        ([{"action": "click", "text": "Save"}, {"action": "wait", "ms": 200}], [{"click": "Save"}, {"wait_ms": 200}]),
        ([{"action": "reload"}, {"tap": "Go"}], [{"reload": True}, {"click": "Go"}]),
        ([{"fill": 1, "value": "Ada", "press": "Enter"}], [{"fill": 1, "text": "Ada"}, {"press": "Enter"}]),
        ([{"click": "Save", "expect_text": "Ada"}], [{"click": "Save"}, {"expect_text": "Ada"}]),
        ([{"drag": "#a", "to": "#b"}], [{"drag": "#a", "to": "#b"}]),
        ([{"dance": 1}, 7], [{"dance": 1}, 7]),  # refused later, with the list of what there is
        ('[{"click": "Save"}]', [{"click": "Save"}]),
    ]:
        assert in_words(said) == meant, said
    with pytest.raises(ValueError):
        in_words("click Save")


def test_what_breaks_when_the_file_itself_is_opened(tmp_path):
    (tmp_path / "app.js").write_text("document.getElementById('n').textContent = 'ready'")
    (tmp_path / "d.json").write_text('{"n": "ready"}')
    load = "<p id=n>waiting</p><script>fetch('d.json').then(r => r.json()).then(d => n.textContent = d.n)%s</script>"
    for name, body, said in [("module.html", "<p id=n></p><script type=module src=app.js></script>", "app.js (a module)"),
                             ("data.html", load % "", "d.json (fetch)"),
                             ("fallback.html", load % ".catch(() => n.textContent = 'ready')", None),
                             ("plain.html", "<p id=n></p><script src=app.js></script>", None)]:
        r = appcheck.check(_page(tmp_path, name, body), tmp_path)
        assert said in r["as_file"] if said else "as_file" not in r, (name, r)
