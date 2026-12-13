"""Graphs and charts: both canvases, both main themes, slide and Word size, and the geometry of the routing."""
import copy

import pytest
from pptx import Presentation
from pptx.util import Inches

from lumacode.office import canvas, figures, theme
from lumacode.office import graph as G

SIZES = [(12.1, 4.9), (6.3, 2.6)]


def make(nodes, edges, **more):
    """"a:Label:kind:icon" and "a>b:label" in short."""
    ns = [dict(zip(("id", "label", "kind", "icon"), n.split(":"))) for n in nodes]
    es = [dict(zip(("from", "to", "label"), [*e.split(":")[0].split(">"), *e.split(":")[1:]])) for e in edges]
    return {"kind": "graph", "nodes": ns, "edges": es, **more}


GRAPHS = {
    "line": make(["a:Order:start", "b:Check:step", "c:Pack:step", "d:Ship:step", "e:Done:end"],
                 ["a>b", "b>c", "c>d", "d>e"]),
    "merge": make(["a:Invoice in:start", "b:Read lines:step:file", "c:Find order:step:search", "d:Match:step:link",
                   "e:Pay:end"], ["a>b", "a>c", "b>d", "c>d", "d>e", "a>e"]),
    "loop": make(["a:Draft:step:edit", "b:Review:step", "c:Good?:decision", "d:Publish:end"],
                 ["a>b", "b>c", "c>d:Yes", "c>a:No"]),
    "map": make(["web:Web app:step:globe", "app:Phone:step", "api:Gateway:step:cloud", "auth:Sign in:step",
                 "ord:Orders:step", "bill:Billing:step", "q:Queue:store", "db:Orders DB:store:database",
                 "led:Ledger:store", "bi:Reports:end"],
                ["web>api", "app>api", "api>auth", "api>ord", "api>bill", "ord>q", "ord>db", "bill>led", "bill>q",
                 "db>bi", "led>bi", "api>bi"]),
}
HARD = {
    "cross": make(["a:A", "b:B", "c:C", "d:D"], ["a>c", "a>d", "b>c", "b>d"]),
    "inner_loop": make(["a:A", "b:B", "c:C", "d:D", "e:E"], ["a>b", "a>c", "b>d", "c>e", "d>b:redo", "d>a", "e>c"]),
    "skips": make([f"{c}:{c}" for c in "abcdef"], ["a>b", "b>c", "c>d", "d>e", "e>f", "a>f", "b>e", "a>d", "f>a"]),
}
CHARTS = {
    "column": {"kind": "chart", "type": "column", "categories": ["2021", "2022", "2023", "2024", "2025"], "unit": "%",
               "series": [{"name": "Touchless", "values": [41, 52, 63, 78, 92]}], "highlight": "2025"},
    "bar": {"kind": "chart", "type": "bar", "categories": ["Europe", "Asia Pacific", "Americas"],
            "series": [{"name": "Plan", "values": [40, 32, 28]}, {"name": "Actual", "values": [44, 30, 31.5]}]},
    "line": {"kind": "chart", "type": "line", "categories": ["Jan", "Feb", "Mar", "Apr", "May", "Jun"], "unit": "$",
             "series": [{"name": "Cloud", "values": [120, 135, 150, 148, 170, 190]},
                        {"name": "On site", "values": [210, 200, 190, 182, 180, 184]}]},
}
MORE = [
    {"kind": "chart", "type": t, "categories": list("ABCDEFGHIJKL"), "series": [
        {"name": f"Team {k}", "values": [(i * 7 + k * 5) % 23 - low for i in range(12)]} for k in range(m)]}
    for t in ("column", "bar", "line") for low in (0, 9, 30) for m in (1, 4)
] + [{"kind": "chart", "type": t, "categories": ["North", "South", "West"],
      "series": [{"name": "Change", "values": v}]} for t in ("column", "bar", "line") for v in ([4, -2.5, 1], [0, 0, 0])]
