"""JSON spec -> conservative 16:9 PowerPoint deck (python-pptx), plus a lint check and a soffice render.

Only plain shapes, text boxes, straight lines, native tables and charts, and pictures: PowerPoint repair loops came
from fancier ones. slides.py draws the layouts, theme.py owns colours and fonts, figures.py the diagrams."""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Emu, Inches, Pt

from . import canvas, figures, keep, scene, slides, spec_json, theme, xlsx_calc

MIN_PT = 12
W, H = 13.333, 7.5
LAYOUTS = (*slides.FULL, *slides.CONTENT, *slides.FIGURES)
NON_CONTENT = set(slides.FULL)
CHARTS = slides.CHARTS
CHART_TYPES = (*CHARTS, "waterfall")
TABLE_TONES = tuple(slides.TONES)
EM = "—"
EXTRAS = ("footer", "number", "marker", "unit")  # text our layouts add around the owner's words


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


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


SENTENCES = ("title", "subtitle", "hook", "text", "wonder", "support", "takeaway", "kicker", "caption", "notes")


def _tidy(t: str) -> str:
    t = t.strip()
    return t[:1].upper() + t[1:] if re.match(r"[a-z][a-z' ]", t) else t


def tidy(spec) -> None:
    """Small slips of the pen: a stray space, a sentence that starts with a small letter. Names such as iPhone and mRNA stay."""
    for s in (spec.get("slides") if isinstance(spec, dict) else None) or []:
        for k in SENTENCES if isinstance(s, dict) else ():
            if isinstance(s.get(k), str):
                s[k] = _tidy(s[k])
            elif k == "text":
                for i in s.get("items") if isinstance(s.get("items"), list) else ():
                    if isinstance(i, dict) and isinstance(i.get("text"), str):
                        i["text"] = _tidy(i["text"])


