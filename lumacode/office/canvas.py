"""One small drawing surface, two back ends: native PowerPoint shapes, or an HTML page that Chrome turns into a PNG.

Units are inches from the top left. Colours are role names from theme.py, cat:0.. / cat_tint:0.., or a hex.
Both back ends size text with fit_size(), so a figure reads the same in a deck, a document and a workbook."""
from __future__ import annotations

import functools
import html
import io
import difflib
import json
import math
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MIN_PT = 12
LEAD = 1.22  # line height, in ems
PARA = 0.25  # space before a paragraph, in ems
HEAD = 0.3  # chevron and pentagon point depth, as a share of the short side
ICONS = Path(__file__).parent / "icons"
ICON_ROLES = ("accent", "on_dark", "dark_accent", "muted", "soft", "ink", "positive", "negative")
ALIASES = {
    "chart": "chart-column", "graph": "chart-column", "growth": "trending-up", "warning": "triangle-alert",
    "risk": "triangle-alert", "alert": "bell", "money": "dollar-sign", "cost": "dollar-sign", "team": "users",
    "people": "users", "person": "user", "time": "clock", "document": "file-text", "invoice": "file-text",
    "email": "mail", "idea": "lightbulb", "security": "shield-check", "approve": "user-check",
    "done": "circle-check-big",
    "goal": "target", "speed": "zap", "data": "database", "company": "building-2", "location": "map-pin",
    "chat": "message-square", "edit": "pencil", "process": "workflow", "ai": "cpu", "filter": "funnel",
    "sync": "refresh-cw", "delete": "trash-2", "web": "globe", "api": "code", "payment": "dollar-sign",
    "credit-card": "dollar-sign", "pay": "dollar-sign", "bank": "building-2", "calendar": "clock", "date": "clock",
    "phone": "smartphone", "storage": "hard-drive", "store": "database", "table": "table", "spreadsheet": "table",
    "contract": "file-text", "report": "file-text", "inbox": "mail", "fast": "zap", "legal": "shield-check",
    "compliance": "shield-check", "audit": "eye", "review": "eye", "plan": "target", "robot": "cpu", "agent": "cpu",
    "model": "cpu", "factory": "building-2", "home": "building-2", "train": "train-front", "cart": "package",
    "product": "package", "delivery": "truck", "shipping": "ship", "logistics": "ship", "flight": "plane",
    "integration": "link", "connect": "link", "network": "network", "support": "message-square", "star": "target",
    "award": "target", "handshake": "users", "customer": "user", "supplier": "truck", "start": "play",
    "stop": "x", "error": "x", "book": "file-text", "training": "lightbulb", "brain": "cpu", "percent": "chart-column",
    "pie-chart": "chart-column", "trend": "trending-up", "layers": "layers", "tool": "settings", "gear": "settings",
}


# ---------- colours and text size ----------
def colour(theme: dict, c: str) -> str:
    """Role, cat:N, cat_tint:N or hex, as #RRGGBB."""
    if re.fullmatch(r"#?[0-9A-Fa-f]{6}", c):
        return "#" + c.lstrip("#").upper()
    role, _, i = c.partition(":")
    v = theme.get({"cat": "cats", "cat_tint": "cat_tints"}.get(role, "") if i else role)
    v = v[int(i) % len(v)] if i.isdigit() and isinstance(v, list) else v
    if not (isinstance(v, str) and v.startswith("#")):
        raise ValueError(f"unknown colour {c!r}")
    return v


def _em(ch: str) -> float:
    if ch in " .,:;'|!()[]ijlIftr-/":
        return 0.31
    if ch in "MWmw%@&":
        return 0.87
    return 1.0 if ord(ch) >= 0x2E80 else 0.69 if ch.isupper() else 0.545


def text_width(text: str, size: float, bold: bool = False) -> float:
    """Estimated width in inches; on the wide side for Arial."""
    return sum(map(_em, text)) * size / 72 * (1.07 if bold else 1.0)


