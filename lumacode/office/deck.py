"""JSON spec -> conservative 16:9 PowerPoint deck (python-pptx), plus a lint check and a soffice render.

Only rectangles, rounded rectangles, text boxes, straight lines, native tables/charts and pictures:
PowerPoint repair loops came from fancier shapes. Fonts: Georgia (headlines), Calibri (body)."""
from __future__ import annotations

import json
import math
import re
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
           "image", "timeline", "quote", "closing", "summary", "scorecard")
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


def pick_row(hl, names, where="spec", key="highlight_row"):
    """1-based int or leading text (case-insensitive) -> 0-based index, or None. Raises ValueError."""
    if hl is None:
        return None
    if isinstance(hl, str):
        t = hl.strip().lower()
        for i, n in enumerate(names):
            if t and str(n).strip().lower().startswith(t):
                return i
        _need(False, where, f"{key} '{hl}' matches no row or option")
    _need(isinstance(hl, int) and not isinstance(hl, bool) and 1 <= hl <= len(names), where,
          f"{key} out of range: count from 1 to {len(names)}")
    return hl - 1


_NUM = re.compile(r"^[\s$€£₹%+\-.,:/0-9xX()kKmMbB]*$")


def col_shares(cols, rows, floor=0.12, chars=80):
    """Column width shares proportional to the longest text; numeric-looking columns kept narrow.
    Each column also gets room for its longest word (about `chars` characters span the table)."""
    out, fls = [], []
    for k in range(len(cols)):
        vals = [str(r[k]) for r in rows]
        L = max([len(str(cols[k]))] + [len(v) for v in vals] + [4])
        if all(_NUM.match(v) for v in vals):
            L = min(L, max(len(str(cols[k])), 6), 10)
        out.append(L)
        word = max(len(w) for v in [str(cols[k])] + vals for w in (v.split() or [""]))
        fls.append(max(floor, (word + 3) / chars))
    sh = [l / sum(out) for l in out]
    if sum(fls) > 1:
        fls = [f / sum(fls) for f in fls]
    for _ in range(6):
        low = [x <= f for x, f in zip(sh, fls)]
        free = 1 - sum(f for f, lo in zip(fls, low) if lo)
        rest = sum(x for x, lo in zip(sh, low) if not lo) or 1
        sh = [f if lo else x * free / rest for x, f, lo in zip(sh, fls, low)]
    return sh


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
            pick_row(s.get("highlight"), [op["name"] for op in o], where, "highlight")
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
            pick_row(s.get("highlight_row"), [r[0] for r in rows], where)
        elif lay == "image":
            txt("path")
        elif lay == "timeline":
            st = s.get("steps")
            _need(isinstance(st, list) and 3 <= len(st) <= 6, where, "'steps' needs 3-6 {label, text}")
            for k in st:
                _need(isinstance(k, dict) and isinstance(k.get("label"), str), where, "each step needs a 'label'")
        elif lay == "summary":
            rs = s.get("reasons")
            _need(isinstance(rs, list) and 2 <= len(rs) <= 4, where, "'reasons' needs 2-4 {head, text}")
            for k in rs:
                _need(isinstance(k, dict) and isinstance(k.get("head"), str), where, "each reason needs a 'head'")
            txt("ask", req=False)
        elif lay == "scorecard":
            cols, rows = s.get("columns"), s.get("rows")
            _need(isinstance(cols, list) and 3 <= len(cols) <= 4, where,
                  "'columns' needs [metric, 2-3 value columns]")
            _need(isinstance(rows, list) and 1 <= len(rows) <= 7, where, "'rows' needs 1-7 rows")
            for j, r in enumerate(rows, 1):
                _need(isinstance(r, list) and len(cols) <= len(r) <= len(cols) + 2, where,
                      f"row {j} needs [metric, {len(cols) - 1} values, change?, 'good'|'bad'?]")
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
            paras = [(p[0], p[1]) for p in _bul(s["items"])]
            size, th = _fit(paras, 10.7, 3.4, 14, 22)
            ch = th + 0.5
            y = _vc(ch, 2.45, 5.9)
            _card(c, sl, 1.0, y, 11.3, ch)
            _rect(c, sl, 1.0, y, 0.08, ch, c.acc(1), name="marker")
            _text(c, sl, 1.3, y + 0.2, 10.7, th + 0.05, _bul(s["items"]), 14, size, what="next steps")
        if s.get("contact"):
            _text(c, sl, 1.0, 6.0, 11.3, 0.6, [s["contact"]], 14, 16, color="muted")
    else:
        _title(c, sl, s, lay)
        globals()[f"_l_{lay}"](c, sl, s)
    _footer(c, sl, s, content)
    if s.get("notes"):
        sl.notes_slide.notes_text_frame.text = s["notes"]


def _h(paras, size, w):
    """Estimated height (in) of paras [(text, scale)] at size in a box w wide, incl. frame margins."""
    norm = [(p, 1.0) if isinstance(p, str) else (p[0], p[1]) for p in paras]
    need = sum(max(1, math.ceil(len(t) / max(1, int((w - 0.2) * 72 / (size * sc * 0.52))))) * size * sc * 1.2
               for t, sc in norm)
    return need / 72 + 0.12 * len(norm) + 0.1