def validate(spec: dict) -> None:
    _need(isinstance(spec, dict), "spec", "must be a JSON object")
    _need(isinstance(spec.get("title"), str) and spec["title"].strip(), "spec", "needs a 'title'")
    _need(spec.get("theme", theme.DEFAULT) in theme.THEMES, "spec", f"theme must be one of {', '.join(theme.PRIMARY)}, or night or day for a picture-led deck")
    pages = spec.get("slides")
    _need(spec.get("backdrop") in (None, "stars"), "spec", "backdrop is \"stars\" or left out")
    grounds = theme.DEEPS if spec.get("theme") == "night" else theme.GROUNDS
    _need(spec.get("ground") in (None, *grounds), "spec", f"with this theme, ground is one of {', '.join(grounds)}")
    _need(isinstance(pages, list) and pages, "spec", "'slides' must be a non-empty list")
    for i, s in enumerate(pages, 1):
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
        for k in ("subtitle", "kicker", "source", "notes", "takeaway", "support", "caption", "contact", "ask", "hook", "text", "wonder", "credit") if lay not in ("statement", "quote") else ("notes",):
            txt(k, req=False)
        if lay in slides.FIGURES:
            figures.validate({**{k: v for k, v in s.items() if k != "title"}, "kind": lay}, where)
        elif lay == "bullets":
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
                _need(k.get("good") in (None, True, False), where, "'good' is true or false")
                tr = k.get("trend")
                _need(tr is None or isinstance(tr, list) and len(tr) >= 3 and all(_number(v) for v in tr), where,
                      "'trend' needs 3 or more numbers")
        elif lay == "chart":
            _need(s.get("type") in CHART_TYPES, where, f"'type' must be one of {', '.join(CHART_TYPES)}")
            cats = s.get("categories")
            _need(isinstance(cats, list) and cats, where, "'categories' must be a non-empty list")
            ser = s.get("series")
            _need(isinstance(ser, list) and ser, where, "'series' must be a non-empty list of {name, values}")
            for se in ser:
                _need(isinstance(se, dict) and isinstance(se.get("values"), list), where, "each series needs name and values")
                nm = se.get("name", "?")
                _need(len(se["values"]) == len(cats), where,
                      f"series '{nm}' has {len(se['values'])} values for {len(cats)} categories")
                _need(all(_number(v) for v in se["values"]), where, f"series '{nm}' values must be numbers")
            if s["type"] in ("pie", "waterfall"):
                _need(len(ser) == 1, where, f"a {s['type']} chart takes exactly one series")
            if s["type"] == "waterfall":
                tot = s.get("totals")
                names = {str(v).lower() for v in cats}
                _need(tot is None or isinstance(tot, list) and {str(t).lower() for t in tot} <= names, where,
                      "'totals' must list categories whose value is a level, not a change")
                try:
                    slides.bridge(s)
                except ValueError as e:
                    raise ValueError(f"{where}: {e}") from None
            pick_row(s.get("highlight"), cats, where, "highlight")
        elif lay == "table":
            cols, rows = s.get("columns"), s.get("rows")
            _need(isinstance(cols, list) and cols, where, "'columns' must be a non-empty list")
            _need(isinstance(rows, list) and rows, where, "'rows' must be a non-empty list")
            for j, r in enumerate(rows, 1):
                _need(isinstance(r, list) and len(r) == len(cols), where,
                      f"row {j} has {len(r) if isinstance(r, list) else '?'} cells for {len(cols)} columns")
                for v in r:
                    _need(not isinstance(v, (dict, list)) or isinstance(v, dict) and "text" in v
                          and v.get("tone", "neutral") in TABLE_TONES, where,
                          f"row {j}: a cell is text or {{text, tone}} with tone {', '.join(TABLE_TONES)}")
            pick_row(s.get("highlight_row"), [slides._text_of(r[0]) for r in rows], where)
        elif lay == "image":
            txt("path")
        elif lay == "scene" or lay == "cover" and s.get("draw"):
            txt("draw")
            _need(isinstance(spec.get("scenes"), str), "spec", "'scenes' must name the .js file with the X.scene(...) calls that 'draw' refers to")
            _need(s.get("side") in (None, "left", "right"), where, "'side' (where the words go) is left or right")
            v = s.get("facts") or []
            _need(isinstance(v, list) and len(v) <= 2 and all(isinstance(i, dict) and all(str(i.get(q) or "").strip() for q in ("value", "label")) for i in v), where, "'facts' is up to 2 {value, label}")
        elif lay in ("cover", "photo"):
            txt("path")
            _need(s.get("side") in (None, "left", "right", "bottom" if lay == "cover" else None), where, "'side' (where the words go) is left or right")
            _need(s.get("frame") in (None, *scene.FRAMES), where, f"'frame' is {', '.join(scene.FRAMES)}")
            for k, most, keys in (("facts", 4, ("value", "label")), ("insets", 3, ("path",))):
                v = s.get(k) or []
                _need(isinstance(v, list) and len(v) <= most and all(isinstance(i, dict) and all(str(i.get(q) or "").strip() for q in keys) for i in v),
                      where, f"'{k}' is up to {most} {{{', '.join(keys)}}}")
        elif lay == "gallery":
            v = s.get("items")
            _need(isinstance(v, list) and 3 <= len(v) <= 4 and all(isinstance(i, dict) and all(str(i.get(q) or "").strip() for q in ("path", "title", "text")) for i in v), where, "'items' is 3 or 4 {path, title, text}, each with its own picture")
        elif lay == "timeline":
            st = s.get("steps")
            _need(isinstance(st, list) and 3 <= len(st) <= 6, where, "'steps' needs 3-6 {label, text}")
            for k in st:
                _need(isinstance(k, dict) and isinstance(k.get("label"), str), where, "each step needs a 'label'")
                _need(k.get("state") in (None, "done", "active", "todo"), where, "'state' is done, active or todo")
        elif lay == "summary":
            rs = s.get("reasons")
            _need(isinstance(rs, list) and 2 <= len(rs) <= 4, where, "'reasons' needs 2-4 {head, text}")
            for k in rs:
                _need(isinstance(k, dict) and isinstance(k.get("head"), str), where, "each reason needs a 'head'")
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


# ---------- public API ----------

class Ctx:
    """What the layouts share while one deck is drawn."""

    def __init__(self, spec, root):
        self.spec, self.root, self.t = spec, root, theme.get(spec.get("theme"), spec.get("ground"))
        self.warnings: list[str] = []
        self.n = self.sections = self.photos = 0
        self.stars = spec.get("backdrop") == "stars"
        self.stills = slides.drawn(self)
        self.section = None  # the latest section title, shown above later titles


