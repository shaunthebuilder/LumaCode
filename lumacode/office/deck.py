"""JSON spec -> conservative 16:9 PowerPoint deck (python-pptx), plus a lint check and a soffice render.

Only rectangles, rounded rectangles, text boxes, straight lines, native tables/charts and pictures:
PowerPoint repair loops came from fancier shapes. Fonts: Georgia (headlines), Calibri (body)."""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE, MSO_SHAPE_TYPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Emu, Inches, Pt

HEAD, BODY = "Georgia", "Calibri"
FONTS = {HEAD, BODY}
MIN_PT = 12
W, H, M = 13.333, 7.5, 0.6
THEMES = {
    "warm": dict(bg="#F7F3EC", card="#FFFDF9", ink="#2B2622", muted="#6E655C", line="#E6DED2",
                 accents=["#C2623F", "#6B7B3A", "#4F6D8A"]),
    "cool": dict(bg="#FFFFFF", card="#F4F7FA", ink="#1F2A37", muted="#5B6B7B", line="#DCE3EA",
                 accents=["#2F6FB0", "#2E8B7A", "#C27B2F"]),
    "mono": dict(bg="#FFFFFF", card="#F5F5F5", ink="#222222", muted="#666666", line="#DDDDDD",
                 accents=["#222222", "#666666", "#999999", "#C0392B"]),
    "ink": dict(bg="#1E1B18", card="#27231F", ink="#EDE6DC", muted="#A89F94", line="#3A342E",
                accents=["#E07A55", "#9AAE5C", "#7FA0C0"]),
}
LAYOUTS = ("title", "section", "statement", "bullets", "two_col", "compare", "kpis", "chart", "table",
           "image", "timeline", "quote", "closing")
NON_CONTENT = {"title", "section", "statement", "quote", "closing"}
CHARTS = {"bar": XL_CHART_TYPE.BAR_CLUSTERED, "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
          "line": XL_CHART_TYPE.LINE_MARKERS, "pie": XL_CHART_TYPE.PIE, "stacked": XL_CHART_TYPE.COLUMN_STACKED}
EM = "—"


# ---------- paths ----------

def safe(p: str | Path, root: str | Path | None) -> Path:
    """Resolve p (relative to root) and refuse anything outside root, symlinks included."""
    if root is None:
        return Path(p).resolve()
    base = Path(root).resolve()
    rp = (base / p).resolve() if not Path(p).is_absolute() else Path(p).resolve()
    if rp != base and base not in rp.parents:
        raise ValueError(f"path {p} is outside the project folder")
    return rp


# ---------- validation ----------

def _need(cond, where, msg):
    if not cond:
        raise ValueError(f"{where}: {msg}")


def _items(v, where, key="items", most=None, dicts_ok=True):
    _need(isinstance(v, list) and v, where, f"'{key}' must be a non-empty list")
    if most:
        _need(len(v) <= most, where, f"'{key}' has {len(v)} entries; at most {most}")
    for it in v:
        ok = isinstance(it, str) or (dicts_ok and isinstance(it, dict) and isinstance(it.get("text"), str))
        _need(ok, where, f"each of '{key}' must be text" + (" or {text, sub}" if dicts_ok else ""))