def _fit(paras, w, h, lo, hi):
    """Largest size in lo..hi whose estimated height fits h; returns (size, height)."""
    norm = [(p, 1.0) if isinstance(p, str) else (p[0], p[1]) for p in paras]
    for s in range(hi, lo - 1, -1):
        if _h(norm, s, w) <= h:
            return s, _h(norm, s, w)
    return lo, _h(norm, lo, w)


def _vc(h, top=None, bottom=None):
    """y that centers a block of height h between top and bottom (default: the body area)."""
    top = BODY_Y if top is None else top
    bottom = BODY_Y + BODY_H if bottom is None else bottom
    return top + max(0.0, (bottom - top - h) / 2)


def _l_bullets(c, sl, s):
    _text(c, sl, M, BODY_Y, W - 2 * M, BODY_H, _bul(s["items"]), 14, 24, anchor=MSO_ANCHOR.MIDDLE,
          what="bullet list")


def _l_two_col(c, sl, s):
    cols = _cols(2)
    w = cols[0][1]
    bh = {}
    for side in ("left", "right"):
        bh[side] = _fit([(p[0], p[1]) for p in _bul(s[side]["items"])], w - 0.4, BODY_H - 1.5, 14, 20)
    size = min(bh["left"][0], bh["right"][0])
    th = max(_h([(p[0], p[1]) for p in _bul(s[sd]["items"])], size, w - 0.4) for sd in ("left", "right"))
    ch = min(BODY_H, max(2.6, th + 1.45))
    y = _vc(ch)
    for (x, w), side, i in zip(cols, ("left", "right"), (0, 1)):
        col = s[side]
        _card(c, sl, x, y, w, ch)
        _rect(c, sl, x + 0.3, y + 0.3, 0.5, 0.05, c.acc(i), name="marker")
        if col.get("heading"):
            _text(c, sl, x + 0.2, y + 0.4, w - 0.4, 0.7, [col["heading"]], 18, 24, font=HEAD, what="heading")
        _text(c, sl, x + 0.2, y + 1.15, w - 0.4, ch - 1.3, _bul(col["items"]), 14, size, what=f"{side} column")


def _l_compare(c, sl, s):
    ops = s["options"]
    hl = pick_row(s.get("highlight"), [op["name"] for op in ops], key="highlight")
    cols = _cols(len(ops))
    w = cols[0][1]
    size = min(_fit([(p[0], p[1]) for p in _bul(op["points"])], w - 0.4, BODY_H - 2.0, 14, 20)[0] for op in ops)
    ph = max(_h([(p[0], p[1]) for p in _bul(op["points"])], size, w - 0.4) for op in ops)
    nh = max(_fit([op["name"]], w - 0.4, 1.0, 18, 24)[1] for op in ops)
    vh = 0.7 if any(op.get("verdict") for op in ops) else 0
    ch = min(BODY_H, nh + ph + vh + 0.55)
    y = _vc(ch)
    for i, ((x, w), op) in enumerate(zip(cols, ops)):
        _card(c, sl, x, y, w, ch, hi=(i == hl))
        _rect(c, sl, x, y, w, 0.08, c.acc(0) if i == hl else c.rgb("line"), name="marker")
        _text(c, sl, x + 0.2, y + 0.25, w - 0.4, nh, [op["name"]], 18, 24, font=HEAD, what="option name")
        _text(c, sl, x + 0.2, y + 0.25 + nh, w - 0.4, ph + 0.05, _bul(op["points"]), 14, size,
              what="option points")
        if op.get("verdict"):
            _text(c, sl, x + 0.2, y + ch - 0.75, w - 0.4, 0.6, [op["verdict"]], 16, 18, bold=True,
                  color=c.acc(0) if i == hl else "ink", what="verdict")


def _l_kpis(c, sl, s):
    items = s["items"]
    delta = any(k.get("delta") for k in items)
    ch = 3.7 if delta else 3.25
    y = _vc(ch)
    for i, ((x, w), k) in enumerate(zip(_cols(len(items)), items)):
        _card(c, sl, x, y, w, ch)
        _rect(c, sl, x + 0.3, y + 0.35, 0.5, 0.05, c.acc(i), name="marker")
        _text(c, sl, x + 0.2, y + 0.5, w - 0.4, 1.35, [str(k["value"])], 32, 54, font=HEAD,
              color=c.acc(i), anchor=MSO_ANCHOR.MIDDLE, what="kpi value")
        _text(c, sl, x + 0.2, y + 1.9, w - 0.4, 1.25, [str(k["label"])], 14, 20, what="kpi label")
        if k.get("delta"):
            _text(c, sl, x + 0.2, y + 3.15, w - 0.4, 0.45, [str(k["delta"])], 14, 16, color="muted")