def norm(paras) -> list[tuple]:
    """str, or a list of str | (text, scale, color, bold), as full tuples, one per paragraph."""
    ps = [paras] if isinstance(paras, (str, tuple)) else paras
    ps = [(p,) if isinstance(p, str) else tuple(p) for p in ps]
    ps = [p + (1.0, None, None)[len(p) - 1:] for p in ps]
    return [(t, *p[1:]) for p in ps for t in (str(p[0]).split("\n") or [""])]


def _pt(size, scale) -> int:
    return max(MIN_PT, round(size * scale))


def _lines(text: str, size: float, w: float, bold: bool) -> tuple[int, bool]:
    """(lines, every word fits the width) for text wrapped at spaces."""
    n, used, ok, space = 1, 0.0, True, text_width(" ", size, bold)
    for word in text.split():
        ww = text_width(word, size, bold)
        if used and used + space + ww > w:
            n, used = n + 1, 0.0
        used += ww + (space if used else 0)
        if ww > w:
            ok, n, used = False, n + math.ceil(ww / max(w, 0.05)) - 1, w
    return n, ok


def fit_size(paras, w: float, h: float, lo: int = MIN_PT, hi: int = 18, bold: bool = False) -> tuple[int, float, bool]:
    """Largest size in lo..hi whose wrapped text fits w x h: (size, height, fits)."""
    ps, lo = norm(paras), max(MIN_PT, int(lo))
    for size in range(max(lo, int(hi)), lo - 1, -1):
        need, ok = 0.0, True
        for i, (t, sc, _, b) in enumerate(ps):
            pt = _pt(size, sc)
            n, fine = _lines(t, pt, w, bold if b is None else b)
            need, ok = need + n * pt * LEAD / 72 + (pt * PARA / 72 if i else 0), ok and fine
        if ok and need <= h + 1e-6:
            return size, need, True
    return lo, need, False


# ---------- icons ----------
@functools.lru_cache(1)
def _brands() -> dict:
    return {**json.loads((ICONS / "brands-extra.json").read_text()), **json.loads((ICONS / "brands.json").read_text())}


def icon_name(name) -> str | None:
    """The bundled icon a name stands for: Lucide name, plain alias, brand slug, then the closest spelling."""
    n = re.sub(r"[\s_]+", "-", str(name).strip().lower())
    for c in (n, ALIASES.get(n, "")):
        if re.fullmatch(r"[a-z0-9-]+", c) and (ICONS / f"{c}.svg").is_file():
            return c
    if n in _brands() or n.replace("-", "") in _brands():
        return n if n in _brands() else n.replace("-", "")
    names = {**{p.stem: p.stem for p in ICONS.glob("*.svg")}, **ALIASES}
    near = difflib.get_close_matches(n, names, 1, 0.8) or [w for w in n.split("-") if w in names]
    return names[near[0]] if near else None


def icon_svg(name: str, hexc: str) -> str | None:
    """Inline SVG that fills its parent, tinted."""
    n = icon_name(name)
    if n is None:
        return None
    size = 'width="100%" height="100%" style="display:block"'
    if (f := ICONS / f"{n}.svg").is_file():
        svg = re.sub(r'\s(?:width|height)="24"', "", re.sub(r"<!--.*?-->", "", f.read_text(), flags=re.S))
        return svg.replace("<svg", f"<svg {size}", 1).replace("currentColor", hexc)
    e = _brands()[n]
    rule = f' fill-rule="{e["fr"]}"' if e.get("fr") else ""
    return (f'<svg {size} xmlns="http://www.w3.org/2000/svg" viewBox="{e.get("vb", "0 0 24 24")}" fill="{hexc}">'
            f'<path{rule} d="{e["p"]}"/></svg>')


