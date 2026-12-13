"""Figures: every kind, on both canvases, in both main themes, at slide and Word size."""
import copy

import pytest
from pptx import Presentation
from pptx.util import Inches

from lumacode.office import canvas, figures, theme

SIZES = [(12.1, 4.9), (6.3, 2.6)]
SPECS = {
    "flow": {"kind": "flow", "steps": [
        {"label": "Capture", "text": "Invoices arrive by email and portal", "icon": "invoice", "state": "done"},
        {"label": "Match", "text": "Lines are paired with orders", "icon": "link", "state": "done"},
        {"label": "Review", "text": "People check the exceptions", "icon": "approve", "state": "active"},
        {"label": "Pay", "text": "Approved bills go out daily", "icon": "money", "state": "todo"}]},
    "hero": {"kind": "hero", "value": "3.4x", "label": "Faster month-end close",
             "text": "Books now close in two days, down from almost seven a year ago.",
             "stats": [{"value": "92%", "label": "Touchless invoices", "icon": "zap", "delta": "+18 pts", "good": True},
                       {"value": "$4.2M", "label": "Cash released", "icon": "money", "delta": "+$1.1M", "good": True},
                       {"value": "1.8%", "label": "Error rate", "icon": "warning", "delta": "+0.3 pts", "good": False},
                       {"value": "26", "label": "Teams on board", "icon": "team"}]},
    "before_after": {"kind": "before_after", "change": "71% faster",
                     "before": {"value": "6.8 days", "label": "Before", "text": "Manual checks on every line"},
                     "after": {"value": "2 days", "label": "After", "text": "People see only the exceptions"}},
    "bars": {"kind": "bars", "unit": "%", "items": [
        {"label": "Europe", "value": 91, "text": "Live since March", "target": 85},
        {"label": "Asia Pacific", "value": 74, "text": "Two sites left", "target": 80},
        {"label": "Americas", "value": 58, "text": "Pilot in progress", "target": 70},
        {"label": "Africa", "value": 32, "text": "Starts next quarter", "target": 40}]},
}
BARE = {  # other shapes the same kinds must take
    "flow": {"kind": "flow", "steps": [{"label": x} for x in ("Plan", "Build", "Test", "Ship", "Learn", "Repeat")]},
    "flow_words": {"kind": "flow", "steps": [{"label": x, "text": "A short note"} for x in (
        "Requirements", "Architecture", "Development", "Verification", "Deployment")]},
    "hero": {"kind": "hero", "value": "18,400", "label": "Invoices a day"},
    "before_after": {"kind": "before_after", "before": {"value": 40, "label": "2024"},
                     "after": {"value": 12, "label": "2025"}},
    "bars": {"kind": "bars", "items": [{"label": f"Region {i}", "value": 1200 * i} for i in range(8)]},
}
ALL = list(SPECS.values()) + list(BARE.values())
LONG = "a sentence that keeps going well past the point where anyone would still be reading it " * 14


def slide_canvas(name="blue"):
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    return prs, canvas.PptxCanvas(prs.slides.add_slide(prs.slide_layouts[6]), theme.get(name), [], "slide 1")


@pytest.mark.parametrize("size", SIZES, ids=["slide", "word"])
@pytest.mark.parametrize("name", theme.PRIMARY)
def test_stays_in_its_box(name, size, tmp_path):
    (w, h), e = size, 0.011
    for spec in ALL:
        prs, cv = slide_canvas(name)
        figures.draw(cv, spec, 0.6, 1.6, w, h)
        page = canvas.HtmlCanvas(theme.get(name), w, h)
        figures.draw(page, spec, 0, 0, w, h)
        assert cv.warnings == page.warnings == [], spec
        prs.save(tmp_path / "f.pptx")
        shapes = list(Presentation(tmp_path / "f.pptx").slides[0].shapes)
        assert len(shapes) == len(page.marks) > 3
        boxes = [[v / 914400 for v in (s.left, s.top, s.width, s.height)] for s in shapes]
        for (x, y, bw, bh), (dx, dy) in [(b, (0.6, 1.6)) for b in boxes] + [(m, (0, 0)) for m in page.marks]:
            assert bw >= 0 and bh >= 0 and x >= dx - e and y >= dy - e, spec["kind"]
            assert x + bw <= dx + w + e and y + bh <= dy + h + e, spec["kind"]
        for s in shapes:
            for p in (s.text_frame.paragraphs if s.has_text_frame else []):
                assert all(r.font.size.pt >= 12 for r in p.runs)