def _l_chart(c, sl, s):
    from pptx.enum.chart import XL_AXIS_CROSSES, XL_LABEL_POSITION
    cd = CategoryChartData()
    cd.categories = [str(x) for x in s["categories"]]
    for se in s["series"]:
        cd.add_series(str(se.get("name", "")), se["values"])
    tw = 3.6 if s.get("takeaway") else 0
    gw = W - 2 * M - (tw + 0.3 if tw else 0)
    gf = sl.shapes.add_chart(CHARTS[s["type"]], Inches(M), Inches(BODY_Y), Inches(gw), Inches(BODY_H), cd)
    ch = gf.chart
    ch.has_title = False  # the slide title carries the message; no auto chart title
    ch.font.name, ch.font.size = BODY, Pt(14)
    ch.font.color.rgb = c.rgb("ink")
    pie = s["type"] == "pie"
    ch.has_legend = (not pie) and len(s["series"]) > 1
    if ch.has_legend:
        ch.legend.position = XL_LEGEND_POSITION.BOTTOM
        ch.legend.include_in_layout = False
        ch.legend.font.size = Pt(14)
    plot = ch.plots[0]
    nf = s.get("number_format")
    if pie:
        for i, pt in enumerate(plot.series[0].points):
            pt.format.fill.solid()
            pt.format.fill.fore_color.rgb = c.acc(i)
        plot.has_data_labels = True
        dl = plot.data_labels
        dl.font.size = Pt(14)
        dl.show_category_name, dl.show_percentage, dl.show_value = True, True, False
        dl.number_format, dl.number_format_is_linked = "0%", False
        dl.position = XL_LABEL_POSITION.BEST_FIT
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
        va.tick_labels.font.size = ca.tick_labels.font.size = Pt(14)
        va.tick_labels.font.color.rgb = c.rgb("muted")
        if nf:
            va.tick_labels.number_format = nf
            va.tick_labels.number_format_is_linked = False
        if s["type"] == "bar":  # first category on top, value axis stays at the bottom
            ca.reverse_order = True
            ca.crosses = XL_AXIS_CROSSES.MAXIMUM
        if s.get("labels", True):
            plot.has_data_labels = True
            dl = plot.data_labels
            dl.font.size = Pt(14)
            dl.font.color.rgb = c.rgb("ink")
            dl.show_value = True
            if nf:
                dl.number_format, dl.number_format_is_linked = nf, False
            dl.position = {"line": XL_LABEL_POSITION.ABOVE, "stacked": XL_LABEL_POSITION.CENTER}.get(
                s["type"], XL_LABEL_POSITION.OUTSIDE_END)
            va.visible = False
    if tw:
        size, th = _fit([s["takeaway"]], tw - 0.4, BODY_H - 0.9, 18, 24)
        ch_h = min(BODY_H, th + 0.75)
        x, y = W - M - tw, _vc(ch_h)
        _card(c, sl, x, y, tw, ch_h)
        _rect(c, sl, x + 0.3, y + 0.3, 0.5, 0.05, c.acc(0), name="marker")
        _text(c, sl, x + 0.2, y + 0.5, tw - 0.4, th + 0.05, [s["takeaway"]], 18, size, font=HEAD,
              what="takeaway")


def _l_table(c, sl, s):
    cols, rows = s["columns"], s["rows"]
    n = len(rows) + 1
    size = 16 if len(rows) <= 4 else 14 if len(rows) <= 6 else 12
    cw = (W - 2 * M) / len(cols)
    longest = max(len(str(v)) for r in [cols] + rows for v in r)
    est = _h([("x" * longest, 1.0)], size, cw - 0.04) + 0.15
    rh = min(BODY_H / n, max(0.75, est))
    y = _vc(rh * n)
    gf = sl.shapes.add_table(n, len(cols), Inches(M), Inches(y), Inches(W - 2 * M), Inches(rh * n))
    tb = gf.table
    hl = pick_row(s.get("highlight_row"), [r[0] for r in rows])
    for k, sh in enumerate(col_shares(cols, rows)):
        tb.columns[k].width = Inches((W - 2 * M) * sh)
    for r in range(n):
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
            cell.margin_left = cell.margin_right = Inches(0.15)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf = cell.text_frame
            tf.word_wrap = True
            run = tf.paragraphs[0].add_run()
            run.text = txt
            run.font.name, run.font.size, run.font.bold = BODY, Pt(size), bold
            run.font.color.rgb = col


def _l_summary(c, sl, s):
    rs = s["reasons"]
    ask_h = 0
    if s.get("ask"):
        ask_h = 0.75
        _rect(c, sl, M, BODY_Y + 0.08, 0.06, 0.5, c.acc(0), name="marker")
        _text(c, sl, M + 0.15, BODY_Y, W - 2 * M - 0.15, 0.66, [s["ask"]], 16, 22, bold=True,
              color=c.acc(0), anchor=MSO_ANCHOR.MIDDLE, what="ask")
    cols = _cols(len(rs))
    w = cols[0][1]
    top = BODY_Y + ask_h
    size = min(_fit([str(r.get("text", ""))], w - 0.5, 2.6, 14, 18)[0] for r in rs)
    hh = max(_fit([r["head"]], w - 0.5, 1.2, 18, 20)[1] for r in rs)
    tth = max(_h([str(r.get("text", ""))], size, w - 0.5) for r in rs)
    ch = min(BODY_Y + BODY_H - top, 1.15 + hh + tth + 0.25)
    y = _vc(ch, top)
    for i, ((x, w), r) in enumerate(zip(cols, rs)):
        _card(c, sl, x, y, w, ch)
        _rect(c, sl, x + 0.3, y + 0.3, 0.6, 0.6, c.acc(i), rounded=True, name="marker")
        _text(c, sl, x + 0.3, y + 0.3, 0.6, 0.6, [str(i + 1)], 20, 20, font=HEAD, bold=True,
              color=c.rgb("card"), align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, name="number")
        _text(c, sl, x + 0.2, y + 1.05, w - 0.4, hh, [r["head"]], 18, 20, font=HEAD, bold=True,
              what="reason head")
        if r.get("text"):
            _text(c, sl, x + 0.2, y + 1.05 + hh, w - 0.4, tth + 0.05, [r["text"]], 14, size, color="muted",
                  what="reason text")