def icon_pngs(pairs) -> dict:
    """{(name, hex): transparent PNG path}. All that are missing from the cache render in one Chrome launch."""
    folder, px = Path(tempfile.gettempdir()) / "lumacode-icons", 64
    paths = {(n, c): folder / f"{icon_name(n)}-{c.lstrip('#')}.png" for n, c in pairs if icon_name(n)}
    todo = list({p: k for k, p in paths.items() if not p.is_file()}.items())
    if todo:
        from PIL import Image
        cols = 16
        cells = "".join(f'<div style="position:absolute;left:{i % cols * px}px;top:{i // cols * px}px;width:{px}px;'
                        f'height:{px}px">{icon_svg(*k)}</div>' for i, (_, k) in enumerate(todo))
        shot = _shoot(f"<!doctype html><body>{cells}", cols * px, math.ceil(len(todo) / cols) * px, 4, True)
        sheet, big = Image.open(io.BytesIO(shot)), px * 4
        folder.mkdir(exist_ok=True)
        for i, (p, _) in enumerate(todo):
            x, y = i % cols * big, i // cols * big
            tmp = p.with_name(f"{p.name}.{os.getpid()}")
            sheet.crop((x, y, x + big, y + big)).save(tmp, "PNG")
            os.replace(tmp, p)
    return {k: str(p) for k, p in paths.items()}


def _shoot(page_html: str, w: int, h: int, scale: float, clear: bool) -> bytes:
    """PNG of a page from headless Chrome. Own thread: sync Playwright refuses to run inside an event loop."""
    def go():
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", headless=True)
            try:
                page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=scale)
                page.set_content(page_html)
                return page.screenshot(omit_background=clear)
            finally:
                browser.close()
    try:
        with ThreadPoolExecutor(1) as ex:
            return ex.submit(go).result()
    except Exception as e:
        raise ValueError(f"Chrome could not draw the picture: {str(e).splitlines()[0] if str(e) else e!r}") from e


# ---------- canvases ----------
class _Canvas:
    def __init__(self, theme: dict, warnings: list, where: str):
        self.theme, self.warnings, self.where = theme, warnings, where

    def hex(self, c: str) -> str:
        return colour(self.theme, c)

    def warn(self, msg: str) -> None:
        self.warnings.append(f"{self.where}: {msg}")

    def prefetch(self, names, colors=ICON_ROLES) -> None:
        """Get many icons ready in one go. Only PowerPoint needs it."""

    def _fit(self, paras, w, h, lo, hi, bold):
        ps = norm(paras)
        size, _, ok = fit_size(paras, w, h, lo, hi, bold)
        if not ok:
            self.warn(f"text does not fit its box even at {size} pt, shorten it: {ps[0][0][:40]!r}")
        return ps, size

    def _arcs(self, parts):
        parts = [(float(v), c) for v, c in parts if v > 0]
        return parts or [(1.0, "line")]


