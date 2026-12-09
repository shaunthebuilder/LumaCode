"""JSON spec -> Word document (python-docx), plus lint, render, import and tracked-change revision.

Built-in styles (Title, Heading 1-3, List Bullet, List Number, Quote, Table Grid) are restyled with the
deck themes so Word's navigation pane and TOC work. Fonts: Georgia headings, Calibri 11 pt body."""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from docx import Document
from docx.enum.section import WD_ORIENT  # noqa: F401  (kept for callers that want landscape later)
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor
from docx.table import Table
from docx.text.paragraph import Paragraph
from docx.text.run import Run

from .deck import EM, col_shares, pick_row, THEMES as _DECK_THEMES, render as _render, safe

HEAD, BODY = "Georgia", "Calibri"
THEMES = {k: _DECK_THEMES[k] for k in ("warm", "cool", "mono")}
PAGES = {"A4": (Cm(21.0), Cm(29.7)), "Letter": (Inches(8.5), Inches(11))}
MARGIN = Cm(2.54)
BLOCKS = ("heading", "para", "bullets", "numbered", "table", "callout", "quote", "image", "pagebreak", "toc")
TONES = {"info": 2, "note": 1, "success": 1, "warn": 0, "warning": 0, "risk": 0}
PLACEHOLDER = re.compile(r"TODO|XXX|lorem|\[to confirm", re.I)
INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*\s][^*]*\*)")


def _rgb(h: str) -> RGBColor:
    return RGBColor.from_string(h.lstrip("#").upper())


# ---------- validation ----------

def _need(cond, where, msg):
    if not cond:
        raise ValueError(f"{where}: {msg}")


def validate(spec: dict) -> None:
    _need(isinstance(spec, dict), "spec", "must be a JSON object")
    _need(isinstance(spec.get("title"), str) and spec["title"].strip(), "spec", "needs a 'title'")
    _need(spec.get("theme", "warm") in THEMES, "spec", f"theme must be one of {', '.join(THEMES)}")
    _need(spec.get("page", "A4") in PAGES, "spec", "page must be A4 or Letter")
    bl = spec.get("blocks")
    _need(isinstance(bl, list) and bl, "spec", "'blocks' must be a non-empty list")
    for i, b in enumerate(bl, 1):
        t = b.get("type") if isinstance(b, dict) else None
        where = f"block {i} ({t})"
        _need(t in BLOCKS, f"block {i}", f"type must be one of {', '.join(BLOCKS)}")
        def txt(k):
            _need(isinstance(b.get(k), str) and b[k].strip(), where, f"'{k}' must be text")
        if t == "heading":
            txt("text")
            _need(b.get("level", 1) in (1, 2, 3), where, "level must be 1, 2 or 3")
        elif t in ("para", "callout", "quote"):
            txt("text")
        elif t in ("bullets", "numbered"):
            it = b.get("items")
            _need(isinstance(it, list) and it and all(isinstance(x, str) for x in it), where,
                  "'items' must be a non-empty list of text")
        elif t == "table":
            cols, rows = b.get("columns"), b.get("rows")
            _need(isinstance(cols, list) and cols, where, "'columns' must be a non-empty list")
            _need(isinstance(rows, list) and rows, where, "'rows' must be a non-empty list")
            for j, r in enumerate(rows, 1):
                _need(isinstance(r, list) and len(r) == len(cols), where,
                      f"row {j} has {len(r) if isinstance(r, list) else '?'} cells for {len(cols)} columns")
            pick_row(b.get("highlight_row"), [r[0] for r in rows], where)
        elif t == "image":
            txt("path")


# ---------- styling helpers ----------

def _font(style, name, size=None, color=None, bold=None, italic=None):
    f = style.font
    f.name = name
    rf = style.element.get_or_add_rPr().find(qn("w:rFonts"))
    if rf is not None:  # theme fonts override explicit ones; drop them
        for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            rf.attrib.pop(qn(a), None)
    if size:
        f.size = Pt(size)
    if color is not None:
        f.color.rgb = color
    if bold is not None:
        f.bold = bold
    if italic is not None:
        f.italic = italic


def _shade(cell, hexcolor):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear"), shd.set(qn("w:color"), "auto"), shd.set(qn("w:fill"), hexcolor.lstrip("#"))
    tcPr.append(shd)


