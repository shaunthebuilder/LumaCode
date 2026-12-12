"""Structure figures: every kind, on both canvases, in both main themes, at slide and Word size."""
import copy

import pytest
from pptx import Presentation
from pptx.util import Inches

from lumacode.office import canvas, figures, theme

SIZES = [(12.1, 4.9), (6.3, 2.6)]
SPECS = {
    "layers": {"kind": "layers", "side": "Security and governance", "layers": [
        {"label": "Experience", "items": [{"label": "Web", "icon": "globe"}, {"label": "Mobile", "icon": "smartphone"},
                                          {"label": "Partners", "icon": "team"}]},
        {"label": "Services", "items": ["Orders", "Billing", "Search", "Alerts"]},
        {"label": "Data", "items": [{"label": "Lakehouse", "icon": "database"}, "Catalogue", "Metrics"]},
        {"label": "Infrastructure", "items": ["Compute", "Storage"]}]},
    "pipeline": {"kind": "pipeline", "stages": [
        {"label": "Collect", "items": [{"label": "Events", "text": "Live stream", "icon": "zap"},
                                       {"label": "Files", "text": "Nightly", "icon": "document"}]},
        {"label": "Prepare", "items": [{"label": "Clean", "text": "Fix gaps", "icon": "filter"},
                                       {"label": "Join", "text": "One key", "icon": "link"},
                                       {"label": "Test", "text": "40 rules", "icon": "approve"}]},
        {"label": "Model", "items": [{"label": "Facts", "text": "By day", "icon": "database"},
                                     {"label": "Metrics", "text": "Agreed", "icon": "chart"}]},
        {"label": "Serve", "items": [{"label": "Reports", "text": "Weekly", "icon": "chart"},
                                     {"label": "Alerts", "text": "Instant", "icon": "warning"}]}]},
    "swimlane": {"kind": "swimlane", "stages": ["Request", "Check", "Approve", "Pay"], "lanes": [
        {"label": "Supplier", "cells": ["Send bill", None, None, {"text": "Get paid", "tone": "positive"}]},
        {"label": "Assistant", "cells": [{"text": "Read it", "tone": "accent"}, {"text": "Match order", "tone": "accent"},
                                         None, {"text": "Book entry", "tone": "neutral"}]},
        {"label": "Finance", "cells": [None, {"text": "Fix errors", "tone": "negative"},
                                       {"text": "Sign off", "tone": "gold"}, None]}]},
    "donut": {"kind": "donut", "center": "1,840", "center_label": "open cases", "parts": [
        {"label": "Price mismatch", "value": 820}, {"label": "Missing order", "value": 510},
        {"label": "Duplicate", "value": 330}, {"label": "Other", "value": 180}]},
}
BARE = [  # other shapes the same kinds must take
    {"kind": "layers", "layers": [{"label": f"Tier {i}", "items": [f"Part {j}" for j in range(6)]} for i in range(6)]},
    {"kind": "layers", "layers": [{"label": "Front", "items": ["Pages"]}, {"label": "Back", "items": ["Jobs", "Store"]}]},
    {"kind": "pipeline", "stages": [{"label": f"Step {i}", "items": [{"label": "Task"}] * (i % 5 + 1)} for i in range(6)]},
    {"kind": "pipeline", "stages": [{"label": "In", "items": [{"label": "Read"}]}, {"label": "Out", "items": [
        {"label": "Write", "text": "Once a day"}]}]},
    {"kind": "swimlane", "stages": [f"Week {i}" for i in range(6)],
     "lanes": [{"label": f"Team {i}", "cells": [None, "Plan", "Build", None, "Test", "Ship"]} for i in range(6)]},
    {"kind": "swimlane", "stages": ["Now", "Next"], "lanes": [{"label": x, "cells": [None, None]} for x in "AB"]},
    {"kind": "donut", "parts": [{"label": f"Group {i}", "value": v} for i, v in enumerate((40, 25, 15, 10, 7, 3))]},
    {"kind": "donut", "center": "70%", "parts": [{"label": "Done", "value": 70}, {"label": "Left", "value": 30}]},
]
ALL = list(SPECS.values()) + BARE
LONG = "a sentence that keeps going well past the point where anyone would still be reading it " * 14


@pytest.mark.parametrize("size", SIZES, ids=["slide", "word"])
@pytest.mark.parametrize("name", theme.PRIMARY)
def test_stays_in_its_box(name, size):
    (w, h), e = size, 0.011
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    for spec in ALL:
        cv = canvas.PptxCanvas(prs.slides.add_slide(prs.slide_layouts[6]), theme.get(name), [], "slide 1")
        figures.draw(cv, spec, 0.6, 1.6, w, h)
        page = canvas.HtmlCanvas(theme.get(name), w, h)
        figures.draw(page, spec, 0, 0, w, h)
        assert cv.warnings == page.warnings == [], spec
        shapes = list(cv.slide.shapes)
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
    ("layers", ("side",)), ("layers", ("layers", 1, "label")), ("layers", ("layers", 0, "items", 0, "label")),
    ("layers", ("layers", 1, "items", 2)), ("pipeline", ("stages", 0, "label")),
    ("pipeline", ("stages", 1, "items", 0, "label")), ("pipeline", ("stages", 1, "items", 2, "text")),
    ("swimlane", ("stages", 1)), ("swimlane", ("lanes", 0, "label")), ("swimlane", ("lanes", 0, "cells", 0)),
    ("donut", ("center",)), ("donut", ("center_label",)), ("donut", ("parts", 3, "label"))])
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


@pytest.mark.parametrize("kind,path,value,field", [
    ("layers", ("layers",), [], "layers"), ("layers", ("layers", 1, "items"), [], r"layers\[1\].*items"),
    ("layers", ("layers", 1, "items", 0), None, r"items\[0\].*label"), ("layers", ("side",), "", "side"),
    ("pipeline", ("stages",), None, "stages"), ("pipeline", ("stages", 0, "items", 1), "x", r"items\[1\].*object"),
    ("pipeline", ("stages", 0, "items", 1, "text"), [], r"items\[1\].*text"),
    ("swimlane", ("stages", 1), "", r"stages\[1\]"), ("swimlane", ("lanes", 2, "cells"), ["a"], r"lanes\[2\].*cells"),
    ("swimlane", ("lanes", 0, "cells", 0), {"text": "a", "tone": "pink"}, r"cells\[0\].*tone"),
    ("donut", ("parts", 1, "value"), "5", r"parts\[1\].*value"), ("donut", ("center",), " ", "center"),
    ("donut", ("parts",), [{"label": "a", "value": 0}] * 2, "above 0")])
def test_bad_spec_names_the_field(kind, path, value, field):
    spec = at = copy.deepcopy(SPECS[kind])
    for k in path[:-1]:
        at = at[k]
    at[path[-1]] = value
    with pytest.raises(ValueError, match=f"slide 2.*{field}"):
        figures.validate(spec, "slide 2")


def test_default_png_height(tmp_path):
    from PIL import Image
    assert figures.png(BARE[0], "warm", tmp_path / "a.png", 6.3) == []
    im = Image.open(tmp_path / "a.png")
    assert im.height / im.width == pytest.approx(6 * 0.62 / 6.3, abs=0.02)