DOWN = [{**GRAPHS[k], "dir": "down"} for k in ("loop", "merge")]
ALL = [*GRAPHS.values(), *CHARTS.values(), *MORE, *HARD.values()]
BIG = [{**g, "dir": "down"} for g in (*GRAPHS.values(), *HARD.values())]
LONG = "a sentence that keeps going well past the point where anyone would still be reading it " * 14


def inside(marks, w, h, dx=0.0, dy=0.0, e=0.011):
    return all(a >= 0 and b >= 0 and x >= dx - e and y >= dy - e and x + a <= dx + w + e and y + b <= dy + h + e
               for x, y, a, b in marks)


@pytest.mark.parametrize("size", SIZES, ids=["slide", "word"])
@pytest.mark.parametrize("name", theme.PRIMARY)
def test_stays_in_its_box(name, size, tmp_path):
    w, h = size
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    pages = []
    for spec in ALL + (BIG if w > 10 else []):
        h = max(size[1], 0.3 * len(spec["categories"]) + 0.5) if spec.get("type") == "bar" else size[1]
        cv = canvas.PptxCanvas(prs.slides.add_slide(prs.slide_layouts[6]), theme.get(name), [], "slide 1")
        figures.draw(cv, spec, 0.6, 1.6, w, h)
        page = canvas.HtmlCanvas(theme.get(name), w, h, where="slide 1")
        figures.draw(page, spec, 0, 0, w, h)
        assert cv.warnings == page.warnings == [], spec
        assert inside(page.marks, w, h), spec
        pages.append((spec, page))
    prs.save(tmp_path / "f.pptx")
    for slide, (spec, page) in zip(Presentation(tmp_path / "f.pptx").slides, pages):
        h = page.h
        shapes = list(slide.shapes)
        assert len(shapes) == len(page.marks) > 3
        assert inside([[v / 914400 for v in (s.left, s.top, s.width, s.height)] for s in shapes], w, h, 0.6, 1.6), spec
        assert all(r.font.size.pt >= 12 for s in shapes if s.has_text_frame for p in s.text_frame.paragraphs
                   for r in p.runs)


def hit(a, b, e=0.005):
    """Two boxes share area; a line is a box without thickness."""
    return all(a[k] < b[k] + b[k + 2] - e and b[k] < a[k] + a[k + 2] - e for k in (0, 1))


@pytest.mark.parametrize("way", ["right", "down"])
@pytest.mark.parametrize("size", SIZES, ids=["slide", "word"])
@pytest.mark.parametrize("key", [*GRAPHS, *HARD])
def test_routing(key, size, way):
    spec = {**{**GRAPHS, **HARD}[key], "dir": way}
    p = G.plan(spec, *size)
    ids, nodes, segs = [n["id"] for n in spec["nodes"]], p["nodes"], []
    assert not any(hit(a, b) for i, a in enumerate(nodes) for b in nodes[:i])
    for i, (d, e) in enumerate(zip(spec["edges"], p["edges"])):
        for (x1, y1), (x2, y2) in zip(e["points"], e["points"][1:]):
            assert abs(x1 - x2) < 1e-6 or abs(y1 - y2) < 1e-6
            seg = (min(x1, x2), min(y1, y2), abs(x1 - x2), abs(y1 - y2))
            segs.append((i, seg))
            for k, n in enumerate(nodes):
                if ids[k] not in (d["from"], d["to"]):
                    assert not hit(seg, n, -0.005), (d, ids[k])
        if e["label"]:
            assert not any(hit(e["label"], n) for n in nodes), d
    for i, a in segs:  # no edge lies on top of another
        for j, b in segs:
            for k in (0, 1):
                if i < j and a[k + 2] < 1e-6 and b[k + 2] < 1e-6 and abs(a[k] - b[k]) < 0.004:
                    o = 1 - k
                    assert min(a[o] + a[o + 2], b[o] + b[o + 2]) - max(a[o], b[o]) < 0.01, (i, j)
    back = {k for k, e in enumerate(p["edges"]) if e["back"]}
    assert (len(back) == 1) if key in ("loop", "skips") else (not back or key == "inner_loop")