def _borders(cell, left_hex):
    tcPr = cell._tc.get_or_add_tcPr()
    b = OxmlElement("w:tcBorders")
    for side in ("top", "left", "bottom", "right"):
        e = OxmlElement(f"w:{side}")
        if side == "left":
            e.set(qn("w:val"), "single"), e.set(qn("w:sz"), "24"), e.set(qn("w:color"), left_hex.lstrip("#"))
        else:
            e.set(qn("w:val"), "nil")
        b.append(e)
    tcPr.append(b)


def _inline(p, text, bold=False, color=None):
    for part in INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            r = p.add_run(part[2:-2]); r.bold = True
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            r = p.add_run(part[1:-1]); r.italic = True
        else:
            r = p.add_run(part)
        if bold:
            r.bold = True
        if color is not None:
            r.font.color.rgb = color


def _rpr(size=None, color=None):
    rp = OxmlElement("w:rPr")
    if color is not None:
        e = OxmlElement("w:color"); e.set(qn("w:val"), str(color)); rp.append(e)
    if size is not None:
        for tag in ("w:sz", "w:szCs"):
            e = OxmlElement(tag); e.set(qn("w:val"), str(int(size * 2))); rp.append(e)
    return rp


def _field(p, instr, placeholder="1", size=None, color=None):
    """A complex field; size/color style every run so the field matches its surrounding text."""
    def fc(kind):
        r = OxmlElement("w:r")
        if size is not None or color is not None:
            r.append(_rpr(size, color))
        e = OxmlElement("w:fldChar"); e.set(qn("w:fldCharType"), kind); r.append(e)
        return r
    def run():
        r = OxmlElement("w:r")
        if size is not None or color is not None:
            r.append(_rpr(size, color))
        return r
    p._p.append(fc("begin"))
    r = run(); it = OxmlElement("w:instrText"); it.set(qn("xml:space"), "preserve"); it.text = instr
    r.append(it); p._p.append(r)
    p._p.append(fc("separate"))
    r = run(); t = OxmlElement("w:t"); t.text = placeholder; r.append(t); p._p.append(r)
    p._p.append(fc("end"))


class Ctx:
    def __init__(self, spec, root):
        self.spec, self.root = spec, Path(root)
        self.t = THEMES[spec.get("theme", "warm")]

    def c(self, k):
        return _rgb(self.t[k])

    def acc(self, i):
        a = self.t["accents"]
        return a[i % len(a)]


def _setup(doc, c, spec):
    sec = doc.sections[0]
    sec.page_width, sec.page_height = PAGES[spec.get("page", "A4")]
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = MARGIN
    st = doc.styles
    _font(st["Normal"], BODY, 11, c.c("ink"))
    st["Normal"].paragraph_format.widow_control = True
    _font(st["Title"], HEAD, 26, c.c("ink"))
    _font(st["Subtitle"], BODY, 13, c.c("muted"), italic=False)
    for lvl, size, col in ((1, 16, _rgb(c.acc(0))), (2, 13, c.c("ink")), (3, 11.5, c.c("muted"))):
        _font(st[f"Heading {lvl}"], HEAD, size, col, bold=True)
    for n in ("List Bullet", "List Number", "Caption"):
        _font(st[n], BODY, 11 if n != "Caption" else 9, c.c("ink") if n != "Caption" else c.c("muted"))
    _font(st["Quote"], HEAD, 12, c.c("ink"), italic=True)
    fp = sec.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    muted = c.c("muted")
    for part in ("Page ", "PAGE", " of ", "NUMPAGES"):
        if part.isupper():
            _field(fp, part, size=9, color=str(muted))
        else:
            r = fp.add_run(part); r.font.size = Pt(9); r.font.color.rgb = muted
    _title_rule(st["Title"], c.acc(0))
    upd = OxmlElement("w:updateFields"); upd.set(qn("w:val"), "true")  # Word refreshes TOC/fields on open
    doc.settings.element.append(upd)


