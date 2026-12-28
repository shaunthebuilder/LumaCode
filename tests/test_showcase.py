"""Picture-led decks: finding pictures, choosing one, and slides built round it. No network: Commons is played here."""
import asyncio
import io
import json
import re
import urllib.error
import urllib.parse

import pytest
from PIL import Image, ImageDraw

from lumacode import crafts, pictures, skills
from lumacode.office import deck, scene


def jpeg(kind="planet", size=(1200, 1200)):
    im = Image.new("RGB", size, "black" if kind == "planet" else "#88AACC")
    if kind == "planet":
        ImageDraw.Draw(im).ellipse((150, 150, size[0] - 150, size[1] - 150), fill="#D08040")
    b = io.BytesIO(); im.save(b, "JPEG"); return b.getvalue()


def commons(url, busy=()):
    """en.wikipedia (lead pictures), Commons (search, details) and the pictures themselves."""
    u = urllib.parse.urlparse(url); q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
    info = lambda t, w=3000, h=3000, mime="image/jpeg": {"title": f"File:{t}.jpg", "imageinfo": [{"width": w, "height": h, "mime": mime, "url": f"https://upload.wikimedia.org/wikipedia/commons/a/a1/{t}.jpg",
        "descriptionurl": f"https://commons.wikimedia.org/{t}",
        "extmetadata": {"Artist": {"value": "<a href='x'>Ada &amp; Co</a>"}, "LicenseShortName": {"value": "CC0"}, "ImageDescription": {"value": "<b>About</b> it"}}}]}
    if u.hostname == "en.wikipedia.org":
        if "Nowhere" in u.path: raise ValueError("HTTP 404")
        img = lambda n, w=3000, where="commons", cap="": (f'<figure><img src="//thumb.wikimedia.org/wikipedia/{where}/thumb/a/a1/{n}/250px-{n}?utm=1" data-file-width="{w}" data-file-height="{w}" '
                                                          f'class="x"/><figcaption id="1">{cap}</figcaption></figure>')
        return (img("Lead.jpg") + img("Aaa.jpg") + img("Icon.svg") + img("Tiny.jpg", 200) + img("Poster.jpg", where="en") + img("Zzz.png", 1000, cap="A <b>flare</b> on it")).encode()
    if u.path.startswith("/wiki/File:"):
        return ('<td id="fileinfotpl&#95;aut" class="p">Author</td>\n<td>\n<a href="x">Ada &amp; Co</a></td><span class="licensetpl&#95;short" style="x">CC0 </span>').encode()
    if q.get("generator") == "search":
        if "nothing" in q["gsrsearch"] or q["gsrsearch"].startswith("busy"):
            return b'{"error":{"code":"busy"}}' if "busy" in q["gsrsearch"] else b'{"batchcomplete":""}'
        return json.dumps({"query": {"pages": {"1": {**info("small", 200, 200), "index": 1}, "2": {**info("strip", 9000, 900), "index": 2}, "3": {**info("clip", mime="image/gif"), "index": 3},
                                               "4": {**info("good"), "index": 4}, "5": {**info("better"), "index": 5}}}}).encode()
    return jpeg()


def find(wanted, root, monkeypatch, order=None):
    async def choose(what, use, picture, n, model, titles): return order if order is not None else list(range(1, n + 1))
    monkeypatch.setattr(pictures, "choose", choose)
    return asyncio.run(pictures.find(wanted, root, get=commons))


def test_the_articles_picture_comes_first_and_the_credit_is_kept(tmp_path, monkeypatch):
    r = find([{"name": "The Sun!", "query": "sun flare", "article": "The Sun"}], tmp_path, monkeypatch)
    p = r["pictures"][0]
    assert p["path"] == "images/the-sun.jpg" and p["around"] == "black" and (tmp_path / p["path"]).is_file()
    assert p["credit"] == "Ada & Co, CC0, Wikimedia Commons" and p["others"] == ["2. Zzz", "3. Aaa"]
    assert json.loads((tmp_path / "images/credits.json").read_text())["the-sun.jpg"]["title"] == "Lead"


def test_no_such_article_falls_back_to_a_search(tmp_path, monkeypatch):
    assert find([{"name": "a", "query": "sun", "article": "Nowhere"}], tmp_path, monkeypatch)["pictures"][0]["others"] == ["2. better"]


