"""JSON spec -> Word document (python-docx), plus lint, render, import and tracked-change revision.

Built-in styles (Title, Heading 1-3, List Bullet, List Number, Quote, Caption) are restyled from theme.py, so
Word's navigation pane and contents list work. A document with a toc is built twice: the first pass is rendered
to learn each heading's page, the second writes those numbers into the contents field."""
from __future__ import annotations

import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor
from docx.table import Table
from docx.text.paragraph import Paragraph
from docx.text.run import Run

from . import figures, keep, spec_json, theme
from .deck import _need, col_shares, EM, pick_row, render as _render, safe

THEMES = tuple(k for k in theme.THEMES if k != "ink")  # ink is for dark pages, which paper is not
PAGES = {"A4": (Cm(21.0), Cm(29.7)), "Letter": (Inches(8.5), Inches(11))}
MARGIN = Cm(2.54)
FIGURE_SCALE = 1.3  # figures are drawn larger and placed at column width, so their labels match the text size
COVERS = ("band", "page", "none")
TINTS = {"info": ("tint_info", "info"), "accent": ("tint_info", "info"), "positive": ("tint_positive", "positive"), "gold": ("tint_gold", "gold"),
         "negative": ("tint_negative", "negative"), "neutral": ("tint_neutral", "soft")}  # tone -> fill, strong
TONES = {"info": "info", "note": "neutral", "success": "positive", "warn": "gold", "warning": "gold",
         "risk": "negative"}  # callout tone -> TINTS
RAG = {"green": ("tint_positive", "positive"), "amber": ("tint_gold", "gold"), "red": ("tint_negative", "negative")}
STATUS_LINES = ("Status", "Achieved", "Next", "Risks", "Need")  # the order a status reader asks their questions
NUMERIC = re.compile(r"^[\s$€£₹%+\-.,:/0-9xX()kKmMbB]*\d[\s$€£₹%+\-.,:/0-9xX()kKmMbB]*$")
PLACEHOLDER = re.compile(r"TODO|XXX|lorem", re.I)
TO_CONFIRM = re.compile(r"\[to confirm[^\]]*\]", re.I)
MEMO_TAG = re.compile(r"\bmemo\b|\bproposal\b", re.I)
DECISION = re.compile(r"\b(recommend|approv|propos|decis|adopt|fund|sign|hire|proceed|allocat|defer|declin|reject|authoriz|ask)", re.I)
MON = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
WEAK_ASK = re.compile(r"let me know (?:your )?thoughts|feel free to (?:reach out|contact|get in touch)|do not hesitate|"
                      r"don'?t hesitate|any questions|please advise|hope this (?:\w+ )?finds you", re.I)
WHEN = re.compile(rf"\b(?:\d{{1,2}} (?:{MON})\w*|(?:{MON})\w*\.? \d{{1,2}}|q[1-4]|\w*(?:mon|tues|wed|thurs|fri|sat|sun)day|"
                  r"(?:next|this|last|coming) (?:week|month|quarter|year)|(?:by|in|within|after) \d+ (?:day|week|month|quarter|year)s?|"
                  r"today|tomorrow|(?:19|20)\d\d)\b", re.I)
INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*\s][^*]*\*)")
CODE_FONT, CODE_ALT = "Menlo", "Consolas,Courier New"
PAGE_MARK = "9999"  # stands in for every contents page number while the first pass is measured
# Word refuses files whose children are out of schema order; LibreOffice does not notice
TCPR = ("tcW", "gridSpan", "vMerge", "tcBorders", "shd", "noWrap", "tcMar", "textDirection", "tcFitText", "vAlign")
TBLPR = ("tblStyle", "tblW", "jc", "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook")


def _rgb(h: str) -> RGBColor:
    return RGBColor.from_string(h.lstrip("#").upper())


# ---------- validation ----------

def _is_text(v):
    return isinstance(v, str) and bool(v.strip())


def _is_value(v):
    return _is_text(v) or (isinstance(v, (int, float)) and not isinstance(v, bool))


def _txt(v) -> str:
    """The words of a table cell or list item, whichever way it was written."""
    v = v.get("text") if isinstance(v, dict) else v
    return "" if v is None else str(v)


def _v_text(b, where):
    _need(_is_text(b.get("text")), where, "'text' must be text")


def _v_heading(b, where):
    _v_text(b, where)
    _need(b.get("level", 1) in (1, 2, 3), where, "level must be 1, 2 or 3")


def _v_callout(b, where):
    _v_text(b, where)
    _need(b.get("tone", "info") in TONES, where, f"tone must be one of {', '.join(TONES)}")


def _v_list(b, where):
    items = b.get("items")
    _need(isinstance(items, list) and items, where, "'items' must be a non-empty list of text")
    for j, it in enumerate(items, 1):
        _need(_is_text(_txt(it) if isinstance(it, dict) else it), where, f"item {j} must be text or {{text, sub}}")
        sub = it.get("sub", []) if isinstance(it, dict) else []
        _need(isinstance(sub, list) and all(_is_text(x) for x in sub), where, f"item {j}: 'sub' must be a list of text")


def _v_table(b, where):
    cols, rows = b.get("columns"), b.get("rows")
    _need(isinstance(cols, list) and cols, where, "'columns' must be a non-empty list")
    _need(isinstance(rows, list) and rows, where, "'rows' must be a non-empty list")
    for j, r in enumerate(rows, 1):
        _need(isinstance(r, list) and len(r) == len(cols), where,
              f"row {j} has {len(r) if isinstance(r, list) else '?'} cells for {len(cols)} columns")
        for v in r:
            if isinstance(v, dict):
                _need(_is_value(v.get("text")), where, f"row {j}: a cell object needs 'text'")
                _need(v.get("tone") in (None, *TINTS), where, f"row {j}: tone must be one of {', '.join(TINTS)}")
    pick_row(b.get("highlight_row"), [_txt(r[0]) for r in rows], where)


def _v_kpis(b, where):
    items = b.get("items")
    _need(isinstance(items, list) and 2 <= len(items) <= 4, where, "'items' must be a list of 2 to 4")
    for j, k in enumerate(items, 1):
        _need(isinstance(k, dict) and _is_value(k.get("value")) and _is_value(k.get("label")), where,
              f"item {j} needs 'value' and 'label'")
        _need(k.get("delta") is None or _is_value(k["delta"]), where, f"item {j}: 'delta' must be text")
        _need(k.get("good") in (None, True, False), where, f"item {j}: 'good' must be true or false")