def validate(spec: dict) -> None:
    _need(isinstance(spec, dict), "spec", "must be a JSON object")
    _need(isinstance(spec.get("title"), str) and spec["title"].strip(), "spec", "needs a 'title'")
    _need(spec.get("theme", "warm") in THEMES, "spec", f"theme must be one of {', '.join(THEMES)}")
    slides = spec.get("slides")
    _need(isinstance(slides, list) and slides, "spec", "'slides' must be a non-empty list")
    for i, s in enumerate(slides, 1):
        lay = s.get("layout") if isinstance(s, dict) else None
        where = f"slide {i} ({lay})"
        _need(lay in LAYOUTS, f"slide {i}", f"layout must be one of {', '.join(LAYOUTS)}")
        def txt(k, req=True):
            _need(isinstance(s.get(k), str) and s[k].strip() if req else isinstance(s.get(k, ""), str),
                  where, f"'{k}' must be text")
        if lay in ("statement",):
            txt("text")
        elif lay == "quote":
            txt("text"); txt("by")
        else:
            txt("title")
        if lay == "bullets":
            _items(s.get("items"), where, most=5)
        elif lay == "two_col":
            for side in ("left", "right"):
                c = s.get(side)
                _need(isinstance(c, dict), where, f"'{side}' must be {{heading, items}}")
                _items(c.get("items"), where, f"{side}.items", most=6)
        elif lay == "compare":
            o = s.get("options")
            _need(isinstance(o, list) and 2 <= len(o) <= 3, where, "'options' needs 2-3 entries")
            for j, op in enumerate(o):
                _need(isinstance(op, dict) and isinstance(op.get("name"), str), where, f"option {j + 1} needs a 'name'")
                _items(op.get("points"), where, f"options[{j + 1}].points", most=5, dicts_ok=False)
        elif lay == "kpis":
            it = s.get("items")
            _need(isinstance(it, list) and 2 <= len(it) <= 4, where, "'items' needs 2-4 {value, label}")
            for k in it:
                _need(isinstance(k, dict) and "value" in k and "label" in k, where, "each kpi needs value and label")
        elif lay == "chart":
            _need(s.get("type") in CHARTS, where, f"'type' must be one of {', '.join(CHARTS)}")
            cats = s.get("categories")
            _need(isinstance(cats, list) and cats, where, "'categories' must be a non-empty list")
            ser = s.get("series")
            _need(isinstance(ser, list) and ser, where, "'series' must be a non-empty list of {name, values}")
            for se in ser:
                _need(isinstance(se, dict) and isinstance(se.get("values"), list), where, "each series needs name and values")
                nm = se.get("name", "?")
                _need(len(se["values"]) == len(cats), where,
                      f"series '{nm}' has {len(se['values'])} values for {len(cats)} categories")
                _need(all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in se["values"]),
                      where, f"series '{nm}' values must be numbers")
            if s["type"] == "pie":
                _need(len(ser) == 1, where, "a pie chart takes exactly one series")
        elif lay == "table":
            cols, rows = s.get("columns"), s.get("rows")
            _need(isinstance(cols, list) and cols, where, "'columns' must be a non-empty list")
            _need(isinstance(rows, list) and rows, where, "'rows' must be a non-empty list")
            for j, r in enumerate(rows, 1):
                _need(isinstance(r, list) and len(r) == len(cols), where,
                      f"row {j} has {len(r) if isinstance(r, list) else '?'} cells for {len(cols)} columns")
        elif lay == "image":
            txt("path")
        elif lay == "timeline":
            st = s.get("steps")
            _need(isinstance(st, list) and 3 <= len(st) <= 6, where, "'steps' needs 3-6 {label, text}")
            for k in st:
                _need(isinstance(k, dict) and isinstance(k.get("label"), str), where, "each step needs a 'label'")
        elif lay == "closing" and s.get("items") is not None:
            _items(s["items"], where, most=5)


# ---------- text fitting ----------

def _lines(paras, size, w_in):
    cpl = max(1, int(w_in * 72 / (size * 0.52)))
    return sum(max(1, math.ceil(len(t) / cpl)) for t, _ in paras)


def fits(paras, size, w_in, h_in):
    """paras: [(text, size_scale)]. Approximate: chars per line from average glyph width."""
    need = sum(max(1, math.ceil(len(t) / max(1, int((w_in - 0.2) * 72 / (size * sc * 0.52)))))
               * size * sc * 1.2 for t, sc in paras)
    return need / 72 <= h_in - 0.1


def pick(paras, w, h, lo, hi):
    for s in range(hi, lo - 1, -1):
        if fits(paras, s, w, h):
            return s, False
    return lo, True


# ---------- drawing ----------

class Ctx:
    def __init__(self, spec, root):
        self.spec, self.root = spec, root
        self.t = THEMES[spec.get("theme", "warm")]
        self.warnings: list[str] = []
        self.n = 0

    def rgb(self, key_or_hex):
        if isinstance(key_or_hex, RGBColor):
            return key_or_hex
        h = self.t.get(key_or_hex, key_or_hex)
        return RGBColor.from_string(h.lstrip("#"))

    def acc(self, i):
        a = self.t["accents"]
        return RGBColor.from_string(a[i % len(a)].lstrip("#"))


def _rect(c, sl, x, y, w, h, fill, line=None, rounded=False, name="card"):
    sh = sl.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE,
                             Inches(x), Inches(y), Inches(w), Inches(h))
    sh.name = name
    if rounded:
        sh.adjustments[0] = 0.06
    sh.fill.solid()
    sh.fill.fore_color.rgb = fill
    if line is None:
        sh.line.fill.background()
    else:
        sh.line.color.rgb = line
        sh.line.width = Pt(0.75)
    sh.shadow.inherit = False
    return sh


def _no_shadow(sh) -> None:
    """No shadow anywhere: explicit empty a:effectLst, and the shape style's effectRef points at none.
    LibreOffice draws the theme effect via p:style even when spPr is silent."""
    from pptx.oxml.ns import qn
    sp = sh._element
    spPr = sp.find(qn("p:spPr"))
    if spPr is None or sp.tag not in (qn("p:sp"), qn("p:cxnSp")):
        return
    if spPr.find(qn("a:effectLst")) is None:
        sh.shadow.inherit = False
    style = sp.find(qn("p:style"))
    ref = style.find(qn("a:effectRef")) if style is not None else None
    if ref is not None:
        ref.set("idx", "0")