class PptxCanvas(_Canvas):
    """Draws native, editable shapes on a python-pptx slide."""

    def __init__(self, slide, theme: dict, warnings: list, where: str):
        super().__init__(theme, warnings, where)
        self.slide = slide

    def _rgb(self, c):
        from pptx.dml.color import RGBColor
        return RGBColor.from_string(self.hex(c)[1:])

    def _plain(self, sh, name):
        """Name it and kill the theme shadow, which LibreOffice draws through p:style even when spPr is silent."""
        from pptx.oxml.ns import qn
        sh.name = name
        if hasattr(sh, "shadow"):
            sh.shadow.inherit = False
        for ref in sh._element.iter(qn("a:effectRef")):
            ref.set("idx", "0")

    def box(self, x, y, w, h, fill=None, line=None, radius=0.0, weight=0.75, shape="rect", name="figure"):
        from pptx.enum.shapes import MSO_SHAPE as S
        from pptx.util import Inches, Pt
        kind = {"rect": S.ROUNDED_RECTANGLE if radius else S.RECTANGLE, "ellipse": S.OVAL, "chevron": S.CHEVRON,
                "pentagon": S.PENTAGON}[shape]
        sh = self.slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
        if shape in ("chevron", "pentagon"):
            sh.adjustments[0] = HEAD
        elif radius and shape == "rect":
            sh.adjustments[0] = min(0.5, radius / min(w, h))
        if fill:
            sh.fill.solid()
            sh.fill.fore_color.rgb = self._rgb(fill)
        else:
            sh.fill.background()
        if line:
            sh.line.color.rgb, sh.line.width = self._rgb(line), Pt(weight)
        else:
            sh.line.fill.background()
        self._plain(sh, name)
        return sh

    def text(self, x, y, w, h, paras, lo=12, hi=18, color="ink", font="body", bold=False, italic=False, align="l",
             anchor="t", pad=0.0, into=None, name="figure text"):
        """into: an existing shape to fill, such as the title placeholder, instead of a new text box."""
        from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
        from pptx.util import Inches, Pt
        ps, size = self._fit(paras, w - 2 * pad, h - 2 * pad, lo, hi, bold)
        box = [Inches(v) for v in (x, y, w, h)]
        tb = into if into is not None else self.slide.shapes.add_textbox(*box)
        tb.left, tb.top, tb.width, tb.height = box
        self._plain(tb, name)
        tf = tb.text_frame
        tf.word_wrap, tf.auto_size = True, MSO_AUTO_SIZE.NONE
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = Inches(pad)
        tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}[anchor]
        for i, (t, sc, col, b) in enumerate(ps):
            p = tf.add_paragraph() if i else tf.paragraphs[0]
            p.alignment = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}[align]
            if i:
                p.space_before = Pt(round(_pt(size, sc) * PARA))
            r = p.add_run()
            r.text, f = t, r.font
            f.name, f.size, f.italic = self.theme["fonts"][font], Pt(_pt(size, sc)), italic
            f.bold, f.color.rgb = bold if b is None else b, self._rgb(col or color)
        return size

    def line(self, x1, y1, x2, y2, color="line", weight=1.0, dash=False, arrow=False):
        from pptx.enum.dml import MSO_LINE
        from pptx.enum.shapes import MSO_CONNECTOR
        from pptx.oxml.ns import qn
        from pptx.util import Inches, Pt
        ln = self.slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *(Inches(v) for v in (x1, y1, x2, y2)))
        ln.line.color.rgb, ln.line.width = self._rgb(color), Pt(weight)
        if dash:
            ln.line.dash_style = MSO_LINE.DASH
        if arrow:  # must stay last in a:ln, or PowerPoint offers a repair
            end = ln.line._get_or_add_ln().makeelement(qn("a:tailEnd"), {"type": "triangle", "w": "med", "len": "med"})
            ln.line._get_or_add_ln().append(end)
        self._plain(ln, "figure line")
        return ln

    def prefetch(self, names, colors=ICON_ROLES):
        try:
            icon_pngs([(n, self.hex(c)) for n in names for c in colors])
        except ValueError:
            pass  # icon() reports it

    def icon(self, name, x, y, size, color="accent"):
        from pptx.util import Inches
        hexc = self.hex(color)
        try:
            path = icon_pngs([(name, hexc)]).get((name, hexc))
        except ValueError as e:
            return self.warn(f"icon {name!r} left out. {e}")
        if path is None:
            return self.warn(f"no icon called {name!r}")
        pic = self.slide.shapes.add_picture(path, Inches(x), Inches(y), Inches(size), Inches(size))
        pic.name = "figure icon"
        pic._element.nvPicPr.cNvPr.set("descr", f"{name} icon")

    def ring(self, x, y, size, parts, hole=0.62):
        from lxml import etree
        from pptx.chart.data import CategoryChartData
        from pptx.enum.chart import XL_CHART_TYPE
        from pptx.oxml.ns import qn
        from pptx.util import Inches, Pt
        parts, data = self._arcs(parts), CategoryChartData()
        data.categories = [f"Part {i + 1}" for i in range(len(parts))]
        data.add_series("Share", [v for v, _ in parts])
        gf = self.slide.shapes.add_chart(XL_CHART_TYPE.DOUGHNUT, *(Inches(v) for v in (x, y, size, size)), data)
        gf.name, ch = "figure ring", gf.chart
        ch.has_legend = ch.has_title = False
        ch.plots[0].has_data_labels = False
        for i, (_, c) in enumerate(parts):
            fmt = ch.plots[0].series[0].points[i].format
            fmt.fill.solid()
            fmt.fill.fore_color.rgb = self._rgb(c)
            fmt.line.color.rgb, fmt.line.width = self._rgb("bg"), Pt(1.5 if len(parts) > 1 else 0)
        area = ch._chartSpace.find(".//" + qn("c:plotArea"))
        dough = area.find(qn("c:doughnutChart"))
        hs = dough.find(qn("c:holeSize"))
        (etree.SubElement(dough, qn("c:holeSize")) if hs is None else hs).set("val", str(round(hole * 100)))
        if (old := area.find(qn("c:layout"))) is not None:
            area.remove(old)
        lay = etree.Element(qn("c:layout"))
        man = etree.SubElement(lay, qn("c:manualLayout"))
        for k, v in (("layoutTarget", "inner"), ("xMode", "edge"), ("yMode", "edge"), ("x", "0.01"), ("y", "0.01"),
                     ("w", "0.98"), ("h", "0.98")):
            etree.SubElement(man, qn(f"c:{k}")).set("val", v)
        area.insert(0, lay)
        return gf


