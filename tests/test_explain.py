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