def _text(c, sl, x, y, w, h, paras, lo, hi, font=BODY, color="ink", bold=False, italic=False,
          align=None, anchor=MSO_ANCHOR.TOP, name="body", what="text"):
    """paras: list of str or (text, scale, color_or_None, bold_or_None)."""
    norm = [(p, 1.0, None, None) if isinstance(p, str) else tuple(p) + (None,) * (4 - len(p)) for p in paras]
    size, over = pick([(p[0], p[1]) for p in norm], w, h, lo, hi)
    if over:
        c.warnings.append(f"slide {c.n}: {what} overflows its box even at {lo}pt; shorten it")
    tb = sl.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(0.1)
    tf.margin_top = tf.margin_bottom = Inches(0.05)
    for i, (t, sc, col, b) in enumerate(norm):
        para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        if align is not None:
            para.alignment = align
        if i:
            para.space_before = Pt(6)
        r = para.add_run()
        r.text = t
        f = r.font
        f.name, f.size = font, Pt(max(MIN_PT, round(size * sc)))
        f.bold = bold if b is None else b
        f.italic = italic
        f.color.rgb = col if isinstance(col, RGBColor) else c.rgb(col or color)
    return tb


def _bul(items):
    out = []
    for it in items:
        if isinstance(it, dict):
            out.append(("•  " + it["text"], 1.0, None, None))
            subs = it.get("sub") or []
            for s in ([subs] if isinstance(subs, str) else subs):
                out.append(("      –  " + s, 0.85, "muted", None))
        else:
            out.append(("•  " + it, 1.0, None, None))
    return out


def _title(c, sl, s, layout):
    _rect(c, sl, M, 0.42, 0.7, 0.06, c.acc(0), name="marker")
    _text(c, sl, M - 0.1, 0.55, W - 2 * M + 0.2, 1.0, [s["title"]], 24, 32, font=HEAD,
          anchor=MSO_ANCHOR.TOP, name=f"title:{layout}", what="title")


def _footer(c, sl, s, content):
    if content:
        _text(c, sl, W - M - 4.5, 6.92, 4.6, 0.4, [f"{c.spec['title']}   {c.n}"], 12, 12, color="muted",
              align=PP_ALIGN.RIGHT, name="footer")
    if s.get("source"):
        _text(c, sl, M - 0.1, 6.92, 7.5, 0.4, [f"Source: {s['source']}"], 12, 12, color="muted", name="footer")


def _card(c, sl, x, y, w, h, hi=False):
    return _rect(c, sl, x, y, w, h, c.rgb("card"), c.acc(0) if hi else c.rgb("line"), rounded=True)


def _cols(n, gap=0.3, x0=M, width=W - 2 * M):
    cw = (width - gap * (n - 1)) / n
    return [(x0 + i * (cw + gap), cw) for i in range(n)]


BODY_Y, BODY_H = 1.75, 4.95