def _title_rule(style, hexcolor):
    """Recolour the Title style's bottom rule (Word's default is blue 4F81BD) to the theme accent."""
    pPr = style.element.get_or_add_pPr()
    bdr = pPr.find(qn("w:pBdr"))
    if bdr is None:
        bdr = OxmlElement("w:pBdr"); pPr.append(bdr)
    bot = bdr.find(qn("w:bottom"))
    if bot is None:
        bot = OxmlElement("w:bottom"); bdr.append(bot)
    bot.set(qn("w:val"), "single"), bot.set(qn("w:sz"), "8"), bot.set(qn("w:space"), "4")
    bot.set(qn("w:color"), hexcolor.lstrip("#"))


def _tint(hexcolor, k=0.45):
    """Mix a colour toward white; k is how much of the colour is kept."""
    h = hexcolor.lstrip("#")
    return "".join(f"{round(int(h[i:i + 2], 16) * k + 255 * (1 - k)):02X}" for i in (0, 2, 4))


def _table_look(tb, line_hex):
    """Light theme-coloured grid (4 eighth-points) and roomy cell padding."""
    tblPr = tb._tbl.tblPr
    for tag in ("w:tblBorders", "w:tblCellMar"):
        old = tblPr.find(qn(tag))
        if old is not None:
            tblPr.remove(old)
    b = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        e = OxmlElement(f"w:{side}")
        e.set(qn("w:val"), "single"), e.set(qn("w:sz"), "4"), e.set(qn("w:space"), "0")
        e.set(qn("w:color"), line_hex.lstrip("#"))
        b.append(e)
    tblPr.append(b)
    m = OxmlElement("w:tblCellMar")
    for side, tw in (("top", 60), ("left", 100), ("bottom", 60), ("right", 100)):
        e = OxmlElement(f"w:{side}"); e.set(qn("w:w"), str(tw)); e.set(qn("w:type"), "dxa"); m.append(e)
    tblPr.append(m)


def _restart_numbering(doc, para):
    """Give this list a fresh w:num on the List Number abstract numbering, starting at 1. Returns numId."""
    numbering = doc.part.numbering_part.element
    style_num = doc.styles["List Number"].element.xpath("./w:pPr/w:numPr/w:numId/@w:val")
    abs_id = None
    if style_num:
        abs_id = numbering.xpath(f'./w:num[@w:numId="{style_num[0]}"]/w:abstractNumId/@w:val')
    if not abs_id:
        return None
    ids = [int(x) for x in numbering.xpath("./w:num/@w:numId")]
    new_id = max(ids + [0]) + 1
    num = OxmlElement("w:num"); num.set(qn("w:numId"), str(new_id))
    a = OxmlElement("w:abstractNumId"); a.set(qn("w:val"), abs_id[0]); num.append(a)
    ov = OxmlElement("w:lvlOverride"); ov.set(qn("w:ilvl"), "0")
    so = OxmlElement("w:startOverride"); so.set(qn("w:val"), "1"); ov.append(so); num.append(ov)
    numbering.append(num)
    return new_id


def _set_num(para, num_id):
    pPr = para._p.get_or_add_pPr()
    numPr = OxmlElement("w:numPr")
    il = OxmlElement("w:ilvl"); il.set(qn("w:val"), "0"); numPr.append(il)
    ni = OxmlElement("w:numId"); ni.set(qn("w:val"), str(num_id)); numPr.append(ni)
    pPr.append(numPr)


def _table(doc, c, b, usable):
    cols, rows = b["columns"], b["rows"]
    tb = doc.add_table(rows=len(rows) + 1, cols=len(cols))
    tb.style = doc.styles["Table Grid"]
    tb.autofit = False
    _table_look(tb, c.t["line"])
    shares = col_shares(cols, rows)
    ws = [int(usable * s) for s in shares]
    ws[-1] = int(usable) - sum(ws[:-1])
    for k, col in enumerate(tb.columns):
        col.width = ws[k]
    for k, gc in enumerate(tb._tbl.tblGrid.findall(qn("w:gridCol"))):
        gc.set(qn("w:w"), str(int(ws[k] / 635)))
    hl = pick_row(b.get("highlight_row"), [r[0] for r in rows])
    for ri, row in enumerate(tb.rows):
        trPr = row._tr.get_or_add_trPr()
        trPr.append(OxmlElement("w:cantSplit"))
        if ri == 0:
            trPr.append(OxmlElement("w:tblHeader"))
        for k, cell in enumerate(row.cells):
            cell.width = ws[k]
            p = cell.paragraphs[0]
            if ri == 0:
                _shade(cell, c.acc(0))
                _inline(p, str(cols[k]), bold=True, color=RGBColor(0xFF, 0xFF, 0xFF))
            else:
                if ri % 2 == 0:
                    _shade(cell, _tint(c.t["line"], 0.7))
                hot = hl == ri - 1
                _inline(p, str(rows[ri - 1][k]), bold=hot, color=_rgb(c.acc(0)) if hot else None)
    doc.add_paragraph()