def _v_columns(b, where):
    for side in ("left", "right"):
        d = b.get(side)
        _need(isinstance(d, dict), where, f"'{side}' must be an object with 'text' or 'items'")
        if "items" in d:
            _need(isinstance(d["items"], list) and d["items"] and all(_is_text(x) for x in d["items"]), where,
                  f"{side}: 'items' must be a non-empty list of text")
        else:
            _need(_is_text(d.get("text")), where, f"{side} needs 'text' or 'items'")


def _v_status(b, where):
    """The five lines are filled in, not described: every one is checked here, before any file is written."""
    for k in ("status", "achieved", "risks", "need"):
        _need(_is_text(b.get(k)) and "\n" not in b[k], where, f"'{k}' must be one line of text")
    _need(b["status"].split()[0].strip(":,").casefold() in RAG, where, "'status' opens with Green, Amber or Red, then why")
    items = b.get("next")
    _need(isinstance(items, list) and 1 <= len(items) <= 3 and all(_is_text(x) for x in items), where,
          "'next' must be 1 to 3 items, the priorities and nothing else")
    need = b["need"].strip()
    _need(need.casefold() in ("nothing", "none") or WHEN.search(need), where,
          "'need' is the word 'nothing' or a dated ask, such as 'Approve by 20 March'")


def _v_width(b, where):
    w = b.get("width_in")
    _need(w is None or (isinstance(w, (int, float)) and not isinstance(w, bool) and w > 0), where,
          "'width_in' must be a number above 0")


def _v_image(b, where):
    _need(_is_text(b.get("path")), where, "'path' must be text")
    _v_width(b, where)


def _v_figure(b, where):
    _v_width(b, where)
    figures.validate(_fig_spec(b), where)


def validate(spec: dict) -> None:
    _need(isinstance(spec, dict), "spec", "must be a JSON object")
    _need(_is_text(spec.get("title")), "spec", "needs a 'title'")
    _need((spec.get("theme") or theme.DEFAULT) in THEMES, "spec", f"theme must be one of {', '.join(THEMES)}")
    _need(spec.get("page", "A4") in PAGES, "spec", "page must be A4 or Letter")
    _need(spec.get("cover") in (None, *COVERS), "spec", f"cover must be one of {', '.join(COVERS)}")
    for k in ("subtitle", "kicker", "author", "date"):
        _need(spec.get(k) is None or isinstance(spec[k], str), "spec", f"'{k}' must be text")
    bl = spec.get("blocks")
    _need(isinstance(bl, list) and bl, "spec", "'blocks' must be a non-empty list")
    for i, b in enumerate(bl, 1):
        t = b.get("type") if isinstance(b, dict) else None
        _need(isinstance(t, str) and t in BLOCKS, f"block {i}", f"type must be one of {', '.join(BLOCKS)}")
        where = f"block {i} ({t})"
        _need(b.get("caption") is None or isinstance(b["caption"], str), where, "'caption' must be text")
        BLOCKS[t][0](b, where)
    _need(sum(b["type"] == "toc" for b in bl) < 2, "spec", "only one toc block is allowed")


# ---------- XML helpers ----------

def _el(tag, **attrs):
    e = OxmlElement(f"w:{tag}")
    for k, v in attrs.items():
        e.set(qn(f"w:{k}"), str(v).lstrip("#"))
    return e


def _put(parent, el, order):
    """Insert el where the schema wants it, replacing any earlier one."""
    for old in parent.findall(el.tag):
        parent.remove(old)
    name = el.tag.split("}")[1]
    parent.insert_element_before(el, *(f"w:{t}" for t in order[order.index(name) + 1:]))


def _font(style, name, size=None, color=None, bold=None, italic=None):
    f = style.font
    f.name = name
    rf = style.element.get_or_add_rPr().find(qn("w:rFonts"))
    for a in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):  # theme fonts would override ours
        rf.attrib.pop(qn(f"w:{a}"), None)
    for a in ("eastAsia", "cs"):
        rf.set(qn(f"w:{a}"), name)
    for el in style.element.rPr.findall(qn("w:spacing")):  # the stock Title and Subtitle are letter-spaced
        style.element.rPr.remove(el)
    f.size = Pt(size) if size else f.size
    f.bold = f.bold if bold is None else bold
    f.italic = f.italic if italic is None else italic
    if color is not None:
        f.color.rgb = color


def _space(p, before=0, after=0, line=None, keep=None):
    """Paragraph spacing in points, on a paragraph or a style."""
    f = p.paragraph_format
    f.space_before, f.space_after = Pt(before), Pt(after)
    if line is not None:
        f.line_spacing = line
    if keep is not None:
        f.keep_with_next = keep
    return p


def _run(p, text, size=None, color=None, bold=None, font=None):
    r = p.add_run(str(text))
    r.font.size = Pt(size) if size else None
    r.bold = bold
    if color is not None:
        r.font.color.rgb = color
    if font:
        r.font.name = font
        for a in ("eastAsia", "cs"):
            r._r.rPr.rFonts.set(qn(f"w:{a}"), font)
    return r


def _inline(p, text, bold=False, color=None):
    """Text with **bold** and *italic* marks."""
    for part in INLINE.split(text):
        if not part:
            continue
        strong = part.startswith("**") and part.endswith("**") and len(part) > 4
        slanted = not strong and part.startswith("*") and part.endswith("*") and len(part) > 2
        r = _run(p, part[2:-2] if strong else part[1:-1] if slanted else part, color=color,
                 bold=True if strong or bold else None)
        if slanted:
            r.italic = True


def _field(p, instr, cached="1", size=None, color=None):
    """A complex field with its last known result, so it reads right before Word updates it."""
    for kind, text in (("begin", None), (None, instr), ("separate", None), ("t", cached), ("end", None)):
        r = _run(p, cached if kind == "t" else "", size, color)
        if kind is None:
            it = _el("instrText")
            it.set(qn("xml:space"), "preserve")
            it.text = f" {text} "
            r._r.append(it)
        elif kind != "t":
            r._r.append(_el("fldChar", fldCharType=kind))


def _shade(cell, hexcolor):
    _put(cell._tc.get_or_add_tcPr(), _el("shd", val="clear", color="auto", fill=hexcolor), TCPR)


def _edges(cell, **sides):
    """Cell borders: side=(eighths of a point, colour)."""
    b = _el("tcBorders")
    for side in ("top", "left", "bottom", "right"):
        if side in sides:
            b.append(_el(side, val="single", sz=sides[side][0], space=0, color=sides[side][1]))
    _put(cell._tc.get_or_add_tcPr(), b, TCPR)


def _margins(tag, top, side):
    m = _el(tag)
    for name, tw in (("top", top), ("left", side), ("bottom", top), ("right", side)):
        m.append(_el(name, w=tw, type="dxa"))
    return m