def draw(c, sl, s):
    lay = s["layout"]
    content = lay not in NON_CONTENT
    if lay == "title":
        _rect(c, sl, 0, 0, 0.35, H, c.acc(0), name="marker")
        _text(c, sl, 1.0, 1.9, 11.3, 2.2, [s["title"]], 28, 44, font=HEAD, anchor=MSO_ANCHOR.BOTTOM,
              name="title:title", what="title")
        _rect(c, sl, 1.1, 4.3, 1.2, 0.06, c.acc(1), name="marker")
        if s.get("subtitle"):
            _text(c, sl, 1.0, 4.5, 11.3, 1.0, [s["subtitle"]], 16, 22, color="muted")
        line = " · ".join(x for x in (c.spec.get("author"), s.get("date")) if x)
        if line:
            _text(c, sl, 1.0, 5.6, 11.3, 0.5, [line], 14, 14, color="muted")
    elif lay == "section":
        _text(c, sl, 1.0, 1.6, 3.0, 1.6, [str(s.get("number", ""))], 60, 72, font=HEAD, color=c.acc(0),
              name="number")
        _rect(c, sl, 1.1, 3.3, 1.2, 0.06, c.acc(0), name="marker")
        _text(c, sl, 1.0, 3.5, 11.3, 1.5, [s["title"]], 28, 40, font=HEAD, name="title:section", what="title")
        if s.get("kicker"):
            _text(c, sl, 1.0, 5.1, 11.3, 0.9, [s["kicker"]], 16, 20, color="muted")
    elif lay == "statement":
        _rect(c, sl, 1.0, 1.5, 0.9, 0.08, c.acc(0), name="marker")
        _text(c, sl, 0.9, 1.75, 11.5, 3.2, [s["text"]], 28, 40, font=HEAD, name="title:statement",
              anchor=MSO_ANCHOR.MIDDLE, what="statement")
        if s.get("support"):
            _text(c, sl, 0.9, 5.2, 11.5, 1.0, [s["support"]], 16, 20, color="muted")
    elif lay == "quote":
        _text(c, sl, 0.9, 0.5, 2, 1.9, ["“"], 80, 80, font=HEAD, color=c.acc(0), name="marker")
        _text(c, sl, 1.4, 1.9, 10.6, 3.0, [s["text"]], 24, 36, font=HEAD, italic=True,
              name="title:quote", anchor=MSO_ANCHOR.MIDDLE, what="quote")
        _text(c, sl, 1.4, 5.1, 10.6, 0.6, [s["by"]], 16, 18, color="muted")
    elif lay == "closing":
        _rect(c, sl, 0, 0, 0.35, H, c.acc(0), name="marker")
        _text(c, sl, 1.0, 0.9, 11.3, 1.4, [s["title"]], 28, 40, font=HEAD, name="title:closing", what="title")
        if s.get("items"):
            _card(c, sl, 1.0, 2.6, 11.3, 3.1)
            _text(c, sl, 1.3, 2.8, 10.7, 2.7, _bul(s["items"]), 14, 20, what="next steps")
        if s.get("contact"):
            _text(c, sl, 1.0, 6.0, 11.3, 0.6, [s["contact"]], 14, 16, color="muted")
    else:
        _title(c, sl, s, lay)
        globals()[f"_l_{lay}"](c, sl, s)
    _footer(c, sl, s, content)
    if s.get("notes"):
        sl.notes_slide.notes_text_frame.text = s["notes"]


def _l_bullets(c, sl, s):
    _text(c, sl, M, BODY_Y, W - 2 * M, BODY_H, _bul(s["items"]), 14, 20, what="bullet list")


def _l_two_col(c, sl, s):
    for (x, w), side, i in zip(_cols(2), ("left", "right"), (0, 1)):
        col = s[side]
        _card(c, sl, x, BODY_Y, w, BODY_H)
        _rect(c, sl, x + 0.3, BODY_Y + 0.3, 0.5, 0.05, c.acc(i), name="marker")
        if col.get("heading"):
            _text(c, sl, x + 0.2, BODY_Y + 0.4, w - 0.4, 0.7, [col["heading"]], 18, 22, font=HEAD, what="heading")
        _text(c, sl, x + 0.2, BODY_Y + 1.15, w - 0.4, BODY_H - 1.35, _bul(col["items"]), 14, 18,
              what=f"{side} column")


def _l_compare(c, sl, s):
    hl = s.get("highlight")
    for i, ((x, w), op) in enumerate(zip(_cols(len(s["options"])), s["options"])):
        _card(c, sl, x, BODY_Y, w, BODY_H, hi=(i == hl))
        _rect(c, sl, x, BODY_Y, w, 0.08, c.acc(0) if i == hl else c.rgb("line"), name="marker")
        _text(c, sl, x + 0.2, BODY_Y + 0.25, w - 0.4, 0.7, [op["name"]], 18, 22, font=HEAD, what="option name")
        _text(c, sl, x + 0.2, BODY_Y + 1.0, w - 0.4, BODY_H - 2.1, _bul(op["points"]), 14, 16, what="option points")
        if op.get("verdict"):
            _text(c, sl, x + 0.2, BODY_Y + BODY_H - 1.0, w - 0.4, 0.85, [op["verdict"]], 14, 16, bold=True,
                  color=c.acc(0) if i == hl else "ink", what="verdict")


def _l_kpis(c, sl, s):
    for i, ((x, w), k) in enumerate(zip(_cols(len(s["items"])), s["items"])):
        _card(c, sl, x, BODY_Y + 0.4, w, 3.4)
        _rect(c, sl, x + 0.3, BODY_Y + 0.75, 0.5, 0.05, c.acc(i), name="marker")
        _text(c, sl, x + 0.2, BODY_Y + 0.9, w - 0.4, 1.3, [str(k["value"])], 36, 48, font=HEAD,
              color=c.acc(i), what="kpi value")
        _text(c, sl, x + 0.2, BODY_Y + 2.2, w - 0.4, 0.9, [str(k["label"])], 14, 18, what="kpi label")
        if k.get("delta"):
            _text(c, sl, x + 0.2, BODY_Y + 3.05, w - 0.4, 0.5, [str(k["delta"])], 14, 14, color="muted")


