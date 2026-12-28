"""The explainer kit: the page it builds, what its check says, and the guide's own example."""
import re
from pathlib import Path

import pytest

from lumacode import explain, preview, skills

GUIDE = skills.BUILTIN / "explainer" / "SKILL.md"


def example() -> str:
    return re.search(r"```js\n(.*?)```", GUIDE.read_text(), re.S).group(1)


def said(r) -> str:
    return "\n".join(r["problems"])


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    d = tmp_path_factory.mktemp("page")
    (d / "content.js").write_text(example())
    return d, explain.build("content.js", "ship.html", d)


def test_the_guides_example_has_nothing_wrong_but_its_length(built):
    d, r = built
    assert [p for p in r["problems"] if "only 3 chapters" not in p and "The quiz has 1 question" not in p] == []
    assert "3 chapters at both ends of their control, 1 quiz question" in r["checked"] and len(r["pictures"]) == 3
    page = (d / "ship.html").read_text()
    assert explain.is_one(d / "ship.html") and "<title>Why does a steel ship float?</title>" in page
    assert not re.search(r"""(?:src|href)=["']https?://(?!www\\.grc)""", page.split("END OF KIT ===== */\n</script>")[-1])


def test_every_name_in_the_guide_is_in_the_kit():
    text = GUIDE.read_text().split("## The scene")[1].split("## Before you say")[0]
    kit = "".join((explain.KIT / f).read_text() for f in ("stage.js", "props.js", "world.js", "space.js", "page.js"))
    names = {m for line in text.splitlines() if line.startswith("- **") and "Timing" not in line for m in re.findall(r"`(\w+)(?:\(|`)", line)} - {"glow", "metal", "s"}
    assert len(names) > 60
    assert [n for n in sorted(names) if not re.search(rf"^  {n}\(", kit, re.M)] == []
    for f in ("part", "wave", "loop", "mix"):
        assert re.search(rf"\b{f}\b", kit)


def test_what_goes_wrong_is_said_with_its_line(tmp_path):
    (tmp_path / "a.js").write_text('X.page({ title: "T", scene(s) { s.ball({}); } });\nX.chapter({ title: "Hi", text: "One.",\n  scene(s) { s.rockett({}); return () => {}; }, control: { slide: "x" } });\n')
    r = explain.build("a.js", "a.html", tmp_path)
    assert "s.rockett is not in the kit" in said(r) and "rocket" in said(r) and "line 3" in said(r) and "no quiz" in said(r)
    (tmp_path / "b.js").write_text("X.page({ title: 'T' )\n")
    r = explain.build("b.js", "b.html", tmp_path)
    assert "line 1" in said(r) and "SyntaxError" in said(r) and not (tmp_path / "b.html").exists()
    with pytest.raises(ValueError, match=".js file"):
        explain.build("none.js", "c.html", tmp_path)
    with pytest.raises(ValueError):
        explain.build("a.js", "../c.html", tmp_path)


def test_a_dull_chapter_and_a_bad_quiz_are_named(tmp_path):
    long = "The implementation of sophisticated gravitational machinery necessitates comprehensive understanding of fundamental characteristics. " * 8
    (tmp_path / "a.js").write_text('X.page({ title: "T", scene(s) { s.ball({ r: 1 }); return () => {}; } });\n'
        f'X.chapter({{ title: "Same", text: "{long}", scene(s) {{ s.box({{}}); return () => {{}}; }}, control: {{ slide: "Move" }} }});\n'
        'X.quiz([{ q: "What?", options: ["a", "b", "c"], answer: "d" }]);\n')
    t = said(explain.build("a.js", "a.html", tmp_path))
    for x in ("using the control changes almost nothing", "words. Say it in", "reads like school grade", "isn't one of the options", "no X.end"):
        assert x in t, x


def test_reading_level():
    assert explain.grade("The ball rolls down the hill. It goes faster and faster.")[0] < 3
    g, worst = explain.grade("Cats sleep. Gravitational acceleration is approximately proportional to planetary density considerations.")
    assert g > 9 and worst.startswith("Gravitational")


def test_the_page_check_knows_an_explainer(built, tmp_path):
    from lumacode import appcheck
    d, _ = built
    kind, pics, note = appcheck.look("ship.html", d)
    assert kind == "web" and len(pics) == 3 and "one part at a time" in note
    assert not explain.is_one(GUIDE) and not explain.is_one(tmp_path / "nothing.html")


