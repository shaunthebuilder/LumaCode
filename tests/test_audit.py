"""audit: every kind of fault is found on a page made to have it, and a good page is left alone."""
import time
from pathlib import Path

import pytest

from lumacode import appcheck, audit

pytestmark = pytest.mark.skipif(not Path("/Applications/Google Chrome.app").exists(), reason="needs Chrome")
VIEW = '<meta name="viewport" content="width=device-width, initial-scale=1">'


def _run(tmp, body, head=VIEW, **kw):
    p = tmp / "p.html"
    p.write_text(f"<!doctype html><html lang=en><head><meta charset=utf-8><title>t</title>{head}</head><body>{body}</body></html>")
    with appcheck._open(p, tmp, (1280, 800)) as (page, _):
        return audit.run(page, page.url, **kw)


def _one(lines, *parts):
    """The one sentence that has all the parts."""
    hits = [x for x in lines if all(p in x for p in parts)]
    assert len(hits) == 1, (parts, lines)
    return hits[0]


def test_blank(tmp_path):
    r = _run(tmp_path, "<div id=app></div><script>/* never renders */</script>")
    assert r["problems"] == ["The page shows nothing at all."]
    assert r["looked_at"] == ["desktop", "phone"] and r["phone"][0][0] == "phone, screen 1 of 1" and r["phone"][0][1][:4] == b"\x89PNG"


ROW = "<table id=%s><tr>" + "".join(f"<td style='padding:12px'>Column {i}</td>" for i in range(9)) + "</tr></table>"


@pytest.mark.parametrize("body, faulty", [
    (f"<div style='overflow:hidden'>{ROW % 'boxed'}</div>", True),
    (f"<style>body{{overflow-x:hidden}}</style>{ROW % 'boxed'}", True),  # the quick fix for a page that scrolls sideways
    (f"<style>body{{overflow-x:hidden}}</style><div style='overflow-x:auto'>{ROW % 'fine'}</div>", False),
    (f"<style>body{{overflow-x:hidden}}</style><p>Hi</p><div style='position:absolute;left:100vw;width:100vw'>{ROW % 'drawer'}</div>", False),
    ("<div style='overflow:hidden'><table style='width:100%;table-layout:fixed'><tr><td>Name</td><td style='overflow:hidden;text-overflow:ellipsis;"
     "white-space:nowrap'>A very long description that ends in three dots on purpose here</td></tr></table></div>", False)])
def test_a_table_that_loses_its_columns(tmp_path, body, faulty):
    r = _run(tmp_path, body, press=False)
    if not faulty:
        assert r["problems"] == [], r["problems"]
    else:
        assert "table#boxed" in _one(r["problems"], "On a phone, these tables lose their last columns")


def test_a_drawing_of_boxes_is_not_blank(tmp_path):
    assert _run(tmp_path, "<div style='width:200px;height:200px;background:teal'></div>")["problems"] == []


def test_text_and_pictures(tmp_path):
    r = _run(tmp_path, """<p id=a>Total: $undefined</p><p id=b>NaN items</p><p id=c>[object Object]</p><p id=d>Hello {{name}}</p>
      <p id=e>Lorem ipsum dolor</p><p id=f>Due Invalid Date</p><p id=g>Hi ${user}</p><p id=h>undefined</p>
      <p id=ok1>The word undefined is fine in prose.</p><p id=ok2><code>NaN</code> and "NaN" too</p>
      <img id=gone src="missing.png" alt="Chart"><img src="https://example.com/x.png" alt="Far">""", press=False)
    left = _one(r["problems"], "filled in")
    assert "p#a" in left and "and 3 more" in left and "ok1" not in left and "ok2" not in left
    assert '"Chart" (img#gone) src="missing.png"' in _one(r["problems"], "don't load")
    assert '"Far"' in _one(r["notes"], "come from the web")


def test_layout(tmp_path):
    r = _run(tmp_path, """<table id=totals style="width:600px"><tr><td>Q3 totals</td><td>12</td></tr></table>
      <div id=cut style="width:80px;height:20px;overflow:hidden;white-space:nowrap">A long line that does not fit in here</div>
      <div style="position:relative;height:60px"><p id=one style="position:absolute;top:0;left:0;margin:0">First text here</p>
        <p id=two style="position:absolute;top:3px;left:10px;margin:0">Second text here</p></div>
      <div style="position:relative;width:200px;height:40px"><button id=under onclick="this.textContent='x'">Buy now</button>
        <div id=lid style="position:absolute;inset:0"></div></div>
      <p id=faint style="color:#bbb">Hard to read</p><p id=pale style="color:#888">Not so easy</p>""")
    side = _one(r["problems"], "sideways")
    assert side.startswith('On a phone, the page scrolls sideways: "Q3 totals 12" (table#totals) sticks out 2'), side
    assert "div#cut" in _one(r["problems"], "Text is cut off")
    assert "p#one" in _one(r["problems"], "lie on each other", "p#two")
    assert "button#under" in _one(r["problems"], "can't be pressed", "is under div#lid")
    assert '"Hard to read" (p#faint) 1.9 to 1, #bbbbbb on #ffffff' in _one(r["problems"], "too faint")
    assert "p#pale) 3.5 to 1" in _one(r["notes"], "a little faint")