def _l_chart(c, sl, s):
    cd = CategoryChartData()
    cd.categories = [str(x) for x in s["categories"]]
    for se in s["series"]:
        cd.add_series(str(se.get("name", "")), se["values"])
    tw = 3.6 if s.get("takeaway") else 0
    gw = W - 2 * M - (tw + 0.3 if tw else 0)
    gf = sl.shapes.add_chart(CHARTS[s["type"]], Inches(M), Inches(BODY_Y), Inches(gw), Inches(BODY_H), cd)
    ch = gf.chart
    ch.has_title = False  # the slide title carries the message; no auto chart title
    ch.font.name, ch.font.size = BODY, Pt(12)
    ch.font.color.rgb = c.rgb("ink")
    pie = s["type"] == "pie"
    ch.has_legend = pie or len(s["series"]) > 1
    if ch.has_legend:
        ch.legend.position = XL_LEGEND_POSITION.BOTTOM
        ch.legend.include_in_layout = False
        ch.legend.font.size = Pt(12)
    plot = ch.plots[0]
    if pie:
        for i, pt in enumerate(plot.series[0].points):
            pt.format.fill.solid()
            pt.format.fill.fore_color.rgb = c.acc(i)
        plot.has_data_labels = True
        plot.data_labels.font.size = Pt(12)
        if s.get("number_format"):
            plot.data_labels.number_format = s["number_format"]
            plot.data_labels.number_format_is_linked = False
    else:
        for i, se in enumerate(plot.series):
            if s["type"] == "line":
                se.format.line.color.rgb = c.acc(i)
                se.format.line.width = Pt(2.5)
                se.smooth = False
            else:
                se.format.fill.solid()
                se.format.fill.fore_color.rgb = c.acc(i)
        if s["type"] != "line":
            plot.gap_width = 60
        va, ca = ch.value_axis, ch.category_axis
        va.has_major_gridlines = False
        va.has_minor_gridlines = False
        va.format.line.fill.background()
        ca.format.line.color.rgb = c.rgb("line")
        va.tick_labels.font.size = ca.tick_labels.font.size = Pt(12)
        va.tick_labels.font.color.rgb = c.rgb("muted")
        if s.get("number_format"):
            va.tick_labels.number_format = s["number_format"]
            va.tick_labels.number_format_is_linked = False
    if tw:
        x = W - M - tw
        _card(c, sl, x, BODY_Y, tw, BODY_H)
        _rect(c, sl, x + 0.3, BODY_Y + 0.35, 0.5, 0.05, c.acc(0), name="marker")
        _text(c, sl, x + 0.2, BODY_Y + 0.5, tw - 0.4, BODY_H - 0.7, [s["takeaway"]], 14, 20, what="takeaway")


def _l_table(c, sl, s):
    cols, rows = s["columns"], s["rows"]
    rh = min(0.55, BODY_H / (len(rows) + 1))
    gf = sl.shapes.add_table(len(rows) + 1, len(cols), Inches(M), Inches(BODY_Y), Inches(W - 2 * M),
                             Inches(rh * (len(rows) + 1)))
    tb = gf.table
    hl = s.get("highlight_row")
    size = 14 if len(rows) <= 6 else 12
    for r in range(len(rows) + 1):
        tb.rows[r].height = Inches(rh)
        for k in range(len(cols)):
            cell = tb.cell(r, k)
            cell.fill.solid()
            if r == 0:
                cell.fill.fore_color.rgb, col, bold = c.acc(0), RGBColor(0xFF, 0xFF, 0xFF), True
                if c.spec.get("theme") == "ink":
                    col = c.rgb("bg")
                txt = str(cols[k])
            else:
                zebra = (r % 2 == 0)
                cell.fill.fore_color.rgb = c.rgb("card") if zebra else c.rgb("bg")
                col, bold, txt = c.rgb("ink"), (hl == r - 1), str(rows[r - 1][k])
                if hl == r - 1:
                    col = c.acc(0)
            cell.margin_left = cell.margin_right = Inches(0.12)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf = cell.text_frame
            tf.word_wrap = True
            run = tf.paragraphs[0].add_run()
            run.text = txt
            run.font.name, run.font.size, run.font.bold = BODY, Pt(size), bold
            run.font.color.rgb = col