def _l_scorecard(c, sl, s):
    cols, rows = s["columns"], s["rows"]
    nv = len(cols) - 1
    has_chg = any(len(r) > nv + 1 and str(r[nv + 1]).strip() for r in rows)
    hc = s.get("highlight_col")
    tw = W - 2 * M
    mw = tw * (0.40 if has_chg else 0.48)
    vw = (tw - mw) / (nv + (1 if has_chg else 0))
    hdr = 0.55
    rh = min(1.0, (BODY_H - hdr) / len(rows))
    y0 = _vc(hdr + rh * len(rows))
    heads = [str(h) for h in cols] + (["Change"] if has_chg and len(cols) == nv + 1 else [])
    if s.get("change_label") and has_chg:
        heads[-1] = s["change_label"]
    xs = [M] + [M + mw + j * vw for j in range(len(heads) - 1)]
    ws = [mw] + [vw] * (len(heads) - 1)
    if isinstance(hc, int) and 1 <= hc <= nv:
        _rect(c, sl, xs[hc], y0, ws[hc], hdr + rh * len(rows), c.rgb("card"), c.rgb("line"), name="card")
    for j, (x, w, t) in enumerate(zip(xs, ws, heads)):
        _text(c, sl, x, y0, w, hdr, [t], 14, 16, bold=True, color=c.acc(0) if j == hc else "muted",
              align=PP_ALIGN.LEFT if j == 0 else PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, name="body",
              what="scorecard header")
    _rect(c, sl, M, y0 + hdr - 0.02, tw, 0.03, c.rgb("ink"), name="marker")
    for i, r in enumerate(rows):
        y = y0 + hdr + i * rh
        if i:
            _rect(c, sl, M, y - 0.005, tw, 0.01, c.rgb("line"), name="marker")
        _text(c, sl, xs[0], y, ws[0], rh, [str(r[0])], 14, 18, anchor=MSO_ANCHOR.MIDDLE, what="metric")
        for j in range(1, nv + 1):
            _text(c, sl, xs[j], y, ws[j], rh, [str(r[j])], 16, 22, font=HEAD, bold=(j == hc),
                  color=c.acc(0) if j == hc else "ink", align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE,
                  what="scorecard value")
        if has_chg and len(r) > nv + 1 and str(r[nv + 1]).strip():
            bad = len(r) > nv + 2 and str(r[nv + 2]).lower() == "bad"
            good_c = c.acc(1) if c.spec.get("theme", "warm") != "mono" else c.acc(0)
            bad_c = c.acc(3) if c.spec.get("theme") == "mono" else c.acc(0)
            _text(c, sl, xs[-1], y, ws[-1], rh, [str(r[nv + 1])], 16, 22, bold=True, color=bad_c if bad else good_c,
                  align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, what="change")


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
    w0 = _cols(len(st), gap=0.2)[0][1]
    tsz, th = min((_fit([str(k.get("text", ""))], w0, 2.6, 14, 18) for k in st), key=lambda t: t[0])
    th = max(_h([str(k.get("text", ""))], tsz, w0) for k in st)
    ly = _vc(1.5 + th) + 1.15
    _rect(c, sl, M, ly - 0.015, W - 2 * M, 0.03, c.rgb("line"), name="marker")
    for i, ((x, w), step) in enumerate(zip(_cols(len(st), gap=0.2), st)):
        cx = x + w / 2
        _rect(c, sl, cx - 0.14, ly - 0.14, 0.28, 0.28, c.acc(0) if i == len(st) - 1 else c.acc(1),
              rounded=True, name="marker")
        _text(c, sl, x, ly - 1.15, w, 0.9, [step["label"]], 16, 20, font=HEAD, align=PP_ALIGN.CENTER,
              anchor=MSO_ANCHOR.BOTTOM, what="step label")
        if step.get("text"):
            _text(c, sl, x, ly + 0.35, w, th + 0.05, [step["text"]], 14, tsz, color="muted", align=PP_ALIGN.CENTER,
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
    prs.core_properties.comments = "lumacode"  # check() enforces house fonts only on our own decks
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


# ---------- effective font sizes (placeholder inheritance) ----------

_TITLE_TYPES = ("TITLE", "CENTER_TITLE")


def _lvl_sz(el, level):
    """Size in pt from an lstStyle-like element at a 0-based level, or None."""
    if el is None:
        return None
    from pptx.oxml.ns import qn
    lp = el.find(qn(f"a:lvl{level + 1}pPr"))
    d = lp.find(qn("a:defRPr")) if lp is not None else None
    if d is not None and d.get("sz"):
        return int(d.get("sz")) / 100
    return None


def _ph_type(sh):
    try:
        return sh.placeholder_format.type.name if sh.is_placeholder else None
    except Exception:  # noqa: BLE001
        return None


def _shape_lst(sh):
    from pptx.oxml.ns import qn
    tb = sh._element.find(".//" + qn("p:txBody"))
    return tb.find(qn("a:lstStyle")) if tb is not None else None


def _match_ph(container, idx, typ):
    phs = list(container.placeholders)
    for ph in phs:
        if idx is not None and ph.placeholder_format.idx == idx:
            return ph
    want = ("TITLE",) if typ in _TITLE_TYPES else (typ,)
    for ph in phs:
        if _ph_type(ph) in want or (typ in _TITLE_TYPES and _ph_type(ph) in _TITLE_TYPES):
            return ph
    if typ == "OBJECT" or typ == "BODY":
        for ph in phs:
            if _ph_type(ph) in ("BODY", "OBJECT"):
                return ph
    return None


def effective_font_size(shape, paragraph, run=None, cache=None) -> float:
    """The font size (pt) PowerPoint actually uses for a run, following placeholder inheritance."""
    from pptx.oxml.ns import qn
    if run is not None and run.font.size is not None:
        return run.font.size.pt
    pPr = paragraph._p.find(qn("a:pPr"))
    d = pPr.find(qn("a:defRPr")) if pPr is not None else None
    if d is not None and d.get("sz"):
        return int(d.get("sz")) / 100
    end = paragraph._p.find(qn("a:endParaRPr"))
    if run is None and not paragraph.runs and end is not None and end.get("sz"):
        return int(end.get("sz")) / 100
    lvl = paragraph.level or 0
    v = _lvl_sz(_shape_lst(shape), lvl)
    if v is not None:
        return v
    cache = {} if cache is None else cache
    typ = _ph_type(shape)
    idx = shape.placeholder_format.idx if typ else None
    slide = shape.part.slide if hasattr(shape.part, "slide") else None
    key = (id(shape.part), idx, typ, lvl)
    if key in cache:
        return cache[key]
    out = None
    layout = getattr(slide, "slide_layout", None) if slide is not None else None
    master = layout.slide_master if layout is not None else None
    if typ and layout is not None:
        for cont in (layout, master):
            ph = _match_ph(cont, idx if cont is layout else None, typ)
            out = _lvl_sz(_shape_lst(ph), lvl) if ph is not None else None
            if out is not None:
                break
    if out is None and master is not None:
        tx = master._element.find(qn("p:txStyles"))
        if tx is not None:
            nm = "p:titleStyle" if typ in _TITLE_TYPES else "p:bodyStyle" if typ else "p:otherStyle"
            out = _lvl_sz(tx.find(qn(nm)), lvl)
    cache[key] = out if out is not None else 18.0
    return cache[key]


def _frame_items(sh, cache):
    """[(text, size_pt)] per paragraph at the effective size of its first run."""
    return [(pa.text, effective_font_size(sh, pa, pa.runs[0] if pa.runs else None, cache))
            for pa in sh.text_frame.paragraphs]


def _need_in(items, w_in):
    pt = sum(max(1, math.ceil(len(t) / max(1, int((w_in - 0.2) * 72 / (s * 0.52))))) * s * 1.2 for t, s in items)
    return pt / 72 + 0.1


def _fit_shape(sh, cache, out, n):
    """Shrink a text frame's runs in 2pt steps until the estimate fits; record it in out."""
    from pptx.oxml.ns import qn
    from pptx.util import Pt
    if sh is None or not sh.has_text_frame or not sh.text_frame.text.strip() or not sh.width or not sh.height:
        return
    floor = 24 if _ph_type(sh) in _TITLE_TYPES else 14
    items = _frame_items(sh, cache)
    w, h = Emu(sh.width).inches, Emu(sh.height).inches
    top = max(s for _, s in items)
    if _need_in(items, w) <= h:
        return
    to = top
    while to > floor:
        to = max(floor, to - 2)
        if _need_in([(t, min(s, to)) for t, s in items], w) <= h:
            break
    for pa in sh.text_frame.paragraphs:
        for r in pa.runs:
            r.font.size = Pt(min(effective_font_size(sh, pa, r, cache), to))
    bp = sh.text_frame._txBody.find(qn("a:bodyPr"))
    if bp is not None:
        for tag in ("a:spAutoFit", "a:noAutofit", "a:normAutofit"):
            for e in bp.findall(qn(tag)):
                bp.remove(e)
        from lxml import etree
        el = etree.SubElement(bp, qn("a:normAutofit"))
        bp.remove(el)
        warp = bp.find(qn("a:prstTxWarp"))
        (warp.addnext(el) if warp is not None else bp.insert(0, el))
    out.append({"slide": n, "shape": sh.name, "from": top, "to": to})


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
    ours = (prs.core_properties.comments or "").strip() == "lumacode"
    for n, sl in enumerate(prs.slides, 1):
        layout, title, words, visual = None, None, 0, False
        cache: dict = {}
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
                        if ours and r.font.name and r.font.name not in FONTS:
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
            items = _frame_items(sh, cache)
            size = max(sz for _, sz in items)
            w_in, h_in = Emu(sh.width or 0).inches, Emu(sh.height or 0).inches
            need = _need_in(items, w_in)
            if w_in and need > h_in:
                add(n, "overflow", f"text '{tf.text[:40]}' likely overflows its box at {size:g}pt")
                bottom = (sh.top or 0) + Emu(int((need - 0.1) * 914400))
                for o in sl.shapes:
                    if o is sh or not o.has_text_frame or not o.text_frame.text.strip() or o.top is None:
                        continue
                    if o.top > (sh.top or 0) and bottom > o.top and (sh.top or 0) + (sh.height or 0) <= o.top + Emu(45720) \
                            and o.left < (sh.left or 0) + (sh.width or 0) and (sh.left or 0) < o.left + o.width:
                        add(n, "collision", f"text '{tf.text[:40]}' runs into '{o.text_frame.text[:30]}' below it")
        if sl.has_notes_slide and EM in sl.notes_slide.notes_text_frame.text:
            add(n, "em_dash", "em dash in speaker notes")
        for sh in sl.shapes:
            if getattr(sh, "has_chart", False) and sh.has_chart:
                why = _mixed(sh.chart)
                if why:
                    add(n, "mixed_units", f"chart {why}; never mix units on one chart: use kpis with deltas "
                        "or the 'scorecard' layout")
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


_UNITS = {"day": "days", "days": "days", "%": "%", "percent": "%", "nps": "NPS", "call": "calls",
          "calls": "calls", "hour": "hours", "hours": "hours", "pts": "points", "points": "points",
          "tickets": "tickets", "customers": "customers", "arr": "money", "$": "money", "eur": "money",
          "usd": "money", "revenue": "money", "cost": "money"}


def _mixed(chart) -> str:
    """Why a chart compares metrics in different units, or '' if it looks fine."""
    import re
    try:
        if chart.chart_type == XL_CHART_TYPE.PIE:
            return ""
        plot = chart.plots[0]
        cats = [str(x) for x in plot.categories]
        units = set()
        for cat in cats:
            toks = re.findall(r"[a-z]+|%|\$", cat.lower())
            found = {_UNITS[t] for t in toks if t in _UNITS}
            if "NPS" in found:  # "Day-30 NPS" is an NPS score, not days
                found = {"NPS"}
            units |= found
        if len(units) >= 2:
            return f"compares categories in different units ({', '.join(sorted(units))})"
        for se in plot.series:
            vals = [abs(v) for v in se.values if v]
            if len(vals) >= 2 and max(vals) / min(vals) > 50:
                return f"series '{se.name}' spans {max(vals) / min(vals):.0f}x between categories"
    except Exception:  # noqa: BLE001 - a lint, never fatal
        return ""
    return ""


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
        body = [s for s in texts if s is not title_sh and _norm(s.text_frame.text) != _norm(title)]
        lines = [pp.text.strip() for s in sorted(body, key=lambda s: (s.top or 0, s.left or 0))
                 for pp in s.text_frame.paragraphs if pp.text.strip() and _norm(pp.text) != _norm(title)]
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
    sw, sh_ = Emu(prs.slide_width).inches, Emu(prs.slide_height).inches
    return {"path": str(out), "slides": len(slides), "layouts": lay, "dropped": dropped, "template": "own",
            "slide_sizes": {"width_in": round(sw, 3), "height_in": round(sh_, 3)},
            "summary": "Read-only snapshot of the deck's text. To change this deck and keep its design, use "
                       "deck_edit; deck_build would restyle it."}


# ---------- in-place edit of an existing deck (keeps the owner's template) ----------

def _norm(t) -> str:
    return " ".join(str(t or "").split()).casefold()


EDIT_OPS = ("set_title", "replace_text", "set_bullets", "chart", "add_slide", "delete_slide", "move_slide", "notes")
_LAYOUT_NAMES = {"title_and_content": ("title and content", "content"), "title_only": ("title only",),
                 "section": ("section",), "blank": ("blank",)}


def _validate_ops(ops, count):
    if not isinstance(ops, list) or not ops:
        raise ValueError("ops must be a non-empty list")
    def slide_ok(i, o, key="slide", allow_all=False, allow_zero=False):
        v = o.get(key)
        if allow_all and v == "all":
            return
        lo = 0 if allow_zero else 1
        if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= count:
            raise ValueError(f"op {i} ({o.get('op')}): {key} must be a slide number {lo}..{count}, got {v!r}")
    for i, o in enumerate(ops, 1):
        if not isinstance(o, dict) or o.get("op") not in EDIT_OPS:
            raise ValueError(f"op {i}: op must be one of {', '.join(EDIT_OPS)}")
        k = o["op"]
        def text(key, empty_ok=False):
            if not isinstance(o.get(key), str) or (not empty_ok and not o[key].strip()):
                raise ValueError(f"op {i} ({k}): {key} must be a non-empty string")
        if k == "replace_text":
            slide_ok(i, o, allow_all=True); text("find"); text("replace", empty_ok=True)
        elif k == "add_slide":
            slide_ok(i, o, "after", allow_zero=True); text("title")
            if o.get("layout", "title_and_content") not in _LAYOUT_NAMES:
                raise ValueError(f"op {i} (add_slide): layout must be one of {', '.join(_LAYOUT_NAMES)}")
        else:
            slide_ok(i, o)
        if k in ("set_title", "notes"):
            text("text")
        if k == "move_slide":
            v = o.get("to")
            if not isinstance(v, int) or isinstance(v, bool) or v < 1:
                raise ValueError(f"op {i} (move_slide): to must be a slide position from 1")
        if k in ("set_bullets",) or (k == "add_slide" and "items" in o):
            it = o.get("items")
            if not isinstance(it, list) or not it or not all(isinstance(x, str) and x.strip() for x in it):
                raise ValueError(f"op {i} ({k}): items must be a non-empty list of strings")
        if k == "chart":
            if o.get("type") not in ("bar", "column", "line", "pie"):
                raise ValueError(f"op {i} (chart): type must be bar, column, line or pie")
            cats = o.get("categories")
            if not isinstance(cats, list) or not cats:
                raise ValueError(f"op {i} (chart): categories must be a non-empty list")
            ser = o.get("series")
            if not isinstance(ser, list) or not ser:
                raise ValueError(f"op {i} (chart): series must be a non-empty list of {{name, values}}")
            for se in ser:
                vals = se.get("values") if isinstance(se, dict) else None
                if not isinstance(vals, list) or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                                                         for v in vals):
                    raise ValueError(f"op {i} (chart): each series needs numeric values")
                if len(vals) != len(cats):
                    raise ValueError(f"op {i} (chart): {len(vals)} values for {len(cats)} categories")