def load_spec(spec_path, root=None) -> tuple[dict, Path, list[str]]:
    sp = safe(spec_path, root)
    if not sp.is_file():
        raise ValueError(f"spec not found: {spec_path}")
    spec, mended = spec_json.load(sp)
    tidy(spec)
    validate(spec)
    return spec, sp, mended


def build(spec_path, out_path, root=None) -> dict:
    spec, sp, mended = load_spec(spec_path, root)
    out = safe(out_path, root)
    if out.suffix.lower() != ".pptx":
        raise ValueError("out_path must end in .pptx")
    keep.guard(out, root)
    c = Ctx(spec, root if root is not None else sp.parent)
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(W), Inches(H)
    prs.core_properties.title = spec["title"]
    if spec.get("author"):
        prs.core_properties.author = spec["author"]
    prs.core_properties.comments = "lumacode"  # check() enforces house fonts only on our own decks
    slides.brand(prs, c.t)
    title_only = prs.slide_layouts[5]
    for c.n, s in enumerate(spec["slides"], 1):
        slides.draw(c, prs.slides.add_slide(title_only), s)
    with keep.building(out, root) as (tmp, kept):
        prs.save(tmp)
    return {"path": str(out), "slides": len(spec["slides"]), "warnings": mended + c.warnings, **kept}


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


def _need_ours(sh) -> float:
    """Text height in inches on a slide we built, with the same measure the layouts used."""
    tf = sh.text_frame
    w = Emu(sh.width - tf.margin_left - tf.margin_right).inches
    ps = [(p.text, p.runs[0].font) for p in tf.paragraphs if p.runs]
    need = sum(canvas.fit_size(t, w, 99, round(f.size.pt), round(f.size.pt), bool(f.bold))[1] for t, f in ps)
    return need + sum(f.size.pt * canvas.PARA / 72 for _, f in ps[1:]) + Emu(tf.margin_top + tf.margin_bottom).inches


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
    fonts = theme.house_fonts()
    for n, sl in enumerate(prs.slides, 1):
        layout, title, words, visual = None, None, 0, False
        cache: dict = {}
        for sh in sl.shapes:
            if sh.shape_type in (MSO_SHAPE_TYPE.PICTURE, MSO_SHAPE_TYPE.CHART, MSO_SHAPE_TYPE.TABLE) \
                    or sh.has_chart or (sh.name in ("card", "marker") or sh.name.startswith("figure")):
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
                        if ours and r.font.name and r.font.name not in fonts:
                            add(n, "font", f"font {r.font.name} is not a theme font ({', '.join(sorted(fonts))})")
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
            elif nm not in EXTRAS and not nm.startswith("figure"):
                words += len(tf.text.split())
            items = _frame_items(sh, cache)
            size = max(sz for _, sz in items)
            w_in, h_in = Emu(sh.width or 0).inches, Emu(sh.height or 0).inches
            need = _need_ours(sh) if ours else _need_in(items, w_in)
            if w_in and need > h_in + 0.02:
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
        most = 95 if layout == "gallery" else 85 if layout == "photo" else 65 if layout == "scene" else 60
        if words > most:
            add(n, "too_many_words", f"{words} words of body text; aim for {most} or fewer")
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


def render_dir(p: Path, root) -> Path:
    """Where a file's pages go. The whole file name counts, so plan.docx and plan.xlsx keep apart."""
    return (Path(root).resolve() if root is not None else p.parent) / ".luma" / "render" / p.name


def render(path, root=None, timeout=90, prefix="slide", pngs=True) -> dict:
    """Also used by doc.py (prefix="page"; pngs=False for a PDF-only page count)."""
    p = safe(path, root)
    if not p.is_file():
        raise ValueError(f"not found: {path}")
    outdir = render_dir(p, root)
    outdir.mkdir(parents=True, exist_ok=True)
    soffice = xlsx_calc.soffice()
    if not soffice:
        raise ValueError("LibreOffice (soffice) is not installed; cannot render")
    for old in outdir.glob("*.png"):
        old.unlink()
    pdf = outdir / f"{p.stem}.pdf"
    pdf.unlink(missing_ok=True)  # or a failed export would show the last version as if it were this one
    with tempfile.TemporaryDirectory() as spare:  # a profile of its own, for when another export holds the project's
        for profile in (outdir.parent / ".lo-profile", Path(spare)):
            try:
                subprocess.run([soffice, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--convert-to", "pdf",
                                "--outdir", str(outdir), str(p)], capture_output=True, timeout=timeout, check=False)
            except subprocess.TimeoutExpired:
                raise ValueError(f"soffice timed out after {timeout}s") from None
            if pdf.exists():
                break
    if not pdf.exists():
        raise ValueError("soffice produced no PDF")
    if not pngs:
        return {"pdf": str(pdf), "pngs": []}
    return _pictures(pdf, outdir, prefix, timeout)