def _l_image(c, sl, s):
    p = safe(s["path"], c.root)
    if not p.is_file():
        raise ValueError(f"slide {c.n} (image): file not found: {s['path']}")
    side = s.get("items")
    bw = (W - 2 * M) * (0.62 if side else 1.0)
    bh = BODY_H - (0.6 if s.get("caption") else 0)
    pic = sl.shapes.add_picture(str(p), Inches(M), Inches(BODY_Y), width=Inches(bw))
    if pic.height > Inches(bh):
        ratio = Inches(bh) / pic.height
        pic.height, pic.width = Inches(bh), int(pic.width * ratio)
    if s.get("caption"):
        _text(c, sl, M - 0.1, BODY_Y + Emu(pic.height).inches + 0.1, bw, 0.5, [s["caption"]], 12, 14,
              color="muted", what="caption")
    if side:
        x = M + bw + 0.3
        _text(c, sl, x, BODY_Y, W - M - x, BODY_H, _bul(side), 14, 18, what="side text")


def _l_timeline(c, sl, s):
    st = s["steps"]
    ly = 3.35
    _rect(c, sl, M, ly - 0.015, W - 2 * M, 0.03, c.rgb("line"), name="marker")
    for i, ((x, w), step) in enumerate(zip(_cols(len(st), gap=0.2), st)):
        cx = x + w / 2
        _rect(c, sl, cx - 0.14, ly - 0.14, 0.28, 0.28, c.acc(0) if i == len(st) - 1 else c.acc(1),
              rounded=True, name="marker")
        _text(c, sl, x, ly - 1.15, w, 0.9, [step["label"]], 16, 20, font=HEAD, align=PP_ALIGN.CENTER,
              anchor=MSO_ANCHOR.BOTTOM, what="step label")
        if step.get("text"):
            _text(c, sl, x, ly + 0.35, w, 2.9, [step["text"]], 14, 16, color="muted", align=PP_ALIGN.CENTER,
                  what="step text")


# ---------- public API ----------

def load_spec(spec_path, root=None) -> tuple[dict, Path]:
    sp = safe(spec_path, root)
    if not sp.is_file():
        raise ValueError(f"spec not found: {spec_path}")
    try:
        spec = json.loads(sp.read_text())
    except json.JSONDecodeError as e:
        raise ValueError(f"spec is not valid JSON: {e}") from None
    validate(spec)
    return spec, sp


def build(spec_path, out_path, root=None) -> dict:
    spec, sp = load_spec(spec_path, root)
    out = safe(out_path, root)
    if out.suffix.lower() != ".pptx":
        raise ValueError("out_path must end in .pptx")
    c = Ctx(spec, root if root is not None else sp.parent)
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(W), Inches(H)
    prs.core_properties.title = spec["title"]
    if spec.get("author"):
        prs.core_properties.author = spec["author"]
    blank = prs.slide_layouts[6]
    for i, s in enumerate(spec["slides"], 1):
        c.n = i
        sl = prs.slides.add_slide(blank)
        bg = sl.background.fill
        bg.solid()
        bg.fore_color.rgb = c.rgb("bg")
        draw(c, sl, s)
        for sh in sl.shapes:
            _no_shadow(sh)
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(out)
    return {"path": str(out), "slides": len(spec["slides"]), "warnings": c.warnings}