def _set_tf(tf, lines):
    """Replace a text frame's paragraphs with lines, keeping the first paragraph's and run's formatting."""
    import copy
    paras = tf.paragraphs
    proto = copy.deepcopy(paras[0]._p)
    for p in paras[1:]:
        p._p.getparent().remove(p._p)
    def fill(p, t):
        runs = p.runs
        if runs:
            runs[0].text = t
            for r in runs[1:]:
                r._r.getparent().remove(r._r)
        else:
            p.add_run().text = t
    fill(tf.paragraphs[0], lines[0])
    for t in lines[1:]:
        el = copy.deepcopy(proto)
        tf._txBody.append(el)
        fill(tf.paragraphs[-1], t)


def _body_ph(sl):
    from pptx.enum.shapes import PP_PLACEHOLDER
    cands = [ph for ph in sl.placeholders if ph.placeholder_format.idx != 0 and ph.has_text_frame
             and ph.placeholder_format.type not in (PP_PLACEHOLDER.DATE, PP_PLACEHOLDER.FOOTER,
                                                    PP_PLACEHOLDER.SLIDE_NUMBER, PP_PLACEHOLDER.TITLE,
                                                    PP_PLACEHOLDER.CENTER_TITLE)]
    return max(cands, key=lambda s: (s.width or 0) * (s.height or 0)) if cands else None