class HtmlCanvas(_Canvas):
    """Draws absolutely positioned elements at 96 px per inch. Transparent unless bg is true."""

    def __init__(self, theme: dict, w: float, h: float, bg: bool = False, warnings: list | None = None,
                 where: str = "figure"):
        super().__init__(theme, [] if warnings is None else warnings, where)
        self.w, self.h, self.bg, self.parts = w, h, bg, []
        self.marks = []  # (x, y, w, h) of everything drawn, in inches

    def _put(self, x, y, w, h, style="", inner="", cls="s"):
        self.marks.append((x, y, w, h))
        pos = ";".join(f"{k}:{v * 96:.2f}px" for k, v in (("left", x), ("top", y), ("width", w), ("height", h)))
        self.parts.append(f'<div class="{cls}" style="{pos};{style}">{inner}</div>')

    def box(self, x, y, w, h, fill=None, line=None, radius=0.0, weight=0.75, shape="rect", name="figure"):
        f, st = self.hex(fill) if fill else "none", self.hex(line) if line else "none"
        if shape in ("chevron", "pentagon"):
            px, py = w * 96, h * 96
            d = HEAD * min(px, py)
            pts = [(0, 0), (px - d, 0), (px, py / 2), (px - d, py), (0, py), (d if shape == "chevron" else 0, py / 2)]
            poly = " ".join(f"{a:.2f},{b:.2f}" for a, b in pts)
            return self._put(x, y, w, h, inner=f'<svg width="100%" height="100%"><polygon points="{poly}" fill="{f}" '
                                               f'stroke="{st}" stroke-width="{weight * 4 / 3:.2f}"/></svg>')
        corner = "50%" if shape == "ellipse" else f"{min(radius, w / 2, h / 2) * 96:.2f}px"
        edge = f";border:{weight * 4 / 3:.2f}px solid {st}" if line else ""
        self._put(x, y, w, h, f"background:{f};border-radius:{corner}{edge}")

    def text(self, x, y, w, h, paras, lo=12, hi=18, color="ink", font="body", bold=False, italic=False, align="l",
             anchor="t", pad=0.0):
        ps, size = self._fit(paras, w - 2 * pad, h - 2 * pad, lo, hi, bold)
        fonts = self.theme["fonts"]
        back = "Georgia, serif" if font == "head" and fonts["head"] != fonts["body"] else \
            "Carlito, 'Helvetica Neue', Arial, sans-serif"
        out = []
        for i, (t, sc, col, b) in enumerate(ps):
            pt = _pt(size, sc)
            top = pt * PARA if i else 0
            out.append(f'<div style="font-size:{pt}pt;font-weight:{700 if (bold if b is None else b) else 400};'
                       f'color:{self.hex(col or color)};margin-top:{top:.1f}pt">{html.escape(t)}</div>')
        face = re.sub(r"[^\w .-]", "", fonts[font])
        self._put(x, y, w, h, f"padding:{pad * 96:.2f}px;font-family:'{face}', {back};"
                  f"font-style:{'italic' if italic else 'normal'};text-align:"
                  f"{dict(l='left', c='center', r='right')[align]};justify-content:"
                  f"{dict(t='flex-start', m='center', b='flex-end')[anchor]}", "".join(out), "s t")
        return size

    def line(self, x1, y1, x2, y2, color="line", weight=1.0, dash=False, arrow=False):
        x, y, c, wt = min(x1, x2), min(y1, y2), self.hex(color), weight * 4 / 3
        ax, ay, bx, by = ((v - o) * 96 for v, o in ((x1, x), (y1, y), (x2, x), (y2, y)))
        dist, head = math.hypot(bx - ax, by - ay) or 1, ""
        if arrow:
            ux, uy, n = (bx - ax) / dist, (by - ay) / dist, max(3 * wt, 6)
            mx, my, half = bx - ux * n, by - uy * n, n / 2
            head = (f'<polygon points="{bx:.2f},{by:.2f} {mx - uy * half:.2f},{my + ux * half:.2f} '
                    f'{mx + uy * half:.2f},{my - ux * half:.2f}" fill="{c}"/>')
            bx, by = mx, my
        dashes = f' stroke-dasharray="{4 * wt:.1f} {3 * wt:.1f}"' if dash else ""
        self._put(x, y, abs(x2 - x1), abs(y2 - y1), inner='<svg width="1" height="1" style="overflow:visible">'
                  f'<line x1="{ax:.2f}" y1="{ay:.2f}" x2="{bx:.2f}" y2="{by:.2f}" stroke="{c}" stroke-width="{wt:.2f}"'
                  f'{dashes}/>{head}</svg>')

    def icon(self, name, x, y, size, color="accent"):
        svg = icon_svg(name, self.hex(color))
        if svg is None:
            return self.warn(f"no icon called {name!r}")
        self._put(x, y, size, size, inner=svg)

    def ring(self, x, y, size, parts, hole=0.62):
        parts, at, arcs = self._arcs(parts), 0.0, []
        total, band, gap = sum(v for v, _ in parts), 50 * (1 - hole), 0.5 if len(parts) > 1 else 0
        for v, c in parts:
            share = v / total * 100
            arcs.append(f'<circle cx="50" cy="50" r="{50 - band / 2:.2f}" fill="none" stroke="{self.hex(c)}" '
                        f'stroke-width="{band:.2f}" pathLength="100" stroke-dasharray="{max(0.1, share - gap):.3f} 100"'
                        f' stroke-dashoffset="{-at:.3f}"/>')
            at += share
        self._put(x, y, size, size, inner='<svg viewBox="0 0 100 100" width="100%" height="100%" '
                  f'style="transform:rotate(-90deg)">{"".join(arcs)}</svg>')

    def html(self) -> str:
        bg = self.hex("bg") if self.bg else "transparent"
        return (f'<!doctype html><html><head><meta charset="utf-8"><style>html,body{{margin:0;background:{bg}}}'
                f'svg{{display:block}}.s{{position:absolute;box-sizing:border-box}}.t{{display:flex;flex-direction:column;'
                f'line-height:{LEAD - 0.02:.2f};overflow-wrap:break-word}}</style></head><body>{"".join(self.parts)}'
                '</body></html>')

    def png(self, path, scale: float = 2) -> str:
        Path(path).write_bytes(_shoot(self.html(), math.ceil(self.w * 96), math.ceil(self.h * 96), scale, not self.bg))
        return str(path)