def test_things_that_dont_join_up_are_named(tmp_path):
    """No script fails, yet the picture is wrong: a hand short of its rope, a loose end, two people in one spot, a crate in the ground."""
    (tmp_path / "a.js").write_text('X.page({ title: "T", scene(s) { const a = s.person({ at: [0, 0, 0] }); s.person({ at: [0.3, 0, 0] }); a.reach([0, 3.4, 0]);\n'
        's.crate({ label: "20 kg", at: [2, -0.6, 0] }); s.rope({ path: [[2, 0, 0], [2, 4, 0]] }); return ({ t }) => { a.lean(X.wave(t, 2) * 9); }; } });\n')
    t = said(explain.build("a.js", "a.html", tmp_path))
    assert re.search(r"the person at \[0, 0, 0\] reaches for \[0, 3\.4, 0\] and the hands stop 1\.\d short", t) and "hands get up to about 1.8 high" in t
    assert "the person and the person stand in the same place" in t and "a rope ends in mid-air at [2, 4, 0]" in t and "under the floor" in t
    (tmp_path / "b.js").write_text('X.page({ title: "T", scene(s) { const r = s.pulleys({ lines: 3, load: "30 kg" }); return ({ t }) => { r.lift(X.loop(t, 4)); }; } });\n')
    t = said(explain.build("b.js", "b.html", tmp_path))  # the ready-made rig joins up by itself, wherever its load is
    assert "The cover" not in t, t


def test_the_words_come_with_what_each_end_of_the_control_says(built):
    from lumacode import second
    d, r = built
    text = (d / ".luma/render/ship/words.txt").read_text()
    assert '[Chapter 1 "Water pushes back"]' in text and "at the start, the page says: The ball sits happily on top." in text
    assert "at the end, the page says: Now it pushes back hard!" in text and "choice 2, the page says: The same steel floats!" in text
    assert "before the press, the page says: Dry inside" in text and "Right: The bowl pushes more water aside" in text
    assert second.inside(str(d / "ship.html"), str(d)) == text and second.made({"explainer"}, [str(d / "ship.html")])


def test_scenes_for_slides():
    ok, dark, missing = explain.stills('X.scene("ball", { scene(s) { const b = s.ball({ r: 1, color: "red" }); s.label(b, "A ball"); } });\nX.scene("sky", { look: "space", scene(s) { s.planet({ cut: true }); } });\n',
        [{"name": "ball", "room": [0.45, 0.07, 0.5, 0.85], "tint": "ice", "dark": False}, {"name": "sky"}, {"name": "nope"}])
    assert not ok["errors"] and ok["jpg"][:2] == b"\xff\xd8" and not ok["dark"] and [x["text"] for x in ok["labels"]] == ["A ball"]
    x = ok["labels"][0]
    assert ok["subject"]["x0"] > 0.42 * 1920 and 0.42 < x["ax"] < 1 and x["x0"] < x["x1"] and ok["colors"]["--ink"].startswith("#")
    assert dark["dark"] and dark["stars"] and 'no X.scene("nope"' in missing["errors"][0]


def test_fresh_eyes_hold_each_picture_against_its_words(built, monkeypatch):
    import asyncio
    from lumacode import vision
    d, _ = built
    asked = {}
    async def ask(text, images, model=None, max_tokens=0, timeout=0):
        asked.update(text=text, n=len(images), first=images[0][:30])
        return '{"problems": [{"part": "Water pushes back", "seen": "one ball", "problem": "the arrow points down", "fix": "turn it"}, {"part": "x", "problem": ""}]}'
    monkeypatch.setattr(vision, "ask", ask)
    assert asyncio.run(explain.first_look(d / "ship.html", d)) == ["Water pushes back: the arrow points down Perhaps: turn it"]
    assert asked["n"] == 5 and asked["first"].startswith("data:image/jpeg") and "Hide" not in asked["text"][:900] and "Now it pushes back hard!" in asked["text"]
    async def down(*a, **k): raise ValueError("busy")
    monkeypatch.setattr(vision, "ask", down)
    assert asyncio.run(explain.first_look(d / "ship.html", d)) == [] == asyncio.run(explain.first_look(d / "other.html", d))


def test_changing_chapters_never_flashes_dark(built):
    import io
    from PIL import Image
    from playwright.sync_api import sync_playwright
    d, _ = built
    light = lambda png: Image.open(io.BytesIO(png)).convert("L").resize((1, 1), Image.BOX).getpixel((0, 0))  # noqa: E731
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--use-angle=metal", "--enable-gpu"])
        page = b.new_page(viewport={"width": 960, "height": 600})
        page.goto((d / "ship.html").as_uri())
        page.wait_for_timeout(900)
        seen = [light(page.screenshot())]
        page.evaluate("() => { document.documentElement.style.scrollBehavior = 'auto'; scrollTo(0, innerHeight) }")
        for _ in range(5):
            page.wait_for_timeout(60)
            seen.append(light(page.screenshot()))
        page.wait_for_timeout(700)
        end = light(page.screenshot())
        b.close()
    assert min(seen) > 0.85 * min(seen[0], end), (seen, end)