def _edit_chart(prs, sl, o):
    from pptx.enum.dml import MSO_THEME_COLOR
    accents = [MSO_THEME_COLOR.ACCENT_1, MSO_THEME_COLOR.ACCENT_2, MSO_THEME_COLOR.ACCENT_3,
               MSO_THEME_COLOR.ACCENT_4, MSO_THEME_COLOR.ACCENT_5, MSO_THEME_COLOR.ACCENT_6]
    target = _body_ph(sl)
    if target is None:
        boxes = [s for s in sl.shapes if s.has_text_frame and (sl.shapes.title is None
                                                               or s.shape_id != sl.shapes.title.shape_id)]
        target = max(boxes, key=lambda s: (s.width or 0) * (s.height or 0)) if boxes else None
    if target is not None and target.width and target.height:
        x, y, w, h = target.left, target.top, target.width, target.height
        target._element.getparent().remove(target._element)
    else:
        x, y = Emu(int(prs.slide_width * 0.08)), Emu(int(prs.slide_height * 0.25))
        w, h = Emu(int(prs.slide_width * 0.84)), Emu(int(prs.slide_height * 0.65))
    take = (o.get("takeaway") or "").strip()
    th = Inches(0.6) if take else 0
    cd = CategoryChartData()
    cd.categories = [str(c) for c in o["categories"]]
    series = o["series"][:1] if o["type"] == "pie" else o["series"]
    for se in series:
        cd.add_series(str(se.get("name") or ""), se["values"])
    gf = sl.shapes.add_chart(CHARTS[o["type"]], x, y, w, Emu(h - th), cd)
    ch = gf.chart
    ch.font.size = Pt(MIN_PT + 2)
    plot = ch.plots[0]
    plot.has_data_labels = True
    dl = plot.data_labels
    dl.font.size = Pt(MIN_PT + 2)
    if o.get("number_format"):
        dl.number_format, dl.number_format_is_linked = o["number_format"], False
    if o["type"] == "pie":
        for i, pt in enumerate(plot.series[0].points):
            pt.format.fill.solid()
            pt.format.fill.fore_color.theme_color = accents[i % 6]
        ch.has_legend, ch.legend.position, ch.legend.include_in_layout = True, XL_LEGEND_POSITION.RIGHT, False
    else:
        for i, se in enumerate(plot.series):
            if o["type"] == "line":
                se.format.line.color.theme_color = accents[i % 6]
                se.smooth = False
            else:
                se.format.fill.solid()
                se.format.fill.fore_color.theme_color = accents[i % 6]
        if o["type"] in ("bar", "column"):
            ch.value_axis.visible = False
            ch.value_axis.has_major_gridlines = False
            if o["type"] == "bar":
                ch.category_axis.reverse_order = True
        ch.has_legend = len(series) > 1
        if ch.has_legend:
            ch.legend.position, ch.legend.include_in_layout = XL_LEGEND_POSITION.BOTTOM, False
    if take:
        tb = sl.shapes.add_textbox(x, Emu(y + h - th), w, th)
        tb.name = "takeaway"
        tf = tb.text_frame
        tf.word_wrap = True
        r = tf.paragraphs[0].add_run()
        r.text = take
        r.font.size = Pt(16)
        r.font.bold = True  # font name left unset: inherits the deck's own body (minor) font