def test_a_missing_article_and_a_busy_search_say_what_to_do(tmp_path, monkeypatch):
    monkeypatch.setattr(pictures.time, "sleep", lambda s: None)
    assert "broader" in find([{"name": "a", "query": "busy", "article": "Nowhere"}], tmp_path, monkeypatch)["pictures"][0]["problem"]


def test_too_small_too_wide_and_moving_pictures_are_left_out():
    assert [c["title"] for c in pictures.candidates("sun", get=commons)] == ["good", "better"]


def test_only_ready_made_sizes_are_fetched_never_the_original():
    big = [c["url"].rsplit("/", 1)[1] for c in pictures.from_article("The Sun", "flare", get=commons) + pictures.candidates("sun", get=commons)]
    assert big == ["1920px-Lead.jpg", "960px-Zzz.png", "1920px-Aaa.jpg", "1920px-good.jpg", "1920px-better.jpg"]


def test_a_long_pause_isnt_waited_out(monkeypatch):
    def opened(*a, **k): raise urllib.error.HTTPError("u", 429, "slow down", {"Retry-After": "600"}, None)
    monkeypatch.setattr(pictures.urllib.request, "urlopen", opened)
    monkeypatch.setattr(pictures.time, "sleep", lambda s: pytest.fail(f"slept {s}"))
    with pytest.raises(ValueError, match="429"): pictures._get("https://upload.wikimedia.org/x.jpg")


def test_the_models_order_and_the_users_pick_are_followed(tmp_path, monkeypatch):
    assert "1. good" in find([{"name": "a", "query": "sun"}], tmp_path, monkeypatch, [2])["pictures"][0]["others"]
    assert find([{"name": "a", "query": "sun", "pick": 1}], tmp_path, monkeypatch, [2])["pictures"][0]["others"] == ["2. better"]


def test_one_picture_isnt_used_for_two_subjects(tmp_path, monkeypatch):
    find([{"name": "a", "query": "sun"}, {"name": "b", "query": "sun"}], tmp_path, monkeypatch)
    book = json.loads((tmp_path / "images/credits.json").read_text())
    assert book["a.jpg"]["page"] != book["b.jpg"]["page"]


def test_what_isnt_found_is_said_and_the_rest_still_arrives(tmp_path, monkeypatch):
    r = find([{"name": "x", "query": "nothing"}, {"name": "y", "query": "sun"}, {"name": "z", "query": "sun", "pick": None}], tmp_path, monkeypatch, None)["pictures"]
    assert "problem" in r[0] and "path" not in r[0] and r[1]["path"]
    assert "problem" in find([{"name": "x", "query": "sun"}], tmp_path, monkeypatch, [])["pictures"][0]   # the model says none fits


@pytest.mark.parametrize("bad", [None, [], [{}], [{"name": "a"}], [{"name": "a", "query": "b"}] * 17])
def test_a_bad_request_is_refused(tmp_path, bad):
    with pytest.raises(ValueError):
        asyncio.run(pictures.find(bad, tmp_path, get=commons))


def test_the_folder_stays_in_the_project_and_only_wikimedia_is_called(tmp_path):
    with pytest.raises(ValueError):
        asyncio.run(pictures.find([{"name": "a", "query": "b"}], tmp_path, folder="../out", get=commons))
    with pytest.raises(ValueError):
        pictures._get("https://example.com/x.jpg")


def test_the_models_answer_is_read_and_a_model_that_cant_look_changes_nothing(monkeypatch):
    from lumacode import vision
    for said, want in (("3, 1", [3, 1]), ("I like these\n2", [2]), ("0", []), ("9", [1, 2, 3])):
        async def ask(*a, said=said, **k): return said
        monkeypatch.setattr(vision, "ask", ask)
        assert asyncio.run(pictures.choose("a", "b", b"", 3, None, ["x"] * 3)) == want
    async def broken(*a, **k): raise ValueError("down")
    monkeypatch.setattr(vision, "ask", broken)
    assert asyncio.run(pictures.choose("a", "b", b"", 3, None, ["x"] * 3)) == [1, 2, 3]


@pytest.mark.parametrize("words", ["left", "right"])
@pytest.mark.parametrize("frame", ["whole", "close", "horizon"])
def test_a_cut_out_subject_never_sits_under_the_words(tmp_path, words, frame):
    (tmp_path / "p.jpg").write_bytes(jpeg())
    data, col, how = scene.bake(tmp_path / "p.jpg", words, frame)
    im = Image.open(io.BytesIO(data)).convert("L")
    assert im.size == scene.SIZE and how == frame
    xs = range(140, 800, 60) if words == "left" else range(1130, 1780, 60)
    assert max(im.getpixel((x, y)) for x in xs for y in range(100, 500, 40)) < 110