def test_writing_in_a_scene_can_be_read():
    """Letters too small to read are reported, and a label's pin sits at the edge of a sign, never on its words."""
    src = """X.scene("tiny", { scene(s) { s.sign("a sentence nobody can read", { size: 0.2 }); s.house({ at: [3, 0, 0], size: 2 }); } });
    X.scene("fine", { scene(s) { const g = s.sign("mat", { size: 2 }); s.label(g, "One word"); } });"""
    tiny, fine = explain.stills(src, [{"name": "tiny"}, {"name": "fine"}])
    assert any("too small to read" in x and "nobody can read" in x for x in tiny["odd"]) and not fine["odd"]
    pin, sign = fine["labels"][0], fine["subject"]   # places on a 1920 by 1080 picture
    x, y = pin["ax"] * 1920, pin["ay"] * 1080
    side = min(x - sign["x0"], sign["x1"] - x) / (sign["x1"] - sign["x0"])
    edge = min(y - sign["y0"], sign["y1"] - y) / (sign["y1"] - sign["y0"])
    assert min(side, edge) < 0.15


def test_words_hidden_in_a_scene_are_reported():
    src = """X.scene("in", { scene(s) { s.cell({ size: 1.2 }); s.bubble({ text: "Too weak to hurt", at: [1.2, 0.6, 0] }); } });
    X.scene("out", { scene(s) { s.cell({ size: 1.2 }); s.bubble({ text: "Too weak to hurt", at: [2.4, 2.2, 1] }); } });
    X.scene("load", { scene(s) { s.pulleys({ lines: 2, load: "20 kg" }).lift(0.4); } });"""
    hidden, plain, load = explain.stills(src, [{"name": n} for n in ("in", "out", "load")])
    assert any('"Too weak to hurt" is partly behind the cell' in x for x in hidden["odd"])
    assert plain["odd"] == [] == load["odd"]   # a machine's own ropes and label are its own business


def test_the_sky_changes_when_the_words_say_so(tmp_path):
    import io
    from PIL import Image, ImageStat
    from lumacode import appcheck
    (tmp_path / "a.js").write_text('X.page({ title: "T", look: "sky", scene(s) { s.ball({ r: 0.5 }); } });\nX.chapter({ title: "Evening", look: "sky", text: "The sky turns orange.", scene(s) { s.ball({ r: 0.5 });'
        ' return ({ v }) => { s.sky("sunset", Math.min(1, v * 2)); s.sky("night", v * 2 - 1); }; }, control: { slide: "Hour", from: "noon", to: "midnight" } });\n')
    explain.build("a.js", "a.html", tmp_path)
    with appcheck._open(tmp_path / "a.html", tmp_path, (1000, 640)) as (page, seen):
        def top(u):
            r = page.evaluate("u => X.test.see(1, { u })", u); page.wait_for_timeout(150)
            assert not r["errors"], r["errors"]
            return ImageStat.Stat(Image.open(io.BytesIO(page.screenshot())).convert("RGB").crop((20, 5, 300, 90))).mean
        noon, evening, midnight = top(0), top(.5), top(1)
    assert noon[2] > noon[0] + 40 and evening[0] > noon[0] and evening[2] < noon[2] - 30 and sum(midnight) < sum(noon) * .4, (noon, evening, midnight)


def test_a_place_can_be_a_list_and_a_thing_that_is_nowhere_is_named(tmp_path):
    ok, lost = explain.stills('X.scene("ok", { scene(s) { const b = s.ball({ r: 0.3 }), c = s.ball({ r: 0.3 }); b.position.set([1, 0.5, 0]); b.scale.set(1.5); s.label(b, "The Sun"); } });\n'
        'X.scene("lost", { scene(s) { s.ball({ r: 0.3 }); const b = s.ball({ r: 0.3 }); b.position.set(NaN, 1, 0); s.label(b, "The Sun"); } });\n', [{"name": "ok"}, {"name": "lost"}])
    assert not ok["errors"] and not ok["odd"] and [x["text"] for x in ok["labels"]] == ["The Sun"]
    assert any('"The Sun" is nowhere to be seen' in x for x in lost["odd"]) and lost["labels"] == []


def test_a_label_nobody_ever_sees_is_reported(tmp_path):
    (tmp_path / "a.js").write_text('X.page({ title: "T", scene(s) { s.ball({ r: 0.5 }); } });\nX.chapter({ title: "Where the light comes from", text: "The Sun lights the ball.", view: { size: 2 }, scene(s) { s.ball({ r: 0.5 });'
        ' const b = s.ball({ r: 0.2 }); b.userData.air = true; b.position.set([40, 0, 0]); s.label(b, "The Sun"); return () => {}; }, control: { slide: "Turn", from: "a", to: "b" } });\n')
    r = explain.build("a.js", "a.html", tmp_path)
    assert re.search(r"nobody ever sees .*The Sun", said(r)), said(r)