def _grid(doc, widths, rows=1, style=None, pad=(80, 120)):
    """A fixed-width table across the text area. Centred, so Word does not hang it out by the cell padding."""
    tb = doc.add_table(rows=rows, cols=len(widths))
    if style:
        tb.style = doc.styles[style]
    tb.autofit, tb.alignment = False, WD_TABLE_ALIGNMENT.CENTER
    pr = tb._tbl.tblPr
    _put(pr, _el("tblW", w=round(sum(widths) / 635), type="dxa"), TBLPR)
    _put(pr, _margins("tblCellMar", *pad), TBLPR)
    for k, w in enumerate(widths):
        tb.columns[k].width = w
    for row in tb.rows:
        for k, cell in enumerate(row.cells):
            cell.width = widths[k]
            _space(cell.paragraphs[0], line=1.0)
    return tb


def _split(usable, n, gap=Inches(0.12)):
    """Widths of n equal cells with gap columns between them."""
    w = int((usable - gap * (n - 1)) / n)
    return [gap if i % 2 else w for i in range(2 * n - 1)]


def _next_para(cell, first):
    return _space(cell.paragraphs[0] if first else cell.add_paragraph(), line=1.0)


def _spacer(doc):
    """The small gap after a table."""
    f = _space(doc.add_paragraph(), after=6).paragraph_format
    f.line_spacing_rule, f.line_spacing = WD_LINE_SPACING.EXACTLY, Pt(4)


def _keep_last(doc):
    """Keep the paragraph just above with whatever comes next."""
    if doc.paragraphs:
        doc.paragraphs[-1].paragraph_format.keep_with_next = True


class Ctx:
    """What one build carries between blocks; pictures are drawn once and reused by the second pass."""

    def __init__(self, spec, root):
        self.spec, self.root = spec, Path(root)
        self.t = theme.get(spec.get("theme"))
        self.fonts = self.t["fonts"]
        w, h = PAGES[spec.get("page", "A4")]
        self.usable, self.tall = w - 2 * MARGIN, h - 2 * MARGIN
        self.warnings, self.pngs, self.counts = [], {}, {}
        self.heads = [(b.get("level", 1), b["text"]) for b in spec["blocks"]
                      if b["type"] == "heading" and b.get("level", 1) < 3]
        self.has_toc = any(b["type"] == "toc" for b in spec["blocks"])
        self.pages, self.marked = None, 0

    def c(self, role):
        return _rgb(self.t[role])


# ---------- page setup and styles ----------

def _setup(doc, c, cover):
    sec = doc.sections[0]
    sec.page_width, sec.page_height = PAGES[c.spec.get("page", "A4")]
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = MARGIN
    _styles(doc, c)
    _props(doc, c.spec)
    sec.different_first_page_header_footer = True
    _run(sec.header.paragraphs[0], c.spec["title"], 9, c.c("muted"))
    for foot in (sec.footer, *(() if cover == "page" else (sec.first_page_footer,))):
        p = foot.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        for text, code in (("Page ", "PAGE"), (" of ", "NUMPAGES")):
            _run(p, text, 9, c.c("muted"))
            _field(p, code, size=9, color=c.c("muted"))


def _props(doc, spec):
    cp = doc.core_properties
    cp.title, cp.author, cp.comments, cp.language = spec["title"], spec.get("author") or "", "", "en-GB"
    cp.created = cp.modified = datetime.now(timezone.utc)
    for lang in doc.styles.element.iter(qn("w:lang")):
        lang.set(qn("w:val"), "en-GB")
    for x in doc.settings.element.iter(qn("w:compatSetting")):
        if x.get(qn("w:name")) == "compatibilityMode":  # the stock template says 14, so Word titles it Compatibility Mode
            x.set(qn("w:val"), "15")