def test_chrome_text_stays_in_its_box():
    from playwright.sync_api import sync_playwright
    js = """() => [...document.querySelectorAll('.t')].filter(e => e.scrollHeight > e.clientHeight + 3
            || e.scrollWidth > e.clientWidth + 2).map(e => e.innerText)"""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        for w, h in SIZES:
            for spec in ALL:
                cv = canvas.HtmlCanvas(theme.get("blue"), w, h)
                figures.draw(cv, spec, 0, 0, w, h)
                page.set_content(cv.html())
                assert page.evaluate(js) == [], (w, spec)
        browser.close()


@pytest.mark.parametrize("spec,path", [
    (GRAPHS["loop"], ("nodes", 1, "label")), (GRAPHS["loop"], ("edges", 2, "label")),
    (GRAPHS["loop"], ("edges", 3, "label")), (DOWN[0], ("edges", 3, "label")), (DOWN[0], ("edges", 2, "label")),
    (CHARTS["column"], ("categories", 1)), (CHARTS["bar"], ("categories", 0)), (CHARTS["line"], ("series", 0, "name"))])
def test_long_text_warns_and_stays_inside(spec, path):
    spec = at = copy.deepcopy(spec)
    for k in path[:-1]:
        at = at[k]
    at[path[-1]] = LONG
    for w, h in SIZES:
        cv = canvas.HtmlCanvas(theme.get("blue"), w, h, where="slide 3")
        figures.draw(cv, spec, 0, 0, w, h)
        assert cv.warnings and cv.warnings[0].startswith("slide 3: text does not fit")
        assert inside(cv.marks, w, h)


def test_crowded_graphs_stay_inside():
    ids = [f"n{i}" for i in range(12)]
    for edges in ([f"n{i}>n{i + 1}" for i in range(11)], [f"n0>n{i}" for i in range(1, 12)],
                  [f"n{i}>n{j}" for i in range(4) for j in range(4, 9)]):
        for way in ("right", "down"):
            for w, h in SIZES:
                cv = canvas.HtmlCanvas(theme.get("blue"), w, h)
                figures.draw(cv, make([f"{i}:{i}" for i in ids], edges, dir=way), 0, 0, w, h)
                assert inside(cv.marks, w, h)


@pytest.mark.parametrize("base,change,field", [
    ("loop", {"nodes": [{"id": "a", "label": "A"}]}, "nodes"),
    ("loop", {"nodes": [{"id": "a", "label": "A"}] * 2}, r"nodes\[1\].*id"),
    ("loop", {"nodes": [{"id": "a", "label": "A"}, {"id": "b"}]}, r"nodes\[1\].*label"),
    ("loop", {"nodes": [{"id": "a", "label": "A", "kind": "x"}] * 2}, r"nodes\[0\].*kind"),
    ("loop", {"edges": []}, "edges"), ("loop", {"edges": [{"from": "a", "to": "z"}]}, r"edges\[0\].*to must"),
    ("loop", {"edges": [{"from": "a", "to": "a"}]}, r"edges\[0\].*different"), ("loop", {"dir": "up"}, "dir"),
    ("bar", {"type": "pie"}, "type"), ("bar", {"categories": ["a"]}, "categories"),
    ("bar", {"series": [{"name": "x", "values": [1]}]}, r"series\[0\].*values"),
    ("bar", {"series": [{"name": "x", "values": [1, 2, "3"]}]}, r"series\[0\].*values"),
    ("bar", {"series": [{"values": [1, 2, 3]}]}, r"series\[0\].*name"), ("bar", {"highlight": "Mars"}, "highlight")])
def test_bad_spec_names_the_field(base, change, field):
    with pytest.raises(ValueError, match=f"slide 2.*{field}"):
        figures.validate({**{**GRAPHS, **CHARTS}[base], **change}, "slide 2")