def test_chrome_text_stays_in_its_box():
    """The size estimate against real font metrics."""
    from playwright.sync_api import sync_playwright
    js = """() => [...document.querySelectorAll('.t')].filter(e => e.scrollHeight > e.clientHeight + 3
            || e.scrollWidth > e.clientWidth + 2).map(e => e.innerText)"""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        for name in theme.PRIMARY:
            for w, h in SIZES:
                for spec in ALL:
                    cv = canvas.HtmlCanvas(theme.get(name), w, h)
                    figures.draw(cv, spec, 0, 0, w, h)
                    page.set_content(cv.html())
                    assert page.evaluate(js) == [], (name, w, spec["kind"])
        browser.close()


@pytest.mark.parametrize("kind,path", [
    ("flow", ("steps", 1, "text")), ("flow", ("steps", 0, "label")), ("hero", ("text",)), ("hero", ("value",)),
    ("hero", ("stats", 0, "label")), ("before_after", ("after", "text")), ("before_after", ("change",)),
    ("bars", ("items", 0, "label")), ("bars", ("items", 2, "text"))])
def test_long_text_warns_and_stays_inside(kind, path):
    spec = at = copy.deepcopy(SPECS[kind])
    for k in path[:-1]:
        at = at[k]
    at[path[-1]] = LONG
    for w, h in SIZES:
        cv = canvas.HtmlCanvas(theme.get("blue"), w, h, where="slide 3")
        figures.draw(cv, spec, 0, 0, w, h)
        assert cv.warnings and cv.warnings[0].startswith("slide 3: text does not fit")
        assert all(x >= -0.01 and y >= -0.01 and x + a <= w + 0.01 and y + b <= h + 0.01 for x, y, a, b in cv.marks)


@pytest.mark.parametrize("spec,field", [
    ("flow", "object"), ({"kind": "pie"}, "kind"), ({"kind": ["flow"]}, "kind"), ({"kind": "flow"}, "steps"),
    ({"kind": "flow", "steps": [{"label": "a"}, {"label": "b"}, {}]}, r"steps\[2\].*label"),
    ({"kind": "flow", "steps": [{"label": "a", "state": "late"}] * 3}, "state"),
    ({"kind": "hero", "label": "x"}, "value"), ({"kind": "hero", "value": "1"}, "label"),
    ({"kind": "hero", "value": "1", "label": "x", "stats": [{"value": "1"}]}, r"stats\[0\].*label"),
    ({"kind": "before_after", "before": {"value": "1", "label": "x"}}, "after"),
    ({"kind": "bars", "items": [{"label": "a", "value": 1}]}, "items"),
    ({"kind": "bars", "items": [{"label": "a", "value": 1}, {"label": "b", "value": "2"}]}, r"items\[1\].*value"),
    ({"kind": "bars", "max": 0, "items": [{"label": "a", "value": 1}] * 2}, "max")])
def test_bad_spec_names_the_field(spec, field):
    with pytest.raises(ValueError, match=f"slide 2.*{field}"):
        figures.validate(spec, "slide 2")


def test_png(tmp_path):
    from PIL import Image
    assert figures.png(SPECS["bars"], "blue", tmp_path / "a.png", 6.3) == []
    im = Image.open(tmp_path / "a.png")
    assert im.width == 2 * 605 and im.mode == "RGB" and im.getpixel((im.width - 1, im.height - 1)) == (255, 255, 255)


def test_ring_line_and_icons(tmp_path):
    prs, cv = slide_canvas()
    page = canvas.HtmlCanvas(theme.get("blue"), 8, 4, bg=True)
    for c in (cv, page):
        c.ring(1, 1, 2, [(3, "cat:0"), (1, "cat_tint:1")], hole=0.7)
        c.line(5, 3, 4, 2, "accent", 2, dash=True, arrow=True)
        for name in ("team", "database", "github", "aws"):
            c.icon(name, 4, 1, 0.5)
        assert c.warnings == []
        c.icon("no such thing", 4, 1, 0.5)
        assert len(c.warnings) == 1 and "no such thing" in c.warnings[0]
    prs.save(tmp_path / "r.pptx")
    shapes = list(Presentation(tmp_path / "r.pptx").slides[0].shapes)
    xml = shapes[0].chart._chartSpace.xml
    assert 'holeSize val="70"' in xml and "c:legend>" not in xml and 'autoTitleDeleted val="1"' in xml
    ln = shapes[1]._element.spPr.find("{*}ln")
    assert [e.tag.split("}")[1] for e in ln] == ["solidFill", "prstDash", "tailEnd"]
    assert page.html().count('pathLength="100"') == 2 and len(shapes) == 6


def test_aliases_resolve():
    assert all((canvas.ICONS / f"{v}.svg").is_file() for v in canvas.ALIASES.values())
    with pytest.raises(ValueError):
        canvas.colour(theme.get(), "fonts")