def test_dark_only(tmp_path):
    r = _run(tmp_path, "<p id=x>Reads well by day</p>", VIEW + """<style>#x{color:#222}
      @media (prefers-color-scheme:dark){body{background:#111}}</style>""")
    assert r["looked_at"] == ["desktop", "phone", "dark"]
    assert len(r["problems"]) == 1 and r["problems"][0].startswith("In dark mode, text is too faint")


def test_notes(tmp_path):
    r = _run(tmp_path, """<p style="font-size:8px" id=tiny>Fine print</p><button id=bare onclick="document.title+='x'"><svg width=30 height=30></svg></button>
      <a href="#nowhere" id=lost style="display:block">Prices</a><p>Read <a href="#tiny">this</a> first.</p>""", head="", press=False)
    assert r["problems"] == []
    assert "p#tiny) 8.0 px" in _one(r["notes"], "very small")
    assert "button#bare" in _one(r["notes"], "screen reader")
    assert "a#lost) goes to #nowhere" in _one(r["notes"], "isn't on the page")
    tap = _one(r["notes"], "On a phone, these are hard to hit")
    assert "a#lost" in tap and '"this"' not in tap
    _one(r["notes"], "viewport")


def test_pressing(tmp_path):
    r = _run(tmp_path, """<button class=export>Export</button><button id=dead>Share</button><button id=idle>Clear done</button>
      <button id=calc>7</button><input id=out aria-label=Result><button id=logs>Log</button><a href="#" id=stub>Terms</a>
      <button id=open>Open</button><div id=panel hidden><button id=inner>Send</button></div>
      <button role=tab aria-selected=true id=tab>Now</button>
      <script>
      const on = (s, f) => document.querySelector(s).addEventListener('click', f);
      on('.export', () => { const x = null; x.go(); }); on('#idle', () => { document.querySelectorAll('.done').forEach(e => e.remove()); });
      on('#calc', () => { document.querySelector('#out').value += '7'; }); on('#logs', () => console.error('no such list'));
      on('#open', () => { document.querySelector('#panel').hidden = false; }); on('#inner', () => { missing(); });
      </script>""")
    assert "TypeError: Cannot read properties of null (reading 'go') (line " in _one(r["problems"], 'Pressing "Export" (button.export) throws: ')
    _one(r["problems"], '"Log" (button#logs)', "no such list")
    _one(r["problems"], 'Pressing "Send" (button#inner) after "Open" (button#open) throws: ReferenceError: missing is not defined')
    dead = _one(r["problems"], "no code handles them")
    assert "button#dead" in dead and "a#stub" in dead and "tab" not in dead and "calc" not in dead
    assert '"Clear done" (button#idle)' in _one(r["notes"], "changed nothing")
    assert r["pressed"] == 9


def test_a_press_that_never_ends(tmp_path):
    r = _run(tmp_path, "<button id=a onclick='for(;;);'>Count</button><button id=b onclick='boom()'>Next</button>")
    _one(r["problems"], '"Count" (button#a) freezes')
    _one(r["problems"], '"Next" (button#b) throws')


def test_a_page_that_needs_the_web_is_only_noted(tmp_path):
    r = _run(tmp_path, '<button onclick="new Chart()">Draw</button>', VIEW + '<script src="https://cdn.example.com/chart.js"></script>')
    assert r["problems"] == [] and "cdn.example.com" in r["notes"][0]