def test_an_ordinary_photo_fills_the_slide_and_darkens_under_the_words(tmp_path):
    (tmp_path / "p.jpg").write_bytes(jpeg("scene", (1600, 1000)))
    data, _, how = scene.bake(tmp_path / "p.jpg", "left")
    im = Image.open(io.BytesIO(data)).convert("L")
    assert how == "full" and im.getpixel((200, 500)) < 40 < 120 < im.getpixel((1800, 500))


def test_the_guides_example_builds_clean(tmp_path):
    guide = (skills.BUILTIN / "showcase" / "SKILL.md").read_text()
    (spec,) = [json.loads(m) for m in re.findall(r"```json\n(.*?)```", guide, re.S)]
    (tmp_path / "scenes.js").write_text(re.search(r"```js\n(.*?)```", guide, re.S)[1])
    (tmp_path / "images").mkdir()
    for s in spec["slides"]:
        for p in [s.get("path"), *(i["path"] for i in s.get("insets") or [])]:
            p and (tmp_path / p).write_bytes(jpeg("scene"))
    (tmp_path / "d.json").write_text(json.dumps({**spec, "backdrop": "stars"}))
    r = deck.build("d.json", "d.pptx", tmp_path)
    assert r["warnings"] == [] and deck.check("d.pptx", tmp_path)["issues"] == []


def test_both_guides_describe_the_same_kit():
    part = lambda name: (skills.BUILTIN / name / "SKILL.md").read_text().split("**Take a ready-made thing")[1].split("## Before you say")[0].strip()
    assert part("explainer") == part("showcase")


SCENES = """X.scene("ball", { scene(s) { const b = s.ball({ r: 1, color: "red" }), c = s.crate({ at: [2.4, 0.5, 0] }); s.label(b, "A ball"); s.label(c, "A crate"); } });
X.scene("stars", { look: "space", scene(s) { s.planet({ r: 1 }); } });"""


def drawn_deck(tmp_path, *slides, theme="day", **more):
    (tmp_path / "scenes.js").write_text(SCENES)
    (tmp_path / "d.json").write_text(json.dumps({"title": "T", "theme": theme, "scenes": "scenes.js", "slides": [
        {"layout": "cover", "draw": "ball", "title": "Why does a ball roll?", "notes": "n"}, *slides], **more}))
    return deck.build("d.json", "d.pptx", tmp_path)


def test_a_drawn_scene_sits_beside_the_words_with_labels_you_can_edit(tmp_path):
    from pptx import Presentation
    one = {"layout": "scene", "draw": "ball", "title": "Round things roll", "text": "A flat side stops a crate.", "facts": [{"value": "480 km/h", "label": "a fast ball"}, {"value": "24 km", "label": "far"}], "wonder": "And an egg?", "notes": "n"}
    r = drawn_deck(tmp_path, one, {**one, "title": "Flat things stay"}, ground="mint")
    assert r["warnings"] == [] and deck.check("d.pptx", tmp_path)["issues"] == []
    pages = list(Presentation(str(tmp_path / "d.pptx")).slides)
    mid = Presentation(str(tmp_path / "d.pptx")).slide_width / 2
    for sl, words_left in zip(pages[1:], (True, False)):   # the sides take turns
        assert (sl.shapes.title.left < mid) == words_left
        labels = [x for x in sl.shapes if x.name == "figure label text"]
        assert {x.text_frame.text for x in labels} == {"A ball", "A crate"}
        words = [x for x in sl.shapes if x.name in ("body", "number", "unit")] + [sl.shapes.title]
        assert all(x.left > w.left + w.width or x.left + x.width < w.left for x in labels for w in words)
        back = next(x for x in sl.shapes if x.name == "figure backdrop")
        assert "A ball" in back._element.nvPicPr.cNvPr.get("descr") and back.width == mid * 2


def test_what_is_wrong_with_a_scene_is_said(tmp_path):
    page = {"layout": "scene", "title": "T", "text": "x", "notes": "n"}
    with pytest.raises(ValueError, match=r'no X.scene\("bal"'):
        drawn_deck(tmp_path, {**page, "draw": "bal"})
    assert any("look is dark and the deck is light" in w for w in drawn_deck(tmp_path, {**page, "draw": "stars"})["warnings"])
    with pytest.raises(ValueError, match="'scenes' must name"):
        drawn_deck(tmp_path, {**page, "draw": "ball"}, scenes=None)
    with pytest.raises(ValueError, match="ground is one of sand"):
        drawn_deck(tmp_path, {**page, "draw": "ball"}, ground="puce")