def _callout(doc, c, b, usable):
    tb = doc.add_table(rows=1, cols=1)
    tb.autofit = False
    cell = tb.cell(0, 0)
    cell.width = usable
    col = c.acc(TONES.get(b.get("tone", "info"), 0))
    _borders(cell, col)
    _shade(cell, c.t["card"])
    p = cell.paragraphs[0]
    if b.get("title"):
        r = p.add_run(b["title"]); r.bold = True; r.font.color.rgb = _rgb(col)
        p = cell.add_paragraph()
    _inline(p, b["text"])
    doc.add_paragraph()


def build(spec_path, out_path, root=None) -> dict:
    sp = safe(spec_path, root)
    if not sp.is_file():
        raise ValueError(f"spec not found: {spec_path}")
    try:
        spec = json.loads(sp.read_text())
    except json.JSONDecodeError as e:
        raise ValueError(f"spec is not valid JSON: {e}") from None
    validate(spec)
    out = safe(out_path, root)
    if out.suffix.lower() != ".docx":
        raise ValueError("out_path must end in .docx")
    c = Ctx(spec, root if root is not None else sp.parent)
    doc = Document()
    _setup(doc, c, spec)
    sec = doc.sections[0]
    usable = sec.page_width - 2 * MARGIN
    doc.core_properties.title = spec["title"]
    if spec.get("author"):
        doc.core_properties.author = spec["author"]
    doc.add_paragraph(spec["title"], style="Title")
    if spec.get("subtitle"):
        doc.add_paragraph(spec["subtitle"], style="Subtitle")
    meta = " | ".join(x for x in (spec.get("author"), spec.get("date")) if x)
    if meta:
        r = doc.add_paragraph().add_run(meta); r.font.color.rgb = c.c("muted"); r.font.size = Pt(10)
    warnings = []
    for i, b in enumerate(spec["blocks"], 1):
        t = b["type"]
        if t == "heading":
            doc.add_paragraph(b["text"], style=f"Heading {b.get('level', 1)}").paragraph_format.keep_with_next = True
        elif t == "para":
            _inline(doc.add_paragraph(), b["text"])
        elif t in ("bullets", "numbered"):
            num_id = _restart_numbering(doc, None) if t == "numbered" else None
            for it in b["items"]:
                p = doc.add_paragraph(style="List Bullet" if t == "bullets" else "List Number")
                if num_id is not None:
                    _set_num(p, num_id)
                _inline(p, it)
        elif t == "table":
            if doc.paragraphs:
                doc.paragraphs[-1].paragraph_format.keep_with_next = True
            _table(doc, c, b, usable)
        elif t == "callout":
            _callout(doc, c, b, usable)
        elif t == "quote":
            _inline(doc.add_paragraph(style="Quote"), b["text"])
            if b.get("by"):
                p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                r = p.add_run(b["by"]); r.font.color.rgb = c.c("muted"); r.font.size = Pt(10)
        elif t == "image":
            p = safe(b["path"], c.root)
            if not p.is_file():
                raise ValueError(f"block {i} (image): file not found: {b['path']}")
            w = min(Inches(float(b.get("width_in") or 6)), usable)
            doc.add_picture(str(p), width=w)
            doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
            if b.get("caption"):
                doc.add_paragraph(b["caption"], style="Caption")
        elif t == "pagebreak":
            doc.add_page_break()
        elif t == "toc":
            p = doc.add_paragraph()
            _field(p, 'TOC \\o "1-3" \\h \\z \\u', "Table of contents: Word fills this in when the file opens.")
            r = doc.add_paragraph().add_run("If the contents look empty, right-click and choose Update Field.")
            r.italic = True; r.font.size = Pt(9); r.font.color.rgb = c.c("muted")
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return {"path": str(out), "blocks": len(spec["blocks"]), "warnings": warnings}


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
    issues, empties, prev, words = [], 0, 0, 0
    for i, p_ in enumerate(doc.paragraphs, 1):
        txt = p_.text
        words += len(txt.split())
        lvl = _level(p_)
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
        elif txt.strip() and p_.runs and all(r.bold for r in p_.runs if r.text.strip()) and len(txt) < 80 \
                and not txt.rstrip().endswith((".", ":")):
            issues.append(f"para {i}: bold body text that looks like a heading; use a heading style: '{txt[:40]}'")
    for k, (p_, intable) in enumerate(_all_paras(doc), 1):
        where = "table text" if intable else "text"
        if EM in p_.text:
            issues.append(f"{where}: em dash in '{p_.text[:50]}'")
        m = PLACEHOLDER.search(p_.text)
        if m:
            issues.append(f"{where}: placeholder '{m.group(0)}' in '{p_.text[:50]}'")
    for j, t in enumerate(doc.tables, 1):
        if len(t.rows) < 2 or len(t.columns) < 2:
            continue  # callouts are one-cell tables
        r0 = t.rows[0]
        hdr = r0._tr.trPr is not None and r0._tr.trPr.find(qn("w:tblHeader")) is not None
        bold = all(r.bold for c in r0.cells for pp in c.paragraphs for r in pp.runs if r.text.strip())
        if not hdr and not bold:
            issues.append(f"table {j}: no header row")
    pages, how = _pages(p, root, words)
    return {"ok": not issues, "pages": pages, "pages_from": how, "issues": issues}