def _pick_layout(prs, name, fallback):
    want = _LAYOUT_NAMES[name]
    for lay in prs.slide_layouts:
        nm = (lay.name or "").lower()
        if any(w in nm for w in want):
            return lay
    return fallback


def deck_edit(path, ops, out_path=None, root=None, fit=True) -> dict:
    """Change an existing .pptx in place: its masters, layouts, fonts and untouched slides stay as they are."""
    import datetime
    from pptx.oxml.ns import qn
    p = safe(path, root)
    if not p.is_file() or p.suffix.lower() != ".pptx":
        raise ValueError(f"not a .pptx: {path}")
    out = safe(out_path, root) if out_path else p
    if out.suffix.lower() != ".pptx":
        raise ValueError("out_path must end in .pptx")
    prs = Presentation(str(p))
    orig = list(prs.slides)
    _validate_ops(ops, len(orig))
    sldlst = prs.slides._sldIdLst
    sid_of = {id(sl): el for sl, el in zip(orig, list(sldlst))}
    fallback = orig[1].slide_layout if len(orig) > 1 else prs.slide_layouts[1 if len(prs.slide_layouts) > 1 else 0]
    applied, not_found, deleted = [], [], set()
    touched: list = []
    for i, o in enumerate(ops, 1):
        k = o["op"]
        n = o.get("slide")
        sl = orig[n - 1] if isinstance(n, int) and n >= 1 else None
        if sl is not None and n in deleted:
            raise ValueError(f"op {i} ({k}): slide {n} was deleted by an earlier op")
        if k == "set_title":
            t = sl.shapes.title
            if t is None:
                not_found.append({"op": i, "slide": n, "what": "title placeholder"})
                continue
            _set_tf(t.text_frame, [o["text"].strip()])
            touched.append((sl, t))
        elif k == "replace_text":
            targets = [s for j, s in enumerate(orig, 1) if j not in deleted] if n == "all" else [sl]
            hits = 0
            for s_ in targets:
                for sh in s_.shapes:
                    if not sh.has_text_frame:
                        continue
                    for para in sh.text_frame.paragraphs:
                        if o["find"] not in para.text:
                            continue
                        one = [r for r in para.runs if o["find"] in r.text]
                        if one:
                            for r in one:
                                hits += r.text.count(o["find"])
                                touched.append((s_, sh))
                                r.text = r.text.replace(o["find"], o["replace"])
                        else:
                            full = para.text
                            hits += full.count(o["find"])
                            touched.append((s_, sh))
                            runs = para.runs
                            runs[0].text = full.replace(o["find"], o["replace"])
                            for r in runs[1:]:
                                r._r.getparent().remove(r._r)
            if not hits:
                not_found.append({"op": i, "slide": n, "what": o["find"]})
                continue
        elif k == "set_bullets":
            b = _body_ph(sl)
            if b is None:
                not_found.append({"op": i, "slide": n, "what": "body placeholder"})
                continue
            _set_tf(b.text_frame, [x.strip() for x in o["items"]])
            touched.append((sl, b))
        elif k == "chart":
            _edit_chart(prs, sl, o)
        elif k == "notes":
            sl.notes_slide.notes_text_frame.text = o["text"].strip()
        elif k == "add_slide":
            lay = _pick_layout(prs, o.get("layout", "title_and_content"), fallback)
            new = prs.slides.add_slide(lay)
            if new.shapes.title is not None:
                new.shapes.title.text_frame.text = o["title"].strip()
                touched.append((new, new.shapes.title))
            if o.get("items"):
                b = _body_ph(new)
                if b is not None:
                    _set_tf(b.text_frame, [x.strip() for x in o["items"]])
                    touched.append((new, b))
            el = sldlst[-1]
            after = o["after"]
            if after >= 1:
                sid_of[id(orig[after - 1])].addnext(el)
            else:
                sldlst.insert(0, el)
        elif k == "delete_slide":
            el = sid_of[id(sl)]
            prs.part.drop_rel(el.get(qn("r:id")))
            sldlst.remove(el)
            deleted.add(n)
        elif k == "move_slide":
            el = sid_of[id(sl)]
            sldlst.remove(el)
            sldlst.insert(min(o["to"], len(sldlst) + 1) - 1, el)
        applied.append(i)
    fitted: list = []
    if fit:
        order = {id(sl_): j for j, sl_ in enumerate(prs.slides, 1)}
        seen = set()
        for sl_, sh in touched:
            if id(sl_) in order and (id(sl_), sh.shape_id) not in seen:
                seen.add((id(sl_), sh.shape_id))
                _fit_shape(sh, {}, fitted, order[id(sl_)])
    backup = None
    if out == p:
        base = Path(root).resolve() if root is not None else p.parent
        bdir = base / ".luma" / "backup"
        bdir.mkdir(parents=True, exist_ok=True)
        backup = bdir / f"{p.stem}-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.pptx"
        shutil.copy2(p, backup)
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(out)
    return {"path": str(out), "backup": str(backup) if backup else None, "applied": applied,
            "not_found": not_found, "slides": len(prs.slides), "fitted": fitted}
