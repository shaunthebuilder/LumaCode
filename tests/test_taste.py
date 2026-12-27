"""Taste: what makes a page look machine-made is measured, and visual work gets the design guide."""
import re

import pytest

from lumacode import appcheck, audit, crafts, skills

SLOP = """<!doctype html><meta charset=utf-8><style>
body{margin:0;background:#fff;color:#333;font-family:Inter,system-ui,sans-serif;text-align:center}
header{background:linear-gradient(135deg,#667eea,#764ba2);color:#fff;padding:60px}
h1{font-size:30px} h2{background:linear-gradient(90deg,#6366f1,#a855f7);-webkit-background-clip:text;color:transparent}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:20px;padding:40px}
.card{border-radius:16px;box-shadow:0 4px 12px #0002;padding:24px}
.tip{border-left:4px solid #6366f1;background:#f5f5ff;border-radius:8px;padding:12px;margin:12px;text-align:left}
.k{font-size:12px;letter-spacing:.1em;text-transform:uppercase}
</style><header><h1>Unlock the Magic of Tea</h1><p>Discover a seamless journey through the world of flavour and calm today.</p></header>
<p class=k>Features</p><h2>Why tea works so well</h2><div class=grid>""" + "".join(
    f"<div class=card><div>{e}</div><h3>{t}</h3><p>A short line about this thing that says very little of any use at all.</p></div>" for e, t in (("🍃", "Fresh"), ("🔥", "Hot"), ("✨", "Magic"))) + """</div>
<p class=k>Steps</p><h2>How it is made in the pot</h2><p>Boil the water and pour it over the leaves for a while.</p><p class=k>More</p><h2>What to eat with it later</h2>
<div class=tip>Tip: warm the pot before you pour the water in.</div><div class=tip>Tip: never leave the leaves in for an hour.</div>"""

GOOD = """<!doctype html><meta charset=utf-8><style>
body{margin:0;background:#F4EEDF;color:#2B2A26;font:400 18px/1.55 "Avenir Next",sans-serif}
main{padding:60px 8vw} h1{font:600 92px/1 "Iowan Old Style",Georgia,serif;margin:0} h2{font:600 38px/1.1 "Iowan Old Style",Georgia,serif;color:#A8421F}
</style><main><h1>The night train to Jaisalmer</h1>""" + "".join(f"<h2>Stop {n}</h2><p>The train waits here for twenty minutes, long enough to buy tea from the man with the brass kettle and hear one story.</p>" for n in range(4)) + "</main>"


def look(tmp_path, html, sheet=False):
    p = tmp_path / "p.html"
    p.write_text(html)
    with appcheck._open(p, tmp_path, (1280, 800)) as (page, _):
        return "\n".join(audit.taste(page, sheet))


def test_a_page_nobody_designed_is_told_so_and_a_designed_one_isnt(tmp_path):
    said = look(tmp_path, SLOP)
    assert len(said.splitlines()) == 6  # the worst six, not a flood
    for x in ("blue-violet gradient", "Letters filled with a gradient", "equal cards, each with an icon", "nothing leads"):
        assert x in said, (x, said)
    assert look(tmp_path, GOOD) == ""


def test_a_quiet_tool_isnt_asked_for_a_poster(tmp_path):
    tool = '<!doctype html><style>body{background:#F5F4F0;font:16px system-ui}</style><h1 style="font-size:22px">Water</h1>' + "".join(f"<button>{n} glasses</button>" for n in range(6))
    assert look(tmp_path, tool) == ""


def test_a_printed_sheet_needs_a_loud_title_and_may_be_centred(tmp_path):
    sheet = lambda px: f'<body style="background:#F2C230;text-align:center;font:26px Futura"><h1 style="font-size:{px}px">Bikes sleep below</h1>' + "<p>The rack is one floor down, and it has room for yours.</p>" * 4
    assert "nothing leads" in look(tmp_path, sheet(44), True) and look(tmp_path, sheet(120), True) == ""


@pytest.mark.parametrize("ask,with_design", [
    ("Make a web page with a recipe for dal", True), ("Make a poster for the school fair", True), ("Make a one-page printable first-aid sheet for burns at home", True), ("Build a habit tracker web app", True),
    ("Make a deck on our hiring plan", False), ("Reply to this email", False)])
def test_things_people_look_at_come_with_the_design_guide(ask, with_design, tmp_path):
    skills.ensure_builtins(tmp_path)
    out, picked = crafts.preamble(ask, [], tmp_path)
    assert ("design" in picked) == with_design == ("Design with a point of view" in out)
    again, more = crafts.preamble("Make another web page, about tea", picked, tmp_path)
    assert "Design with a point of view" not in again or not with_design


def test_every_direction_is_complete_and_readable():
    rows = [r.split("|")[1:-1] for r in (skills.BUILTIN / "design" / "SKILL.md").read_text().splitlines() if re.match(r"\| [A-Z]", r) and "#" in r]
    light = lambda h: sum(k * ((v / 12.92) if v <= .04045 else ((v + .055) / 1.055) ** 2.4) for k, v in zip((.2126, .7152, .0722), (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))))
    assert len(rows) == 9
    for name, _, faces, colours, character in rows:
        ground, ink, strong, quiet = colours.split()
        a, b = sorted((light(ground), light(ink)))
        assert (b + .05) / (a + .05) >= 7 and faces.strip() and len(character.split()) >= 5, name