def render(path, root=None, timeout=120) -> dict:
    return _render(path, root, timeout=timeout, prefix="page")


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

def revise(path, out_path, changes, author="LumaCode", root=None) -> dict:
    p = safe(path, root)
    if not p.is_file():
        raise ValueError(f"not found: {path}")
    out = safe(out_path, root)
    if out.suffix.lower() != ".docx":
        raise ValueError("out_path must end in .docx")
    if not isinstance(changes, list) or not changes:
        raise ValueError("changes must be a non-empty list of {find, replace, comment?}")
    doc = Document(str(p))
    ids = iter(range(9001, 99999))
    date = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    applied, not_found = [], []
    paras = [pp for pp, _ in _all_paras(doc)]
    for ch in changes:
        if not isinstance(ch, dict) or not isinstance(ch.get("find"), str) or not ch["find"]:
            raise ValueError("each change needs non-empty 'find' text")
        find, rep = ch["find"], ch.get("replace") or ""
        para = next((pp for pp in paras if find in "".join(r.text for r in pp.runs)), None)
        if para is None:
            not_found.append(find)
            continue
        run = next((r for r in para.runs if find in r.text), None)
        if run is None:
            # min: text spans runs, so merge the paragraph's runs into the first; later runs' formatting is lost
            runs = para.runs
            runs[0].text = "".join(r.text for r in runs)
            for r in runs[1:]:
                r._r.getparent().remove(r._r)
            run = runs[0]
        r, txt = run._r, run.text
        i = txt.index(find)
        before, after = txt[:i], txt[i + len(find):]

        def mk(text, tag="w:t"):
            nr = deepcopy(r)
            for kid in list(nr):
                if kid.tag != qn("w:rPr"):
                    nr.remove(kid)
            t = OxmlElement(tag); t.text = text; t.set(qn("xml:space"), "preserve"); nr.append(t)
            return nr

        def wrap(tag, child):
            w = OxmlElement(tag)
            w.set(qn("w:id"), str(next(ids))), w.set(qn("w:author"), author), w.set(qn("w:date"), date)
            w.append(child)
            return w

        new, target = [], None
        if before:
            new.append(mk(before))
        dr = mk(find, "w:delText")
        new.append(wrap("w:del", dr))
        if rep:
            target = mk(rep)
            new.append(wrap("w:ins", target))
        if after:
            new.append(mk(after))
        anchor = r
        for e in new:
            anchor.addnext(e)
            anchor = e
        r.getparent().remove(r)
        if ch.get("comment"):
            doc.add_comment(Run(target if target is not None else dr, para), text=str(ch["comment"]),
                            author=author, initials=author[:2])
        applied.append(find)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return {"path": str(out), "applied": applied, "not_found": not_found}