def _styles(doc, c):
    st, head, body, strong = doc.styles, c.fonts["head"], c.fonts["body"], c.t["head_bold"]
    _font(st["Normal"], body, 10.5, c.c("ink"))
    _space(st["Normal"], after=6, line=1.15).paragraph_format.widow_control = True
    _font(st["Title"], head, 26, c.c("ink"), bold=strong)
    _space(st["Title"], after=6, line=1.05)
    rule = st["Title"].element.pPr.find(qn("w:pBdr"))
    if rule is not None:
        rule.getparent().remove(rule)
    _font(st["Subtitle"], body, 13, c.c("muted"), italic=False)
    for lvl, size, role, before, after in ((1, 17, "accent", 18, 6), (2, 13, "ink", 12, 4), (3, 11, "soft", 8, 3)):
        _font(st[f"Heading {lvl}"], head, size, c.c(role), bold=strong or lvl == 3)
        _space(st[f"Heading {lvl}"], before, after, keep=True)
    _font(st["Caption"], body, 9, c.c("muted"), bold=False)
    _font(st["Quote"], head, 12, c.c("ink"), italic=True)
    for n in ("List Bullet", "List Number", "List Bullet 2"):
        _space(st[n], after=3)
        for e in st[n].element.pPr.findall(qn("w:contextualSpacing")):
            st[n].element.pPr.remove(e)
    for lvl in (1, 2, 3):
        s = st.add_style(f"toc {lvl}", WD_STYLE_TYPE.PARAGRAPH, builtin=True)
        s.base_style = st["Normal"]
        _space(s, after=3).paragraph_format.left_indent = Inches(0.2 * (lvl - 1))
        s.paragraph_format.tab_stops.add_tab_stop(c.usable, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
    _code_fallback(doc)


def _code_fallback(doc):
    """Name stand-ins for the code font, for machines that do not have it."""
    part = doc.part.part_related_by(RT.FONT_TABLE)
    entry = (f'<w:font w:name="{CODE_FONT}"><w:altName w:val="{CODE_ALT}"/><w:family w:val="modern"/>'
             '<w:pitch w:val="fixed"/></w:font></w:fonts>')
    part._blob = part.blob.replace(b"</w:fonts>", entry.encode())


# ---------- cover ----------

def _cover_kind(spec) -> str:
    if spec.get("cover"):
        return spec["cover"]
    tops = sum(b["type"] == "heading" and b.get("level", 1) == 1 for b in spec["blocks"])
    return "band" if tops >= 4 or spec.get("subtitle") else "none"


def _cover(doc, c, kind):
    s = c.spec
    meta = " | ".join(x for x in (s.get("author"), s.get("date")) if x)
    if kind == "none":
        doc.add_paragraph(s["title"], style="Title")
        if s.get("subtitle"):
            doc.add_paragraph(s["subtitle"], style="Subtitle")
        if meta:
            _run(doc.add_paragraph(), meta, 10, c.c("muted"))
        return
    tb = _grid(doc, [c.usable], pad=(280, 280))
    cell = tb.cell(0, 0)
    _shade(cell, c.t["dark"])
    p = cell.paragraphs[0]
    if s.get("kicker"):
        _run(_space(p, after=6), s["kicker"], 10, c.c("dark_accent"), True).font.all_caps = True
        p = cell.add_paragraph()
    p.style = doc.styles["Title"]
    _run(_space(p, line=1.05), s["title"], 34 if kind == "page" else None, c.c("on_dark"))
    if s.get("subtitle"):
        p = _space(cell.add_paragraph(style="Subtitle"), before=6, line=1.1)
        _run(p, s["subtitle"], 13, c.c("on_dark_muted"))
    if meta:
        _run(_space(cell.add_paragraph(), before=10, line=1.0), meta, 10, c.c("on_dark_muted"))
    if kind == "page":
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.BOTTOM
        tb.rows[0].height = int(0.6 * PAGES[s.get("page", "A4")][1])
        tb.rows[0].height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
        doc.add_page_break()
    else:
        _spacer(doc)


# ---------- blocks ----------

def _heading(doc, c, b, i):
    p = doc.add_paragraph(b["text"], style=f"Heading {b.get('level', 1)}")
    p.paragraph_format.keep_with_next = True
    if c.has_toc and b.get("level", 1) < 3:
        c.marked += 1
        p._p.insert(1, _el("bookmarkStart", id=c.marked, name=_mark(c.marked)))
        p._p.append(_el("bookmarkEnd", id=c.marked))


def _para(doc, c, b, i):
    _inline(doc.add_paragraph(), b["text"])


def _restart_numbering(doc):
    """A fresh list on List Number's numbering, starting at 1. Returns its id, or None."""
    numbering = doc.part.numbering_part.element
    used = doc.styles["List Number"].element.xpath("./w:pPr/w:numPr/w:numId/@w:val")
    abs_id = numbering.xpath(f'./w:num[@w:numId="{used[0]}"]/w:abstractNumId/@w:val') if used else None
    if not abs_id:
        return None
    num = numbering.add_num(int(abs_id[0]))
    num.add_lvlOverride(ilvl=0).add_startOverride(1)
    return num.numId


def _list(doc, c, b, i):
    numbered = b["type"] == "numbered"
    num_id = _restart_numbering(doc) if numbered else None
    for it in b["items"]:
        p = doc.add_paragraph(style="List Number" if numbered else "List Bullet")
        if num_id is not None:
            pr = p._p.get_or_add_pPr().get_or_add_numPr()
            pr.get_or_add_ilvl().val, pr.get_or_add_numId().val = 0, num_id
        _inline(p, _txt(it))
        for s in it.get("sub", []) if isinstance(it, dict) else []:
            _inline(doc.add_paragraph(style="List Bullet 2"), s)


def _caption(doc, c, word, text, above=False):
    """'Figure 1: ...' with a live SEQ number. A number already typed in front is dropped."""
    c.counts[word] = n = c.counts.get(word, 0) + 1
    p = _space(doc.add_paragraph(style="Caption"), 6 if above else 3, 4 if above else 10, keep=above)
    p.add_run(f"{word} ")
    _field(p, f"SEQ {word} \\* ARABIC", str(n))
    p.add_run(": " + re.sub(rf"^{word} \d+:\s*", "", text.strip()))


def _table_look(tb, line_hex):
    """Hairlines between rows, nothing vertical."""
    b = _el("tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        on = side in ("bottom", "insideH")
        b.append(_el(side, val="single", sz=4, space=0, color=line_hex) if on else _el(side, val="nil"))
    _put(tb._tbl.tblPr, b, TBLPR)


def _is_numeric(vals) -> bool:
    vals = [v for v in vals if v.strip() not in ("", "-", "n/a")]
    return bool(vals) and all(NUMERIC.match(v) for v in vals)


def _table(doc, c, b, i):
    cols, rows = [_txt(x) for x in b["columns"]], [[_txt(v) for v in r] for r in b["rows"]]
    _keep_last(doc)
    if b.get("caption"):
        _caption(doc, c, "Table", b["caption"], above=True)
    ws = [int(c.usable * s) for s in col_shares(cols, rows)]
    ws[-1] = int(c.usable) - sum(ws[:-1])
    tb = _grid(doc, ws, len(rows) + 1, "Table Grid", (70, 100))
    _table_look(tb, c.t["line"])
    right = [_is_numeric([r[k] for r in rows]) for k in range(len(cols))]
    hot = pick_row(b.get("highlight_row"), [r[0] for r in rows])
    for ri, row in enumerate(tb.rows):
        row._tr.get_or_add_trPr().append(_el("cantSplit"))
        if ri == 0:
            row._tr.trPr.append(_el("tblHeader"))
        last = b.get("total") is True and ri == len(rows)
        for k, cell in enumerate(row.cells):
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if right[k] else None
            p.paragraph_format.keep_with_next = ri < (len(rows) if len(rows) <= 8 else 1)
            if ri == 0:
                _edges(cell, bottom=(12, c.t["accent"]))
                _inline(p, cols[k], bold=True, color=c.c("ink"))
            else:
                _body_cell(c, cell, b["rows"][ri - 1][k], hot == ri - 1, last)
    _spacer(doc)


def _body_cell(c, cell, v, hot, total):
    fill, strong = TINTS[v["tone"]] if isinstance(v, dict) and v.get("tone") else (None, None)
    if total:
        _edges(cell, top=(8, c.t["ink"]))
    if fill or hot:
        _shade(cell, c.t[fill or "tint_accent"])
    _inline(cell.paragraphs[0], _txt(v), bold=bool(hot or total or fill), color=c.c(strong) if strong else None)


def _callout(doc, c, b, i):
    fill, strong = TINTS[TONES[b.get("tone", "info")]]
    tb = _grid(doc, [c.usable], pad=(120, 180))
    tb.rows[0]._tr.get_or_add_trPr().append(_el("cantSplit"))
    cell = tb.cell(0, 0)
    _edges(cell, left=(24, c.t[strong]))
    _shade(cell, c.t[fill])
    if b.get("title"):
        _run(_space(cell.paragraphs[0], after=3), b["title"], color=c.c(strong), bold=True)
    _inline(_space(_next_para(cell, not b.get("title")), line=1.15), b["text"])
    _spacer(doc)


def _quote(doc, c, b, i):
    """The words, then who said them, beside one bar in the accent colour."""
    by = b.get("by")
    ps = [doc.add_paragraph(style="Quote")]
    _inline(ps[0], b["text"])
    if by:
        ps.append(doc.add_paragraph())
        _run(ps[1], by, 10, c.c("muted"))
    for n, p in enumerate(ps):
        _space(p, before=8 * (n == 0), after=10 * (p is ps[-1]), keep=p is not ps[-1])
        p.paragraph_format.left_indent = Inches(0.2)
        bar = _el("pBdr")
        bar.append(_el("left", val="single", sz=24, space=10, color=c.t["accent"]))
        p._p.get_or_add_pPr().insert_element_before(bar, "w:shd", "w:tabs", "w:spacing", "w:ind", "w:jc", "w:rPr")


def _kpis(doc, c, b, i):
    items = b["items"]
    ws = _split(c.usable, len(items))
    room = ws[0] / 12700 - 12  # points inside the cell padding
    size = max(13, min(22, int(room / (0.6 * max(len(str(k["value"])) for k in items)))))
    tb = _grid(doc, ws)
    tb.rows[0]._tr.get_or_add_trPr().append(_el("cantSplit"))
    for k, cell in zip(items, tb.rows[0].cells[::2]):
        _edges(cell, top=(12, c.t["accent"]))
        _shade(cell, c.t["card"])
        _run(_next_para(cell, True), k["value"], size, c.c("accent"), True, c.fonts["num"])
        _run(_next_para(cell, False), k["label"], 10, c.c("soft"))
        if k.get("delta") is not None:
            role = {True: "positive", False: "negative"}.get(k.get("good"), "muted")
            _run(_space(_next_para(cell, False), before=2), k["delta"], 10, c.c(role), True)
    _spacer(doc)


def _columns(doc, c, b, i):
    tb = _grid(doc, _split(c.usable, 2), pad=(120, 160))
    tb.rows[0]._tr.get_or_add_trPr().append(_el("cantSplit"))
    for side, cell in zip(("left", "right"), tb.rows[0].cells[::2]):
        d, first = b[side], True
        _shade(cell, c.t["card"])
        if d.get("heading"):
            _run(_space(_next_para(cell, True), after=4), d["heading"], 11, c.c("accent"), True, c.fonts["head"])
            first = False
        for x in d.get("items") or [d["text"]]:
            p = _space(_next_para(cell, first), after=3, line=1.1)
            first = False
            if "items" in d:
                p.style = doc.styles["List Bullet"]
            _inline(p, x)
    _spacer(doc)


def _status(doc, c, b, i):
    """The five lines as one table: the label down the side, the words beside it, the status colour first."""
    rag = RAG[b["status"].split()[0].strip(":,").casefold()]
    ws = [int(c.usable * 0.22)]
    ws.append(int(c.usable) - ws[0])
    tb = _grid(doc, ws, len(STATUS_LINES), pad=(90, 120))
    _table_look(tb, c.t["line"])
    vals = {"status": [b["status"]], "achieved": [b["achieved"]], "next": list(b["next"]),
            "risks": [b["risks"]], "need": [b["need"]]}
    for row, (field, name) in zip(tb.rows, zip(vals, STATUS_LINES)):
        _run(_space(row.cells[0].paragraphs[0], line=1.0), name, color=c.c("soft"), bold=True)
        cell, first = row.cells[1], True
        for text in vals[field]:
            p = _next_para(cell, first)
            first = False
            _inline(p, text, bold=field == "status", color=c.c(rag[1]) if field == "status" else None)
    _shade(tb.rows[0].cells[1], c.t[rag[0]])
    _spacer(doc)


def _code(doc, c, b, i):
    cell = _grid(doc, [c.usable], pad=(120, 160)).cell(0, 0)
    _shade(cell, c.t["tint_neutral"])
    if b.get("lang"):
        _run(_space(cell.paragraphs[0], after=3), b["lang"], 8, c.c("soft"), True)
    r = _run(_next_para(cell, not b.get("lang")), b["text"].strip("\n"), 9, c.c("ink"), font=CODE_FONT)
    r.font.no_proof = True
    _spacer(doc)


def _fig_spec(b) -> dict:
    """The figure's own fields. A chart's style is written as "chart", because "type" names the block."""
    s = {k: v for k, v in b.items() if k not in ("type", "caption", "width_in", "chart")}
    if b["type"] == "chart":
        s["kind"] = "chart"
    if s.get("kind") == "chart":
        s["type"] = b.get("chart", "column")
    return s


def _labels(v) -> list[str]:
    """The words a reader would see first in a figure, in order."""
    if isinstance(v, dict):
        return [x for k, w in v.items() for x in
                ([w] if k in ("title", "label", "name") and isinstance(w, str) else
                 [str(n) for n in w] if k == "categories" else _labels(w))]
    return [x for w in v for x in _labels(w)] if isinstance(v, list) else []


def _picture(doc, c, src, width, alt, caption):
    pic = doc.add_picture(src, width=int(width))
    if pic.height > 0.85 * c.tall:
        k = 0.85 * c.tall / pic.height
        pic.width, pic.height = int(pic.width * k), int(pic.height * k)
    pic._inline.docPr.set("descr", (caption or alt)[:250])
    for side in "TBLR":
        pic._inline.set(f"dist{side}", "0")  # without these some readers add a margin and clip the right edge
    p = _space(doc.paragraphs[-1], before=6, after=6)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if caption:
        _space(p, before=6, keep=True)
        _caption(doc, c, "Figure", caption)


def _flat(b, i) -> list[str]:
    """A chart whose bars are all about as tall shows the reader nothing."""
    v = [x for s in b.get("series") or [] for x in s.get("values") or []] if b.get("kind") == "chart" and len(b.get("series") or []) == 1 else []
    if len(v) < 4 or not all(isinstance(x, (int, float)) and x > 0 for x in v) or (max(v) - min(v)) / max(v) >= 0.15:
        return []
    return [f"block {i} (figure): this chart hardly moves ({min(v):g} to {max(v):g}). Chart something that changed, such as the same thing over years, or say it in a sentence"]


def _figure(doc, c, b, i):
    spec = _fig_spec(b)
    w = min(Inches(b["width_in"]) if b.get("width_in") else c.usable, c.usable)
    if i not in c.pngs:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "figure.png"
            c.warnings += [f"block {i} ({b['type']}): {x}" for x in figures.png(spec, c.t["name"], f, FIGURE_SCALE * w / 914400)]
            c.pngs[i] = f.read_bytes()
        c.warnings += _flat(b, i)
    _picture(doc, c, io.BytesIO(c.pngs[i]), w, f"{spec['kind']} figure: {', '.join(_labels(spec))}", b.get("caption"))


def _image(doc, c, b, i):
    p = safe(b["path"], c.root)
    _need(p.is_file(), f"block {i} (image)", f"file not found: {b['path']}")
    _picture(doc, c, str(p), min(Inches(float(b.get("width_in") or 6)), c.usable), f"image: {p.stem}",
             b.get("caption"))


def _pagebreak(doc, c, b, i):
    doc.add_page_break()


# ---------- contents ----------

def _mark(n) -> str:
    return f"_Toc{n:06d}"


def _toc(doc, c, b, i):
    """The contents field, with a linked line per heading as its result."""
    if not c.heads:
        c.warnings.append(f"block {i} (toc): no level 1 or 2 headings to list")
        return
    for n, (lvl, text) in enumerate(c.heads, 1):
        p = doc.add_paragraph(style=f"toc {lvl}")
        if n == 1:
            for kind in ("begin", None, "separate"):
                r = p.add_run()._r
                if kind:
                    r.append(_el("fldChar", fldCharType=kind))
                else:
                    it = _el("instrText")
                    it.text = 'TOC \\o "1-2" \\h \\z \\u'
                    r.append(it)
        page = c.pages[n - 1] if c.pages else None
        link = _el("hyperlink", anchor=_mark(n), history=1)
        link.append(p.add_run(text + (f"\t{page}" if page else ""))._r)
        p._p.append(link)
    p.add_run()._r.append(_el("fldChar", fldCharType="end"))


def _pdf_text(doc) -> str | None:
    """The document as laid out, pages split on form feeds, or None when it cannot be rendered."""
    tool = shutil.which("pdftotext") or "/opt/homebrew/bin/pdftotext"
    try:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "toc.docx"
            doc.save(f)
            pdf = _render(f, None, pngs=False)["pdf"]
            out = subprocess.run([tool, "-layout", pdf, "-"], capture_output=True, text=True, timeout=60, check=True)
        return unicodedata.normalize("NFKC", out.stdout)
    except (ValueError, OSError, subprocess.SubprocessError):
        return None


def _find_pages(c, text) -> list:
    """Page of each heading, searching in document order and stepping over the contents list itself."""
    types = [(b["type"], b.get("level", 1)) for b in c.spec["blocks"]]
    at = [t for t, _ in types].index("toc")
    before = sum(t == "heading" and lvl < 3 for t, lvl in types[:at])
    ends = [m.end() for m in re.finditer(rf"\.{{2,}}[ .]*{PAGE_MARK}", text)]
    pages, pos = [], 0
    for n, (_, head) in enumerate(c.heads):
        if n == before and ends:
            pos = max(pos, ends[-1])
        words = r"\s+".join(re.escape(w) for w in unicodedata.normalize("NFKC", head).split())
        m = re.compile(rf"^\s*({words})\s*$", re.M).search(text, pos)
        pages.append(text.count("\f", 0, m.start(1)) + 1 if m else None)
        pos = m.end(1) if m else pos
    return pages


def _measure(c) -> None:
    """First pass: lay the document out with stand-in numbers and read where the headings landed."""
    c.pages = [PAGE_MARK] * len(c.heads)
    text = _pdf_text(_compose(c))
    c.pages = _find_pages(c, text) if text is not None else None
    if text is None:
        c.warnings.append("toc: could not render the document, so the contents list has no page numbers")
    elif None in c.pages:
        c.warnings.append(f"toc: no page found for '{c.heads[c.pages.index(None)][1]}'")


# ---------- build ----------

BLOCKS = {"heading": (_v_heading, _heading), "para": (_v_text, _para), "bullets": (_v_list, _list),
          "numbered": (_v_list, _list), "table": (_v_table, _table), "callout": (_v_callout, _callout),
          "quote": (_v_text, _quote), "image": (_v_image, _image), "pagebreak": (lambda b, w: None, _pagebreak),
          "toc": (lambda b, w: None, _toc), "kpis": (_v_kpis, _kpis), "figure": (_v_figure, _figure),
          "chart": (_v_figure, _figure), "columns": (_v_columns, _columns), "code": (_v_text, _code),
          "status": (_v_status, _status)}


def _compose(c):
    """One full pass over the spec."""
    c.counts, c.marked = {}, 0
    doc, cover = Document(), _cover_kind(c.spec)
    _setup(doc, c, cover)
    _cover(doc, c, cover)
    for i, b in enumerate(c.spec["blocks"], 1):
        BLOCKS[b["type"]][1](doc, c, b, i)
    return doc


def build(spec_path, out_path, root=None) -> dict:
    sp = safe(spec_path, root)
    if not sp.is_file():
        raise ValueError(f"spec not found: {spec_path}")
    spec, mended = spec_json.load(sp)
    validate(spec)
    out = safe(out_path, root)
    if out.suffix.lower() != ".docx":
        raise ValueError("out_path must end in .docx")
    keep.guard(out, root)
    c = Ctx(spec, root if root is not None else sp.parent)
    if c.has_toc and c.heads:
        _measure(c)
    doc = _compose(c)
    with keep.building(out, root) as (tmp, kept):
        doc.save(tmp)
    return {"path": str(out), "blocks": len(spec["blocks"]), "warnings": mended + c.warnings, **kept}


# ---------- check ----------

def _all_paras(doc):
    for p in doc.paragraphs:
        yield p, False
    for t in doc.tables:
        for row in t.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    yield p, True


def _level(p):
    n = p.style.name if p.style is not None else ""
    if n == "Title":
        return 0
    m = re.match(r"Heading (\d)", n)
    return int(m.group(1)) if m else None


def _tail(doc) -> str:
    """The closing section: the text after the last level 1 heading, or the last paragraph when there are none."""
    ps = [p for p in doc.paragraphs if p.text.strip()]
    at = max((i for i, p in enumerate(ps) if _level(p) == 1), default=-1)
    return " ".join(p.text for p in ps[at + 1:]) if at >= 0 else (ps[-1].text if ps else "")


def _pages(p, root, words):
    try:
        pdf = _render(p, root, pngs=False)["pdf"]
        tool = shutil.which("pdfinfo") or "/opt/homebrew/bin/pdfinfo"
        out = subprocess.run([tool, pdf], capture_output=True, text=True, timeout=30).stdout
        m = re.search(r"^Pages:\s+(\d+)", out, re.M)
        if m:
            return int(m.group(1)), "pdf"
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    return max(1, math.ceil(words / 450)), "estimate"


def check(path, root=None) -> dict:
    p = safe(path, root)
    if not p.is_file():
        raise ValueError(f"not found: {path}")
    try:
        doc = Document(str(p))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "pages": 0, "issues": [f"file does not open: {e}"]}
    issues, empties, prev, words, to_confirm = [], 0, 0, 0, []
    for i, p_ in enumerate(doc.paragraphs, 1):
        txt = p_.text
        words += len(txt.split())
        lvl = _level(p_)
        if (above := p_._p.getprevious()) is not None and above.tag == qn("w:tbl"):
            empties = 0  # the gap after a table is not a blank line
        if not txt.strip() and not p_._p.xpath(".//w:drawing|.//w:br|.//w:fldChar"):
            empties += 1
            if empties == 2:
                issues.append(f"para {i}: two or more empty paragraphs in a row; use spacing, not blank lines")
            continue
        empties = 0
        if lvl is not None:
            if lvl > prev + 1:
                issues.append(f"para {i}: heading level {lvl} after level {prev} skips a level: '{txt[:40]}'")
            prev = lvl
        elif any(r.text.strip() for r in p_.runs) and all(r.bold for r in p_.runs if r.text.strip()) and len(txt) < 80 \
                and not txt.rstrip().endswith((".", ":")):
            issues.append(f"para {i}: bold body text that looks like a heading; use a heading style: '{txt[:40]}'")
    for k, (p_, intable) in enumerate(_all_paras(doc), 1):
        where = "table text" if intable else "text"
        if EM in p_.text:
            issues.append(f"{where}: em dash in '{p_.text[:50]}'")
        m = PLACEHOLDER.search(p_.text)
        if m:
            issues.append(f"{where}: placeholder '{m.group(0)}' in '{p_.text[:50]}'")
        to_confirm += [c.group(0) for c in TO_CONFIRM.finditer(p_.text)]  # asked for by the doc skill: not an issue
    tag = [p_.text for p_ in doc.paragraphs[:4] if p_.style.name in ("Title", "Subtitle")]
    tag += [c.text for t in doc.tables[:1] for row in t.rows for c in row.cells]
    tag += next((p_.text for p_ in doc.paragraphs if _level(p_) == 1), "")
    if MEMO_TAG.search(" ".join(tag)):
        first = next(((i, p_) for i, p_ in enumerate(doc.paragraphs, 1)
                      if p_.text.strip() and _level(p_) is None), None)
        if first and not DECISION.search(first[1].text):
            issues.append(f"para {first[0]}: memo opens without the bottom line; put the recommendation or the ask in the first paragraph")
        tail = _tail(doc)
        if m := WEAK_ASK.search(tail):
            issues.append(f"closing line: weak ask '{m.group(0)}'; ask for one thing by one date")
        if any(_level(p_) == 1 for p_ in doc.paragraphs) and not WHEN.search(tail):  # a memo with no sections has no close to date
            issues.append("closing section: no date or time; say when the reader has to decide")
    for j, t in enumerate(doc.tables, 1):
        if len(t.rows) < 2 or len(t.columns) < 2:
            continue  # callouts are one-cell tables
        r0 = t.rows[0]
        hdr = r0._tr.trPr is not None and r0._tr.trPr.find(qn("w:tblHeader")) is not None
        bold = all(r.bold for c in r0.cells for pp in c.paragraphs for r in pp.runs if r.text.strip())
        if not hdr and not bold:
            issues.append(f"table {j}: no header row")
    pages, how = _pages(p, root, words)
    return {"ok": not issues, "pages": pages, "pages_from": how, "issues": issues, "to_confirm": to_confirm[:20]}


def render(path, root=None, timeout=120) -> dict:
    r = _render(path, root, timeout=timeout, prefix="page")
    if len(r.get("pngs") or []) > 1:
        full = _full(r["pngs"][-1])
        r["last_page"] = f"{full:.0%} full" + (". If they asked for a number of pages, fill it to at least three quarters: add what was left out, or a bigger chart" if full < 0.7 else "")
    return r


def _full(png) -> float:
    """How far down the page its content goes, without the header and footer."""
    from PIL import Image, ImageOps
    with Image.open(png) as im:
        g = im.convert("L"); w, h = g.size
        top, end = round(h * 0.08), round(h * 0.92)
        box = ImageOps.invert(g.crop((0, top, w, end))).point(lambda v: 255 if v > 24 else 0).getbbox()
    return box[3] / (end - top) if box else 0.0


# ---------- import ----------

def _md(p):
    out = []
    for r in p.runs:
        t = r.text
        if not t.strip():
            out.append(t)
        elif r.bold:
            out.append(f"**{t}**")
        elif r.italic:
            out.append(f"*{t}*")
        else:
            out.append(t)
    return "".join(out).replace("****", "")


def doc_import(path, root=None) -> dict:
    p = safe(path, root)
    if not p.is_file() or p.suffix.lower() != ".docx":
        raise ValueError(f"not a .docx: {path}")
    base = Path(root).resolve() if root is not None else p.parent
    doc = Document(str(p))
    imgdir = base / ".luma" / "import" / p.stem
    spec = {"title": doc.core_properties.title or "", "theme": "warm", "page": "A4", "blocks": []}
    if doc.core_properties.author:
        spec["author"] = doc.core_properties.author
    bl, dropped, nimg = spec["blocks"], [], 0
    if any(pp.text.strip() for s in doc.sections for pp in s.header.paragraphs):
        dropped.append("page header text")
    for el in doc.element.body.iterchildren():
        if el.tag == qn("w:tbl"):
            t = Table(el, doc)
            inside = {pp.style.name: pp.text.strip() for r in t.rows for c in r.cells for pp in c.paragraphs}
            if "Title" in inside:  # the cover, already read as title and author
                spec["title"] = spec["title"] or inside["Title"]
                if inside.get("Subtitle"):
                    spec["subtitle"] = inside["Subtitle"]
                continue
            cells = [[c.text.strip() for c in r.cells] for r in t.rows]
            if len(cells) == 1 and len(cells[0]) == 1:
                lines = [x for x in cells[0][0].split("\n") if x.strip()]
                if lines:
                    b = {"type": "callout", "text": " ".join(lines[1:]) or lines[0]}
                    if len(lines) > 1:
                        b["title"] = lines[0]
                    bl.append(b)
            elif cells and len(cells) > 1:
                w = len(cells[0])
                bl.append({"type": "table", "columns": cells[0],
                           "rows": [(r + [""] * w)[:w] for r in cells[1:]]})
            continue
        if el.tag != qn("w:p"):
            continue
        para = Paragraph(el, doc)
        name = para.style.name if para.style is not None else ""
        txt = _md(para).strip()
        for blip in el.xpath(".//a:blip"):
            rid = blip.get(qn("r:embed"))
            part = doc.part.related_parts.get(rid)
            if part is None:
                continue
            nimg += 1
            imgdir.mkdir(parents=True, exist_ok=True)
            f = imgdir / f"img-{nimg}{Path(part.partname).suffix}"
            f.write_bytes(part.blob)
            bl.append({"type": "image", "path": str(f.relative_to(base))})
        if el.xpath('.//w:instrText[contains(., "TOC")]'):
            bl.append({"type": "toc"})
            continue
        if name.lower().startswith("toc "):
            continue  # the rest of the contents list
        if el.xpath('.//w:br[@w:type="page"]'):
            bl.append({"type": "pagebreak"})
        if not txt:
            continue
        m = re.match(r"Heading (\d)", name)
        list_kind = "numbered" if "Number" in name else "bullets" if ("List" in name or el.xpath("./w:pPr/w:numPr")) \
            else None
        if name == "Title" and not spec["title"]:
            spec["title"] = para.text.strip()
        elif name == "Title":
            if spec["title"] != para.text.strip():
                bl.append({"type": "heading", "level": 1, "text": para.text.strip()})
        elif name == "Subtitle" and "subtitle" not in spec:
            spec["subtitle"] = para.text.strip()
        elif m:
            bl.append({"type": "heading", "level": min(int(m.group(1)), 3), "text": para.text.strip()})
        elif list_kind:
            if bl and bl[-1]["type"] == list_kind:
                bl[-1]["items"].append(txt)
            else:
                bl.append({"type": list_kind, "items": [txt]})
        elif "Quote" in name:
            bl.append({"type": "quote", "text": para.text.strip()})
        elif name == "Caption" and bl and bl[-1]["type"] == "image":
            bl[-1]["caption"] = para.text.strip()
        else:
            bl.append({"type": "para", "text": txt})
    spec["title"] = spec["title"] or p.stem
    if not bl:
        bl.append({"type": "para", "text": "(empty document)"})
    out = p.with_name(f"{p.stem}.doc.json")
    out.write_text(json.dumps(spec, indent=1, ensure_ascii=False))
    counts = {}
    for b in bl:
        counts[b["type"]] = counts.get(b["type"], 0) + 1
    return {"path": str(out), "title": spec["title"], "blocks": counts, "dropped": dropped}


# ---------- revise (tracked changes) ----------

def _stories(doc):
    """Every paragraph someone can read: the body with its tables and text boxes, then headers and footers."""
    parts = [doc._body]
    for s in doc.sections:
        parts += [h for h in (s.header, s.footer, s.first_page_header, s.first_page_footer, s.even_page_header,
                              s.even_page_footer) if not h.is_linked_to_previous]
    for part in parts:
        for p in part._element.iter(qn("w:p")):
            yield Paragraph(p, part), part is parts[0]


def revise(path, out_path, changes, author="LumaCode", root=None, track=True) -> dict:
    """Replace exact text, as tracked changes or, with track=False, plainly. A change with all: true does every match."""
    p = safe(path, root)
    if not p.is_file():
        raise ValueError(f"not found: {path}")
    out = safe(out_path, root) if out_path else p
    if out.suffix.lower() != ".docx":
        raise ValueError("out_path must end in .docx")
    if not isinstance(changes, list) or not changes:
        raise ValueError("changes must be a non-empty list of {find, replace, comment?, all?}")
    for ch in changes:
        if not isinstance(ch, dict) or not isinstance(ch.get("find"), str) or not ch["find"]:
            raise ValueError("each change needs non-empty 'find' text")
    doc = Document(str(p))
    ids = iter(range(9001, 99999))
    date = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    applied, not_found, replaced = [], [], 0
    paras = list(_stories(doc))

    def change(para, at: int, find: str, rep: str):
        """Replace the match at character `at` of the paragraph's runs. Returns the run a comment can hang on."""
        left, hits, pos = len(find), [], 0
        for run in para.runs:
            n = len(run.text)
            a, b = max(at - pos, 0), min(at + left - pos, n)
            if a < b:
                hits.append((run, a, b))
            pos += n

        def piece(like, text, deleted=False):
            r = OxmlElement("w:r")
            if like._r.rPr is not None:
                r.append(deepcopy(like._r.rPr))
            if deleted:
                d = OxmlElement("w:delText")
                d.text = text
                d.set(qn("xml:space"), "preserve")
                r.append(d)
            else:
                Run(r, para).text = text  # turns tabs and line breaks back into Word's own
            return r

        def mark(tag, r):
            w = OxmlElement(tag)
            w.set(qn("w:id"), str(next(ids)))
            w.set(qn("w:author"), author)
            w.set(qn("w:date"), date)
            w.append(r)
            return w

        target, gone = None, []
        for k, (run, a, b) in enumerate(hits):
            text, new = run.text, []
            if a:
                new.append(piece(run, text[:a]))
            if track:
                gone.append(piece(run, text[a:b], deleted=True))
            if k == len(hits) - 1:
                if gone:
                    new.append(mark("w:del", gone[0]))
                    new[-1].extend(gone[1:])
                    target = gone[0]
                if rep:
                    target = piece(hits[0][0], rep)
                    new.append(mark("w:ins", target) if track else target)
                if b < len(text):
                    new.append(piece(run, text[b:]))
            for e in new:
                run._r.addprevious(e)
            run._r.getparent().remove(run._r)
        return target

    for ch in changes:
        find, rep, done = ch["find"], ch.get("replace") or "", 0
        for para, in_body in paras:
            at = 0
            while (at := "".join(r.text for r in para.runs).find(find, at)) >= 0:
                target = change(para, at, find, rep)
                if not done and ch.get("comment") and target is not None and in_body:
                    doc.add_comment(Run(target, para), text=str(ch["comment"]), author=author, initials=author[:2])
                done += 1
                at += 0 if track else len(rep)  # a tracked change is no longer among the paragraph's plain runs
                if ch.get("all") is not True:
                    break
            if done and ch.get("all") is not True:
                break
        (applied if done else not_found).append(find)
        replaced += done
    if not applied:
        return {"path": str(p), "applied": applied, "not_found": not_found, "replaced": 0, "note": "nothing matched, so nothing was written"}
    kept = keep.backup(out, root)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".luma-", suffix=".docx", dir=out.parent)
    os.close(fd)
    try:
        doc.save(tmp)
        shutil.copymode(p, tmp)
        os.replace(tmp, out)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return {"path": str(out), "applied": applied, "not_found": not_found, "replaced": replaced,
            **({"backup": str(kept)} if kept else {})}