def check(path, root=None) -> dict:
    p = safe(path, root)
    issues: list[dict] = []
    def add(n, kind, detail): issues.append({"slide": n, "kind": kind, "detail": detail})
    try:
        with zipfile.ZipFile(p) as z:
            bad = z.testzip()
            if bad:
                add(0, "integrity", f"corrupt zip member {bad}")
            for nm in z.namelist():
                if nm.endswith(".xml") or nm.endswith(".rels"):
                    ElementTree.fromstring(z.read(nm))
        prs = Presentation(str(p))
    except Exception as e:  # noqa: BLE001 - any failure here is an integrity issue
        return {"ok": False, "issues": [{"slide": 0, "kind": "integrity", "detail": str(e)[:200]}]}
    titles: dict[str, int] = {}
    run_plain = 0
    for n, sl in enumerate(prs.slides, 1):
        layout, title, words, visual = None, None, 0, False
        for sh in sl.shapes:
            if sh.shape_type in (MSO_SHAPE_TYPE.PICTURE, MSO_SHAPE_TYPE.CHART, MSO_SHAPE_TYPE.TABLE) \
                    or sh.has_chart or (sh.name in ("card", "marker") and not sh.text_frame.text.strip()
                                        if sh.has_text_frame else False):
                visual = True
            texts = []
            if getattr(sh, "has_table", False) and sh.has_table:
                for row in sh.table.rows:
                    for cell in row.cells:
                        texts.append(cell.text_frame)
            elif sh.has_text_frame:
                texts.append(sh.text_frame)
            for tf in texts:
                for para in tf.paragraphs:
                    for r in para.runs:
                        if r.font.name and r.font.name not in FONTS:
                            add(n, "font", f"font {r.font.name} is not Georgia or Calibri")
                        if r.font.size is not None and r.font.size.pt < MIN_PT:
                            add(n, "font_size", f"{r.font.size.pt:g}pt text is under {MIN_PT}pt")
                if EM in "".join(para.text for para in tf.paragraphs):
                    add(n, "em_dash", f"em dash in '{tf.text[:40]}'")
            if not sh.has_text_frame or not sh.text_frame.text.strip():
                continue
            tf, nm = sh.text_frame, sh.name
            if nm.startswith("title:") or (sl.shapes.title is not None and sh.shape_id == sl.shapes.title.shape_id):
                layout = nm.split(":", 1)[1] if nm.startswith("title:") else "content"
                title = tf.text.strip()
            elif nm not in ("footer", "number", "marker"):
                words += len(tf.text.split())
            sizes = [r.font.size.pt for pa in tf.paragraphs for r in pa.runs if r.font.size is not None]
            size = sizes[0] if sizes else 18
            paras = [(pa.text, ((pa.runs[0].font.size.pt if pa.runs and pa.runs[0].font.size else size) / size))
                     for pa in tf.paragraphs]
            if not fits(paras, size, Emu(sh.width).inches, Emu(sh.height).inches):
                add(n, "overflow", f"text '{tf.text[:40]}' likely overflows its box at {size:g}pt")
        if sl.has_notes_slide and EM in sl.notes_slide.notes_text_frame.text:
            add(n, "em_dash", "em dash in speaker notes")
        content = layout not in NON_CONTENT and layout is not None
        if words > 60:
            add(n, "too_many_words", f"{words} words of body text; aim for 60 or fewer")
        if content and title and len(title.split()) < 4:
            add(n, "weak_title", f"title '{title}' is not an action title (full-sentence takeaway)")
        if title:
            if title.lower() in titles:
                add(n, "duplicate_title", f"same title as slide {titles[title.lower()]}")
            titles.setdefault(title.lower(), n)
        if content and not visual:
            run_plain += 1
            if run_plain == 3:
                add(n, "wall_of_bullets", "3+ consecutive text-only slides; add a chart, table, image or cards")
        else:
            run_plain = 0
    return {"ok": not issues, "issues": issues}