def _pictures(pdf: Path, outdir: Path, prefix: str, timeout: int = 90, dpi: int = 80) -> dict:
    """One PNG per page of a PDF."""
    tool = shutil.which("pdftoppm") or ("/opt/homebrew/bin/pdftoppm" if Path("/opt/homebrew/bin/pdftoppm").exists()
                                        else None)
    if tool:
        try:
            subprocess.run([tool, "-png", "-r", str(dpi), str(pdf), str(outdir / prefix)], capture_output=True,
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
            page.get_pixmap(dpi=dpi).save(f)
            pngs.append(str(f))
    return {"pdf": str(pdf), "pngs": pngs}


def pdf_pages(path, root=None, timeout=90) -> dict:
    """A finished PDF as pictures: one per page, all of them on one sheet, and the pages with next to nothing on them."""
    from PIL import Image, ImageChops
    from ..appcheck import _sheet
    p = safe(path, root)
    if not p.is_file():
        raise ValueError(f"not found: {path}")
    if p.read_bytes()[:5] != b"%PDF-":
        raise ValueError(f"{path} isn't a PDF")
    outdir = render_dir(p, root)
    outdir.mkdir(parents=True, exist_ok=True)
    for old in outdir.glob("*.png"):
        old.unlink()
    r = _pictures(p, outdir, "page", timeout, 110)  # 110 dpi: small print is still legible to a reviewer
    if not r["pngs"]:
        raise ValueError(r.get("note") or "the PDF has no pages that can be shown")
    empty = []
    for i, f in enumerate(r["pngs"], 1):
        with Image.open(f) as im:
            g = im.convert("L").resize((200, 280))
        ink = sum(ImageChops.difference(g, Image.new("L", g.size, g.getpixel((2, 2)))).histogram()[24:]) / (200 * 280)
        if ink < 0.004:
            empty.append(i)
    with Image.open(r["pngs"][0]) as im:
        w, h, cols = (400, 566, 4) if im.height >= im.width else (640, 400, 2)
    sheet = _sheet([(f"page {i}", Path(f).read_bytes()) for i, f in enumerate(r["pngs"][:12], 1)], outdir / "sheet.jpg", w, h, cols)
    return {**r, "pages": len(r["pngs"]), "empty": empty, "sheet": str(sheet)}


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
    pages, dropped = [], []
    for n, sl in enumerate(prs.slides, 1):
        shapes = list(sl.shapes)
        # min: text boxes in the bottom strip are treated as footer/page number and skipped
        texts = [s for s in shapes if s.has_text_frame and s.text_frame.text.strip() and s.name not in EXTRAS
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
        pages.append(s)
    spec = {"title": prs.core_properties.title or p.stem, "theme": theme.DEFAULT, "slides": pages}
    if prs.core_properties.author:
        spec["author"] = prs.core_properties.author
    validate(spec)
    out = p.with_name(f"{p.stem}.deck.json")
    out.write_text(json.dumps(spec, indent=1, ensure_ascii=False))
    lay = {}
    for s in pages:
        lay[s["layout"]] = lay.get(s["layout"], 0) + 1
    sw, sh_ = Emu(prs.slide_width).inches, Emu(prs.slide_height).inches
    return {"path": str(out), "slides": len(pages), "layouts": lay, "dropped": dropped, "template": "own",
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
    backup = keep.backup(out, root)
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(out)
    return {"path": str(out), "backup": str(backup) if backup else None, "applied": applied,
            "not_found": not_found, "slides": len(prs.slides), "fitted": fitted}