def test_a_failed_export_never_shows_the_last_version(tmp_path, monkeypatch):
    drawn_deck(tmp_path)
    old = deck.render_dir(tmp_path / "d.pptx", tmp_path) / "d.pdf"
    old.parent.mkdir(parents=True); old.write_bytes(b"old")
    monkeypatch.setattr(deck.subprocess, "run", lambda *a, **k: None)
    with pytest.raises(ValueError, match="no PDF"):
        deck.render("d.pptx", tmp_path)


def test_a_missing_picture_is_named(tmp_path):
    (tmp_path / "d.json").write_text(json.dumps({"title": "x", "theme": "night", "slides": [{"layout": "photo", "path": "images/no.jpg", "title": "A", "hook": "b"}]}))
    with pytest.raises(ValueError, match="find_pictures"):
        deck.build("d.json", "d.pptx", tmp_path)


@pytest.mark.parametrize("ask,want", [
    ("Make a beautiful presentation on volcanoes with photos", "showcase"),
    ("Slides about jazz for my niece", "showcase"),
    ("Make a 10 slide deck for the leadership team that recommends X, with images", "deck"),
    ("Turn notes.md into a stunning deck", "deck"),
    ("A deck on Q3 revenue with pictures", "deck"),
    ("Make a deck on our hiring plan", "deck")])
def test_which_guide_a_deck_gets(ask, want):
    assert [c for c in crafts.detect(ask) if c in ("deck", "showcase")] == [want]


@pytest.mark.parametrize("ask,want", [
    ("Plan a weekend in Goa and make it a beautiful page for my phone", ["page"]),
    ("Make something interactive that shows how a lock works", ["explorable"]),
    ("Build a page where I can play with a guitar string", ["explorable"]),
    ("Make an explainer web page on tides with 3D animations and a quiz", ["explainer"]),
    ("Explain how vaccines work as an interactive web page", ["explainer"]),
    ("a website that explains photosynthesis to children", ["explainer"]),
    ("Create a 3D explainer on how jet engines work with a quiz for grade 6", ["explainer"]),
    ("Fix the bug in the 3D animation code", []), ("Explain how a web page loads", ["page"]),
    ("Build a landing page that explains our product", ["page"]),
    ("Make a study page with a quiz on fractions for grade 6", ["study"]),
    ("Make an interactive simulation of a pendulum", ["explorable"]),
    ("Make a deck that explains black holes with 3D animations", ["deck"]),
    ("Build a small app that helps me plan dinners", ["webapp"]),
    ("Make a SwiftUI menu bar app", ["macapp"]),
    ("A game with levels in a web page", ["game"]),
    ("Make a two-page Word document on tea", ["doc"]),
    ("Which app is best for notes?", []), ("What does page 4 say?", []), ("Make a one page summary of this", [])])
def test_which_guide_a_page_gets(ask, want):
    assert crafts.detect(ask) == want


def test_a_page_gets_a_copy_with_its_pictures_inside(tmp_path):
    (tmp_path / "images").mkdir(); (tmp_path / "images/a.jpg").write_bytes(jpeg())
    page = tmp_path / "trip.html"
    page.write_text('<img src="images/a.jpg"><div style="background:url(images/a.jpg)"></div><img src="https://x.y/b.jpg"><img src="../../etc/c.png">')
    out = pictures.one_file(page, tmp_path)
    t = out.read_text()
    assert out.name == "trip-one-file.html" and t.count("data:image/webp;base64,") == 2 and "https://x.y/b.jpg" in t and "../../etc/c.png" in t
    assert "images/a.jpg" in page.read_text() and pictures.one_file(out, tmp_path) is None
    page.write_text("<p>no pictures</p>")
    assert pictures.one_file(page, tmp_path) is None


def test_a_stuck_picture_does_not_cost_the_others(tmp_path, monkeypatch):
    import time
    monkeypatch.setattr(pictures, "WHOLE", 1.5)
    async def pick(*a): return [1]
    monkeypatch.setattr(pictures, "choose", pick)
    def get(u, **k):
        if "stuck" in u: time.sleep(4)
        return commons(u)
    t0 = time.monotonic()
    async def go(): return await pictures.find([{"name": "a", "query": "sun"}, {"name": "b", "query": "stuck"}], tmp_path, get=get), time.monotonic() - t0
    r, took = asyncio.run(go())
    assert r["pictures"][0]["path"] and "too slow" in r["pictures"][1]["problem"] and took < 3.5