GOOD_HEAD = VIEW + """<style>
:root{--bg:#fff;--ink:#1a1a1a;--line:#ddd;--accent:#0b5cad} *{box-sizing:border-box}
@media (prefers-color-scheme:dark){:root{--bg:#15171a;--ink:#eee;--line:#333;--accent:#8ec5ff}.btn{color:#111}}
html{scroll-behavior:smooth} body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui}
header{position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line);padding:12px 16px;z-index:5}
a{color:inherit} main{padding:16px;max-width:900px;margin:auto} .btn{background:var(--accent);color:var(--bg);border:0;padding:10px 16px;border-radius:8px}
.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap}
.hero{background:linear-gradient(120deg,#123,#456);color:#fff;padding:40px;border-radius:12px;position:relative;overflow:hidden}
.hero::after{content:"";position:absolute;right:-60px;top:-60px;width:200px;height:200px;border-radius:50%;background:#ffffff22}
.wrap{overflow-x:auto} table{min-width:800px;table-layout:fixed;width:100%} td{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;padding:8px}
.carousel{overflow:hidden} .track{display:flex;transition:transform .2s} .slide{flex:0 0 100%;padding:30px}
.modal{position:fixed;inset:0;display:grid;place-items:center;background:#0008;opacity:0;visibility:hidden;transition:.25s}
.modal.open{opacity:1;visibility:visible} .modal>div{background:var(--bg);padding:24px;border-radius:12px}
.tab{background:none;border:0;padding:12px;color:inherit} .tab.active{border-bottom:3px solid var(--accent)}
.card{position:relative;margin-top:16px;padding:16px;border:1px solid var(--line)} .badge{position:absolute;top:-12px;right:12px;background:#123;color:#fff;padding:2px 8px}
.ghost{position:absolute;left:12px;top:-10px;font-size:70px;color:#8882;pointer-events:none} .pulse{animation:p 2s infinite} @keyframes p{50%{opacity:.4}} h1{line-height:1;overflow:hidden}
</style>"""
GOOD = """<header><a href="#" class=logo>Acme</a> <a href="#list" style="padding:8px">Tasks</a></header><main>
<section class=hero><h1>Plan your week</h1><p>White words on a gradient.</p></section><span class=sr-only>Three tasks loaded</span>
<div role=tablist><button class="tab active" role=tab aria-selected=true>All</button><button class=tab role=tab aria-selected=false>Done</button></div>
<div class=wrap><table><tr><td>A long description that cannot possibly fit into the narrow column it was given here</td><td>Two</td><td>Three</td></tr></table></div>
<div class=carousel><div class=track><div class=slide>Slide one</div><div class=slide>Slide two</div></div></div><button class=btn id=next>Next slide</button>
<details><summary>More</summary><p>Hidden until opened</p></details>
<section id=list class=card><span class=badge>New</span><b class=ghost>01</b><p>Buy milk</p><button class=btn id=copy>Copy</button> <button class=btn id=del>Delete</button>
<button class=btn id=clear>Clear completed</button> <button class=btn disabled style="opacity:.3">Sync</button> <span class=pulse>Live</span></section>
<form id=f><label>Name <input required name=n></label> <button class=btn>Save</button> <button class=btn type=reset>Reset</button></form>
<p style="height:900px">Some more words.</p></main>
<div class=modal role=dialog aria-modal=true aria-hidden=true><div><p>Delete this task?</p><button class=btn id=yes>Yes, delete</button> <button class=btn id=no>Keep it</button></div></div>
<script>
const $ = s => document.querySelector(s), hits = [];
document.querySelectorAll('.tab').forEach(t => t.onclick = () => document.querySelectorAll('.tab').forEach(o => {
  if (o.classList.contains('active') !== (o === t)) { o.classList.toggle('active'); o.setAttribute('aria-selected', o === t); } }));
$('#next').onclick = () => { $('.track').style.transform = 'translateX(-100%)'; };
$('#copy').onclick = () => navigator.clipboard.writeText('Buy milk');
const show = on => { $('.modal').classList.toggle('open', on); $('.modal').setAttribute('aria-hidden', !on); };
$('#del').onclick = () => show(true); $('#no').onclick = () => show(false);
$('#yes').onclick = () => { $('#list p').remove(); show(false); };
$('#clear').onclick = () => { document.querySelectorAll('.done').forEach(e => e.remove()); };
$('#f').onsubmit = e => { e.preventDefault(); document.title = 'Saved'; };
</script>"""


def test_a_good_page_is_left_alone(tmp_path):
    t = time.monotonic()
    r = _run(tmp_path, GOOD, GOOD_HEAD)
    took = time.monotonic() - t
    assert r["problems"] == [], r
    assert r["looked_at"] == ["desktop", "phone", "dark"] and 1 < len(r["phone"]) <= 3
    # two tabs, next, copy, delete, clear, save, reset, then the dialog's two
    assert r["pressed"] == 10 and "button#clear" in _one(r["notes"], "changed nothing")
    assert took < 9, took  # with the browser's own start


def test_dialog_buttons_are_really_pressed(tmp_path):
    r = _run(tmp_path, GOOD.replace("$('#list p').remove();", "nope();"), GOOD_HEAD)
    _one(r["problems"], '"Yes, delete" (button#yes) after "Delete" (button#del) throws: ReferenceError: nope is not defined')