def render(path, root=None, timeout=90, prefix="slide", pngs=True) -> dict:
    """Also used by doc.py (prefix="page"; pngs=False for a PDF-only page count)."""
    p = safe(path, root)
    if not p.is_file():
        raise ValueError(f"not found: {path}")
    base = Path(root).resolve() if root is not None else p.parent
    outdir = base / ".luma" / "render" / p.stem
    outdir.mkdir(parents=True, exist_ok=True)
    soffice = shutil.which("soffice") or ("/opt/homebrew/bin/soffice" if Path("/opt/homebrew/bin/soffice").exists()
                                          else None)
    if not soffice:
        raise ValueError("LibreOffice (soffice) is not installed; cannot render")
    for old in outdir.glob("*.png"):
        old.unlink()
    profile = (outdir.parent / ".lo-profile").as_uri()  # separate profile: never collides with a running soffice
    try:
        subprocess.run([soffice, f"-env:UserInstallation={profile}", "--headless", "--convert-to", "pdf",
                        "--outdir", str(outdir), str(p)], capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise ValueError(f"soffice timed out after {timeout}s") from None
    pdf = outdir / f"{p.stem}.pdf"
    if not pdf.exists():
        raise ValueError("soffice produced no PDF")
    if not pngs:
        return {"pdf": str(pdf), "pngs": []}
    tool = shutil.which("pdftoppm") or ("/opt/homebrew/bin/pdftoppm" if Path("/opt/homebrew/bin/pdftoppm").exists()
                                        else None)
    if tool:
        try:
            subprocess.run([tool, "-png", "-r", "80", str(pdf), str(outdir / prefix)], capture_output=True,
                           timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            raise ValueError(f"pdftoppm timed out after {timeout}s") from None
        return {"pdf": str(pdf), "pngs": sorted(str(x) for x in outdir.glob(f"{prefix}*.png"))}
    try:
        import fitz  # type: ignore  # PyMuPDF, only if already installed
    except ImportError:
        return {"pdf": str(pdf), "pngs": [], "note": "no pdftoppm or PyMuPDF; open the PDF instead"}
    pngs = []
    with fitz.open(pdf) as doc:
        for i, page in enumerate(doc, 1):
            f = outdir / f"{prefix}-{i:02d}.png"
            page.get_pixmap(dpi=80).save(f)
            pngs.append(str(f))
    return {"pdf": str(pdf), "pngs": pngs}


# ---------- import ----------

_CHART_BACK = {v: k for k, v in CHARTS.items()}


def _max_pt(sh):
    sizes = [r.font.size.pt for p in sh.text_frame.paragraphs for r in p.runs if r.font.size]
    return max(sizes) if sizes else (28 if sh.is_placeholder else 14)


def deck_import(path, root=None) -> dict:
    """Lossy .pptx -> deck spec next to the file, so the model can edit JSON and rebuild with deck_build."""
    p = safe(path, root)
    if not p.is_file() or p.suffix.lower() != ".pptx":
        raise ValueError(f"not a .pptx: {path}")
    base = Path(root).resolve() if root is not None else p.parent
    prs = Presentation(str(p))
    imgdir = base / ".luma" / "import" / p.stem
    slides, dropped = [], []
    for n, sl in enumerate(prs.slides, 1):
        shapes = list(sl.shapes)
        # min: text boxes in the bottom strip are treated as footer/page number and skipped
        texts = [s for s in shapes if s.has_text_frame and s.text_frame.text.strip()
                 and (s.top or 0) < prs.slide_height - Inches(0.75)]
        title_sh = sl.shapes.title if sl.shapes.title is not None and sl.shapes.title.text.strip() else None
        if title_sh is None and texts:
            # min: topmost of the text frames at >=20 pt (else the largest); kpi values can win on odd layouts
            big = [s for s in texts if _max_pt(s) >= 20] or [max(texts, key=_max_pt)]
            title_sh = min(big, key=lambda s: (s.top or 0, -_max_pt(s)))
        title = title_sh.text_frame.text.strip().replace("\n", " ") if title_sh is not None else f"Slide {n}"
        body = [s for s in texts if s is not title_sh]
        lines = [pp.text.strip() for s in sorted(body, key=lambda s: (s.top or 0, s.left or 0))
                 for pp in s.text_frame.paragraphs if pp.text.strip()]
        charts = [s for s in shapes if getattr(s, "has_chart", False) and s.has_chart]
        tables = [s for s in shapes if getattr(s, "has_table", False) and s.has_table]
        pics = [s for s in shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE]
        if any(s.shape_type == MSO_SHAPE_TYPE.GROUP for s in shapes):
            dropped.append(f"slide {n}: grouped shapes")
        s: dict = {"title": title}
        if charts:
            ch = charts[0].chart
            typ = _CHART_BACK.get(ch.chart_type)
            if typ is None:
                typ = "column"
                dropped.append(f"slide {n}: chart type {ch.chart_type} shown as column")
            plot = ch.plots[0]
            s.update(layout="chart", type=typ, categories=[str(c) for c in plot.categories],
                     series=[{"name": se.name or "", "values": [v if v is not None else 0 for v in se.values]}
                             for se in plot.series])
            if typ == "pie":
                s["series"] = s["series"][:1]
            if lines:
                s["takeaway"] = " ".join(lines)
        elif tables:
            rows = [[c.text.strip() for c in r.cells] for r in tables[0].table.rows]
            if len(rows) >= 2:
                s.update(layout="table", columns=rows[0], rows=rows[1:])
            else:
                s.update(layout="section")
        elif pics:
            imgdir.mkdir(parents=True, exist_ok=True)
            img = pics[0].image
            f = imgdir / f"slide-{n}.{img.ext}"
            f.write_bytes(img.blob)
            s.update(layout="image", path=str(f.relative_to(base)))
            if lines:
                s["caption"] = lines[0]
            if len(pics) > 1:
                dropped.append(f"slide {n}: {len(pics) - 1} extra picture(s)")
        elif lines:
            s.update(layout="bullets", items=lines[:5])
            if len(lines) > 5:
                dropped.append(f"slide {n}: {len(lines) - 5} extra text line(s)")
        else:
            s.update(layout="title" if n == 1 else "section")
        if len(charts) + len(tables) > 1:
            dropped.append(f"slide {n}: extra charts/tables")
        if sl.has_notes_slide and sl.notes_slide.notes_text_frame.text.strip():
            s["notes"] = sl.notes_slide.notes_text_frame.text.strip()
        slides.append(s)
    spec = {"title": prs.core_properties.title or p.stem, "theme": "warm", "slides": slides}
    if prs.core_properties.author:
        spec["author"] = prs.core_properties.author
    validate(spec)
    out = p.with_name(f"{p.stem}.deck.json")
    out.write_text(json.dumps(spec, indent=1, ensure_ascii=False))
    lay = {}
    for s in slides:
        lay[s["layout"]] = lay.get(s["layout"], 0) + 1
    return {"path": str(out), "slides": len(slides), "layouts": lay, "dropped": dropped}