def test_a_small_slip_of_the_pen_is_mended():
    from lumacode.office import deck
    spec = {"slides": [{"title": "x", "text": " statisticians price a basket.", "hook": "iPhone sales rose.", "notes": "mRNA is a note. "}]}
    deck.tidy(spec)
    assert spec["slides"][0] == {"title": "x", "text": "Statisticians price a basket.", "hook": "iPhone sales rose.", "notes": "mRNA is a note."}


@pytest.mark.parametrize("raw, name", [("Unknown author Unknown author", "Unknown"), ("Unknown", "Unknown"), ("Jane Doe", "Jane Doe"), ("", "Unknown")])
def test_nobody_is_named_when_nobody_is_known(raw, name):
    from lumacode import pictures
    assert pictures._maker(raw) == name


def test_a_person_never_stands_inside_a_thing():
    from lumacode import explain
    src = """X.scene("in", { look: "studio", scene(s) { const b = s.bowl({ r: 1.0, h: 0.55 }); b.position.set(0, 0.85, 0); s.person({}); } });
X.scene("beside", { look: "studio", scene(s) { const b = s.bowl({ r: 0.5, h: 0.3 }); b.position.set(1.4, 0.4, 0); s.person({}); } });"""
    a, b = explain.stills(src, [{"name": "in"}, {"name": "beside"}])
    assert any("right inside" in x for x in a["odd"]) and not b["odd"], (a, b)


def test_a_stranger_looks_at_every_slide_of_a_picture_deck(tmp_path, monkeypatch):
    import asyncio
    from lumacode import explain, vision
    from lumacode.office import deck
    seen = {}
    async def ask(text, images, *a, **k):
        seen.update(text=text, n=len(images))
        return '{"problems": [{"part": "slide 1", "seen": "a hill", "problem": "The hill stands above the water.", "fix": "Lower it."}]}'
    monkeypatch.setattr(vision, "ask", ask)
    guide = (skills.BUILTIN / "showcase" / "SKILL.md").read_text()
    (tmp_path / "scenes.js").write_text(re.search(r"```js\n(.*?)```", guide, re.S)[1])
    spec = {"title": "V", "theme": "night", "scenes": "scenes.js", "slides": [{"layout": "scene", "draw": "inside", "title": "A chimney for melted rock", "text": "Magma creeps up."}]}
    (tmp_path / "deck.json").write_text(json.dumps(spec)); out = deck.build("deck.json", "v.pptx", tmp_path); r = deck.render("v.pptx", tmp_path)
    said = asyncio.run(explain.look_at_slides(out["path"], r["pngs"]))
    assert said == ["slide 1: The hill stands above the water. Perhaps: Lower it."] and seen["n"] == 1 and "A chimney for melted rock" in seen["text"]
    (tmp_path / "plain.json").write_text(json.dumps({"title": "W", "slides": [{"layout": "bullets", "title": "Work", "items": ["One", "Two"]}]}))
    out = deck.build("plain.json", "w.pptx", tmp_path)
    assert asyncio.run(explain.look_at_slides(out["path"], r["pngs"])) == []   # a deck of words isn't judged as pictures


def test_each_request_gets_two_looks_at_most(tmp_path, monkeypatch):
    import asyncio
    from lumacode import explain, mcp_http
    from lumacode.office import deck
    calls = []
    async def look(path, pngs, model=None): calls.append(path); return ["slide 1: the hill is upside down"] if len(calls) == 1 else []
    monkeypatch.setattr(explain, "look_at_slides", look)
    class Chat:
        meta = {"dir": str(tmp_path)}
        async def emit(self, *a): pass
    (tmp_path / "d.json").write_text(json.dumps({"title": "W", "slides": [{"layout": "bullets", "title": "Work", "items": ["One", "Two"]}]}))
    deck.build("d.json", "w.pptx", tmp_path); chat = Chat()
    said = [json.dumps(asyncio.run(mcp_http._deck(chat, "deck_render", {"path": "w.pptx"}))) for _ in range(3)]
    assert len(calls) == 2 and "the hill is upside down" in said[0] and "first_look" not in said[1] + said[2]
