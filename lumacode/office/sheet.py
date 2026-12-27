"""JSON spec -> .xlsx with XlsxWriter. Sheet types here: table and notes;
dashboard and tracker are in sheet_views.py.

build() writes the workbook twice: LibreOffice works out the formulas of the first copy, and the second copy stores
those results, so previews and phones show real numbers. Excel still calculates everything again when it opens the file.

Spec: {"title", "theme"?, "author"?, "currency"?, "sheets": [{"name", "type", ...}]}
  table: {"title"?, "source"?, "columns": [{"name", "format"?, "formula"?: "=[@Revenue]-[@Cost]", "total"?, "rule"?,
          "source"? (its CSV header, when different)}], "rows": [[...]] or "csv": project path}. Rows carry the non-formula columns only, in order.
  notes: {"blocks": [{"heading"?, "text"?, "items"?: [str]}]}"""
from __future__ import annotations

import copy
import csv
import math
import re
import tempfile
import textwrap
import zipfile
from datetime import date
from pathlib import Path

import xlsxwriter
from xlsxwriter.utility import xl_rowcol_to_cell

from . import keep, spec_json, theme, xlsx_calc
from .deck import _need, safe
from .deck import render as _render
from .slides import mix

NUM = {"int": "#,##0", "number": "#,##0.0", "percent": "0.0%", "date": "d mmm yyyy", "text": "General",
       "progress": "0%"}
RUPEE = ("₹", "Rs", "Rs.", "INR")
FORMATS = ("text", "int", "number", "money", "percent", "date")
NUMERIC = ("int", "number", "money", "percent")
TOTALS = {"sum": ("sum", 109), "avg": ("average", 101), "count": ("count", 103),
          "max": ("max", 104), "min": ("min", 105)}
MIN_W, MAX_W = 9, 48
WIDE = 1.2  # an 11 pt house-font character against Excel's column width unit
THIS_ROW = re.compile(r"\[@(?:\[([^\[\]]+)\]|([^\[\]]+))\]")
CELL_LIKE = re.compile(r"[A-Za-z]{1,3}\d+|[RrCc]\d*|[Rr]\d+[Cc]\d+")
PLAIN_NUMBER = re.compile(r"\s*[-+]?(0|[1-9][\d,]{0,18})?(\.\d+)?\s*%?\s*")  # leading zeros mean an ID, so no match
PLACEHOLDER = re.compile(r"\b(TODO|XXX+|(?i:lorem))\b")


class Book:
    """One pass over the spec: the open workbook, its theme, and what the sheets need to know about each other."""

    def __init__(self, spec: dict, path: str | Path, root=None, values: dict | None = None):
        self.spec, self.root, self.values = spec, root, values or {}
        self.t = theme.get(spec.get("theme"))
        self.wb = xlsxwriter.Workbook(str(path), {"use_future_functions": True})
        self.warnings: list[str] = []
        self.tables: dict[str, dict] = {}
        self.figures: dict[str, str] = {}  # what the dashboard shows, for the writer to quote
        self._formats: dict = {}

    def fmt(self, **kw):
        """A cached Format. Colour values may be theme role names."""
        kw = {"font_name": self.t["fonts"]["body"], "font_size": 11, "valign": "vcenter", **kw}
        kw = {k: self.t.get(v, v) if k.endswith("color") else v for k, v in kw.items()}
        key = tuple(sorted(kw.items()))
        if key not in self._formats:
            self._formats[key] = self.wb.add_format(kw)
        return self._formats[key]

    def formula(self, ws, row: int, col: int, f: str, fmt) -> None:
        """Write a formula with the result from the first pass, or 0. Empty text is stored as a space, because
        XlsxWriter writes "" as an empty number, which readers trip over."""
        ws.write_formula(row, col, f, fmt, self.value(ws, row, col, 0) if self.value(ws, row, col) != "" else " ")

    def value(self, ws, row: int, col: int, default=None):
        return self.values.get((ws.get_name(), xl_rowcol_to_cell(row, col)), default)

    def num(self, kind: str) -> str:
        """The number format for a column format name."""
        cur = self.spec.get("currency")
        if kind == "money" and cur and cur.strip() in RUPEE:
            # 90,00,000. Excel groups by the reader's own region, so it's 9,000,000 on a Mac or PC not set to India. The usual
            # trick with [>=100000] conditions forces it, but it loses the minus sign of a loss
            return f'"{cur}"#,##,##0'
        return (f'"{cur}"' if cur else "") + "#,##0" if kind == "money" else NUM[kind]


def ref(book: Book, name: str) -> str:
    """"Data.Revenue" -> "Data[Revenue]"."""
    for sheet, t in book.tables.items():
        if name.startswith(sheet + "."):
            col = name[len(sheet) + 1:]
            _need(col in t["cols"], name, f"no column '{col}' in '{sheet}'; it has {', '.join(t['cols'])}")
            return f"{t['table']}[{col}]"
    raise ValueError(f"{name}: no such table sheet; use Sheet.Column with one of {', '.join(book.tables) or '(none)'}")


# ---------- validation ----------

def validate(spec: dict, root=None) -> None:
    _need(isinstance(spec, dict), "spec", "must be a JSON object")
    _need(isinstance(spec.get("title"), str) and spec["title"].strip(), "spec.title", "is required")
    _need(spec.get("theme") != "ink", "spec.theme", "'ink' has light text and sheets are white; use blue or warm")
    theme.get(spec.get("theme"))
    for key in ("author", "currency"):
        _need(isinstance(spec.get(key, ""), str) and '"' not in spec.get(key, ""), f"spec.{key}", "must be plain text")
    sheets = spec.get("sheets")
    _need(isinstance(sheets, list) and sheets, "spec.sheets", "must be a list with at least one sheet")
    seen = set()
    for i, s in enumerate(sheets, 1):
        _need(isinstance(s, dict), f"sheet {i}", "must be an object")
        name = s.get("name")
        _need(isinstance(name, str) and name.strip(), f"sheet {i}, name", "is required")
        where = f"sheet '{name}'"
        _need(len(name) <= 31 and not re.search(r"[\[\]:*?/\\]|^'|'$", name) and name.lower() != "history",
              f"{where}, name", "must be 31 characters or fewer, without [ ] : * ? / \\ or an outer apostrophe")
        _need(name.lower() not in seen, f"{where}, name", "is used twice")
        seen.add(name.lower())
        _need(s.get("type") in VALIDATORS, f"{where}, type", f"must be one of {', '.join(VALIDATORS)}")
        VALIDATORS[s["type"]](spec, s, where, root)


def _check_table(spec: dict, s: dict, where: str, root) -> None:
    cols = s.get("columns")
    _need(isinstance(cols, list) and cols and all(isinstance(c, dict) for c in cols), f"{where}, columns",
          "must be a list of objects")
    for key in ("title", "source"):
        _need(isinstance(s.get(key, ""), str), f"{where}, {key}", "must be text")
    names = [c.get("name") for c in cols]
    for i, n in enumerate(names):
        at = f"{where}, columns[{i}].name"
        _need(isinstance(n, str) and n.strip() == n and 0 < len(n) <= 255, at, "must be text with no outer spaces")
        _need(not re.search(r"[\[\]#'@\n]", n), at, f"'{n}' may not contain [ ] # ' @ or a line break")
        _need(n.lower() not in [str(x).lower() for x in names[:i]], at, f"'{n}' is used twice")
    for c in cols:
        _check_column(c, f"{where}, column '{c['name']}'")
        if "formula" in c:
            sheet_views._formula(c["formula"], spec, f"{where}, column '{c['name']}', formula", s["name"])
    _need(any("formula" not in c for c in cols), f"{where}, columns", "need at least one column without a formula")
    _need(("rows" in s) != ("csv" in s), f"{where}, rows", "give either rows or csv")
    _rows(s, where, root)


def _check_column(c: dict, where: str) -> None:
    kind = c.get("format", "text")
    _need(kind in FORMATS, f"{where}, format", f"must be one of {', '.join(FORMATS)}")
    _need(isinstance(c.get("source", ""), str), f"{where}, source", "must be a CSV header")
    if "formula" in c:
        f = c["formula"]
        _need(isinstance(f, str) and f.startswith("=") and len(f) > 1, f"{where}, formula", "must start with =")
        _need(c["name"] not in [a or b for a, b in THIS_ROW.findall(f)], f"{where}, formula", "refers to itself")
    if c.get("total") is not None:
        ok = tuple(TOTALS) if kind in NUMERIC else ("count", "min", "max") if kind == "date" else ("count",)
        _need(c["total"] in ok, f"{where}, total", f"must be one of {', '.join(ok)} for a {kind} column")
    if c.get("rule") is not None:
        _need(isinstance(c["rule"], str) and re.fullmatch(r"scale|bars|updown|(above|below):-?\d+(\.\d+)?", c["rule"]),
              f"{where}, rule", "must be scale, bars, updown, above:N or below:N")
        _need(kind in NUMERIC, f"{where}, rule", "needs a number format")


def _check_notes(spec: dict, s: dict, where: str, root) -> None:
    blocks = s.get("blocks")
    _need(isinstance(blocks, list) and blocks, f"{where}, blocks", "must be a list with at least one block")
    for i, b in enumerate(blocks):
        at = f"{where}, blocks[{i}]"
        _need(isinstance(b, dict) and any(b.get(k) for k in ("heading", "text", "items")), at,
              "needs heading, text or items")
        for key in ("heading", "text"):
            _need(isinstance(b.get(key, ""), str) and len(b.get(key, "")) < 32768, f"{at}.{key}", "must be text")
        items = b.get("items", [])
        _need(isinstance(items, list) and all(isinstance(x, str) and len(x) < 32768 for x in items), f"{at}.items",
              "must be a list of text")


# ---------- data ----------

def _rows(s: dict, where: str, root) -> list[list]:
    """Every row with a value per column: dates as date objects, None for formula columns."""
    inputs = [c for c in s["columns"] if "formula" not in c]
    raw, field = (_csv(s["csv"], inputs, f"{where}, csv", root), "csv") if "csv" in s else (s["rows"], "rows")
    _need(isinstance(raw, list) and raw, f"{where}, {field}", "must have at least one row")
    out = []
    for i, r in enumerate(raw, 1):
        at = f"{where}, {field} row {i}"
        _need(isinstance(r, list) and len(r) == len(inputs), at,
              f"needs {len(inputs)} values ({', '.join(c['name'] for c in inputs)})")
        vals = iter([_value(v, c, f"{at}, '{c['name']}'") for v, c in zip(r, inputs)])
        out.append([None if "formula" in c else next(vals) for c in s["columns"]])
    return out


def _value(v, c: dict, where: str):
    kind = c.get("format", "text")
    if v is None:
        return None
    if kind == "date":
        try:
            _need(re.fullmatch(r"\d{4}-\d\d-\d\d", v) and v >= "1900", where, "")
            return date.fromisoformat(v)
        except (TypeError, ValueError):
            raise ValueError(f"{where}: '{v}' must be a date like 2026-03-31") from None
    number = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    if kind == "text":
        _need(number or isinstance(v, str) and len(v) < 32768, where, "must be text or a number")
    else:
        _need(number, where, f"{v!r} must be a number")
    return v


def _csv(path: str, inputs: list[dict], where: str, root) -> list[list]:
    """CSV rows in spec column order, numbers parsed. A column reads the header of its name, or of its "source"; other
    CSV columns are left out."""
    p = safe(path, root)
    _need(p.is_file(), where, f"not found: {path}")
    try:
        with p.open(newline="", encoding="utf-8-sig") as fh:
            lines = [r for r in csv.reader(fh) if any(x.strip() for x in r)]
    except UnicodeDecodeError:
        raise ValueError(f"{where}: {path} is not UTF-8 text") from None
    head, names = [h.strip() for h in lines[0]] if lines else [], [c.get("source", c["name"]) for c in inputs]
    missing = [n for n in names if n not in head]
    _need(not missing, where, f"has no column {', '.join(map(repr, missing))}; its header is {', '.join(head)}")
    for i, r in enumerate(lines[1:], 1):
        _need(len(r) == len(head), f"{where} row {i}", f"has {len(r)} values, not {len(head)}")
    return [[_parse(r[head.index(n)].strip(), c) for n, c in zip(names, inputs)] for r in lines[1:]]


def _parse(v: str, c: dict):
    """A CSV cell as JSON would carry it. What can't be read stays text, for _value to refuse."""
    if not v or c.get("format", "text") in ("text", "date"):
        return v or None
    try:
        n = float(re.sub(r"[,\s$€£₹%]", "", v)) / (100 if v.endswith("%") else 1)
        return int(n) if n.is_integer() else n
    except (ValueError, OverflowError):
        return v


def _table_name(sheet: str, used: set[str]) -> str:
    """A legal, unique Excel table name: no spaces, and nothing that reads as a cell such as Q1."""
    n = re.sub(r"\W", "_", sheet)
    if not re.match(r"[^\W\d]", n) or CELL_LIKE.fullmatch(n):
        n = "T_" + n
    base, i = n, 2
    while n.lower() in used:
        n, i = f"{base}_{i}", i + 1
    used.add(n.lower())
    return n


def _register(book: Book) -> None:
    """Place every table before any sheet is written, so a first tab can refer to later ones."""
    used: set[str] = set()
    for s in book.spec["sheets"]:
        if s["type"] not in ("table", "tracker"):
            continue
        strip = 3 if s["type"] == "tracker" else 0  # the rows of counts above a tracker
        s = sheet_views.plain(s) if strip else s
        rows, header = _rows(s, f"sheet '{s['name']}'", book.root), (3 if s.get("source") else 2) + strip
        book.tables[s["name"]] = {
            "table": _table_name(s["name"], used), "cols": [c["name"] for c in s["columns"]],
            "formats": {c["name"]: c.get("format", "text") for c in s["columns"]},
            "header": header, "first": header + 1, "last": header + len(rows), "col0": 0, "rows": rows}


# ---------- sheets ----------

def _lines(text: str, width: float) -> int:
    """How many lines the text takes in a column this wide."""
    return sum(len(textwrap.wrap(p, max(1, int(width / WIDE)))) or 1 for p in str(text).split("\n"))


def _height(lines: int) -> float:
    return min(409, max(18, 15 * lines + 3))


def _shown(v, kind: str, currency: str = "") -> str:
    """Roughly what the cell displays, for its width."""
    if v is None or isinstance(v, str):
        return v or ""
    if kind == "date":
        return "30 Sep 2026"
    if kind == "text":
        return str(v)
    if kind == "money" and currency.strip() in RUPEE and abs(v) >= 100000:
        s = f"{abs(v):.0f}"
        return "-" * (v < 0) + currency + re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", s[:-3]) + "," + s[-3:]
    return {"percent": f"{v:,.1%}", "number": f"{v:,.1f}", "money": f"{currency}{v:,.0f}"}.get(kind, f"{v:,.0f}")


def _width(book: Book, ws, c: dict, i: int, t: dict) -> float:
    kind, cur = t["formats"][c["name"]], book.spec.get("currency", "")
    body = [book.value(ws, t["first"] + n, i) if "formula" in c else r[i] for n, r in enumerate(t["rows"])]
    total = book.value(ws, t["last"] + 1, i) if c.get("total") else None
    texts = [_shown(v, kind, cur) for v in [*body, total]] + [c["name"]]
    longest = max(len(p) for x in texts for p in x.split("\n"))
    bars = 7 if c.get("rule") == "bars" else 0
    return min(MAX_W, max(MIN_W, longest * WIDE + 4 + bars))  # room for the filter button, and beside a bar


def _table(book: Book, ws, s: dict) -> None:
    t, cols = book.tables[s["name"]], s["columns"]
    _title(book, ws, s)
    has_total = any(c.get("total") for c in cols)
    widths = [_width(book, ws, c, i, t) for i, c in enumerate(cols)]
    heads = [book.fmt(bold=True, font_color="on_dark", bg_color="dark", text_wrap=True,
                      indent=2 if _align(c)["align"] == "right" else 1,
                      **_align(c)) for c in cols]
    formulas = [sheet_views._formula(c.get("formula", ""), book.spec, "", s["name"]) for c in cols]
    specs = []
    for c, h, f in zip(cols, heads, formulas):
        specs.append({"header": c["name"], "header_format": h, **({"formula": f} if f else {}),
                      **({"total_function": TOTALS[c["total"]][0]} if c.get("total") else {})})
    if has_total and not cols[0].get("total"):
        specs[0]["total_string"] = "Total"
    ws.add_table(t["header"], 0, t["last"] + has_total, len(cols) - 1, {
        "name": t["table"], "style": None, "banded_rows": False, "total_row": has_total, "columns": specs})
    ws.set_row(t["header"], max(22, _height(max(_lines(c["name"], w - 4) for c, w in zip(cols, widths)))))
    for i, (c, w) in enumerate(zip(cols, widths)):
        ws.set_column(i, i, w)
        _column(book, ws, c, i, t, formulas[i])
        _rule(book, ws, c, i, t)
        if has_total:
            _total(book, ws, c, i, t)
    deep = [max([_lines(v, w) for v, w in zip(r, widths) if isinstance(v, str)] or [1]) for r in t["rows"]]
    if s.get("gantt") and max(deep, default=1) <= 2:  # timeline bars fill their rows, so equal rows give equal bars
        deep = [max(deep, default=1)] * len(deep)
    for n, lines in enumerate(deep):
        ws.set_row(t["first"] + n, _height(lines))
    ws.freeze_panes(t["first"], 0)
    ws.repeat_rows(t["header"])


def _title(book: Book, ws, s: dict) -> None:
    ws.set_row(0, 26)
    ws.write_string(0, 0, s.get("title") or s["name"],
                    book.fmt(font_name=book.t["fonts"]["head"], font_size=16, bold=True, font_color="ink"))
    if s.get("source"):
        ws.write_string(1, 0, s["source"], book.fmt(font_color="muted"))


def _align(c: dict) -> dict:
    return {"align": "right" if c.get("format", "text") != "text" else "left"}


def _pad(num: str) -> str:
    """Two digits of space on the right, to line up with the header, which is indented clear of its filter button.
    A cell indent would be the obvious way, but LibreOffice drops it on some right-aligned cells."""
    return num if num == "General" else num + "_0_0"


def _column(book: Book, ws, c: dict, i: int, t: dict, formula: str) -> None:
    kind = t["formats"][c["name"]]
    typed = kind in NUMERIC and not formula and c.get("rule") != "bars"  # blue on blue is hard to read
    fmt = book.fmt(num_format=_pad(book.num(kind)), font_color="info" if typed else "ink",
                   bottom=1, bottom_color="line", text_wrap=kind == "text",
                   indent=int(_align(c)["align"] == "left"), **_align(c))
    for n, r in enumerate(t["rows"]):
        row, v = t["first"] + n, r[i]
        if formula:
            book.formula(ws, row, i, formula, fmt)
        elif v is None:
            ws.write_blank(row, i, None, fmt)
        elif isinstance(v, date):
            ws.write_datetime(row, i, v, fmt)
        else:
            (ws.write_string if isinstance(v, str) else ws.write_number)(row, i, v, fmt)


def _total(book: Book, ws, c: dict, i: int, t: dict) -> None:
    """Our own cell over the one add_table wrote, which previews can't read."""
    row, how = t["last"] + 1, c.get("total")
    num = NUM["int"] if how == "count" else book.num(t["formats"][c["name"]])
    fmt = book.fmt(bold=True, font_color="ink", bg_color="tint_neutral", top=1, top_color="ink", num_format=_pad(num),
                   **_align(c))
    ws.set_row(row, 20)
    if how:
        book.formula(ws, row, i, f"=SUBTOTAL({TOTALS[how][1]},{t['table']}[{c['name']}])", fmt)
    elif i == 0:
        ws.write_string(row, i, "Total", fmt)
    else:
        ws.write_blank(row, i, None, fmt)


def _rule(book: Book, ws, c: dict, i: int, t: dict) -> None:
    if not c.get("rule"):
        return
    kind, _, n = c["rule"].partition(":")
    cell = lambda op, v, **kw: {"type": "cell", "criteria": op, "value": v, "format": book.wb.add_format(  # noqa: E731
        {k: book.t[x] for k, x in kw.items()})}
    rules = {
        "scale": lambda: [{"type": "2_color_scale", "min_color": book.t["bg"], "max_color": book.t["tint_accent"]}],
        "bars": lambda: [{"type": "data_bar", "bar_solid": True,
                           "bar_color": mix(book.t["accent2"], "#FFFFFF", 0.5)}],  # pale, as the number sits on it
        "updown": lambda: [cell(">", 0, font_color="positive"), cell("<", 0, font_color="negative")],
        "above": lambda: [cell(">", float(n), bg_color="tint_positive")],
        "below": lambda: [{"type": "blanks", "stop_if_true": True}, cell("<", float(n), bg_color="tint_negative")],
    }[kind]()  # an empty cell counts as 0, so "below" skips blanks first
    for r in rules:
        ws.conditional_format(t["first"], i, t["last"], i, r)


def _notes(book: Book, ws, s: dict) -> None:
    head = book.fmt(font_name=book.t["fonts"]["head"], font_size=14, bold=True, font_color="accent", text_wrap=True)
    body = book.fmt(font_color="ink", text_wrap=True, valign="top")
    dot = book.fmt(font_color="accent", align="right", valign="top")
    ws.set_column(0, 0, 3)
    ws.set_column(1, 1, 100)
    row = 0
    for b in s["blocks"]:
        if b.get("heading"):
            ws.set_row(row, 24 * _lines(b["heading"], 75))
            ws.write_string(row, 1, b["heading"], head)
            row += 1
        for text, item in [(b.get("text"), False)] + [(x, True) for x in b.get("items", [])]:
            if not text:
                continue
            ws.set_row(row, _height(_lines(text, 100)))
            ws.write_string(row, 1, text, body)
            if item:
                ws.write_string(row, 0, "•", dot)
            row += 1
        row += 1


def _page(book: Book, ws, first: bool) -> None:
    ws.set_landscape()
    ws.set_paper(9)
    ws.fit_to_pages(1, 0)
    ws.hide_gridlines(2)
    ws.set_footer(f"&L{book.spec['title'][:100].replace('&', '&&')}&RPage &P of &N")
    ws.set_tab_color(book.t["accent" if first else "muted"])
    if first:
        ws.activate()


WRITERS = {"table": _table, "notes": _notes}
VALIDATORS = {"table": _check_table, "notes": _check_notes}


# ---------- build, check, render ----------

def _write(spec: dict, path: Path, root, values: dict | None = None) -> Book:
    book = Book(spec, path, root, values)
    book.wb.set_properties({"title": spec["title"], "author": spec.get("author", "")})
    _register(book)
    sheets = [(book.wb.add_worksheet(s["name"]), s) for s in spec["sheets"]]
    for i, (ws, s) in enumerate(sheets):
        _page(book, ws, i == 0)
        WRITERS[s["type"]](book, ws, s)
    book.wb.close()
    return book


def build(spec_path, out_path, root=None) -> dict:
    src, out = safe(spec_path, root), safe(out_path, root)
    _need(src.is_file(), "spec", f"not found: {spec_path}")
    _need(out.suffix.lower() == ".xlsx", "output", "must end in .xlsx")
    keep.guard(out, root)
    spec, mended = spec_json.load(src)
    validate(spec, root)
    with tempfile.TemporaryDirectory() as tmp:
        first = Path(tmp) / "first.xlsx"
        _write(spec, first, root)
        got = xlsx_calc.recalc(first)
    with keep.building(out, root) as (tmp, kept):
        book = _write(spec, tmp, root, {k: c["value"] for k, c in (got or {}).items() if c["formula"] is not None})
    if got is None:
        book.warnings.append("LibreOffice could not work out the formulas; previews show 0 until Excel opens the file")
    moves = _moves(spec, root, book.figures) if got is not None else []
    note = safe(f".luma/sheets/{out.name}.moves.txt", root or out.parent)   # the second reader reads it too
    if moves:
        note.parent.mkdir(parents=True, exist_ok=True); note.write_text("\n".join(moves))
    else:
        note.unlink(missing_ok=True)
    return {"path": str(out), "sheets": [s["name"] for s in spec["sheets"]], "warnings": mended + book.warnings, **kept,
            **({"figures": book.figures} if got is not None and book.figures else {}),
            **({"moves": moves, "moves_say": "Each line raises one yellow cell and shows the answer. Is every direction what you'd expect "
                "in real life? One that goes the wrong way (a higher rent making buying look worse) means a sum is backwards: fix it first"} if moves else {})}


def _moves(spec: dict, root, before: dict) -> list[str]:
    """What each number in a calculator's yellow cells does to its key figures when it goes up by a quarter."""
    tries = []
    for n, s in enumerate(spec["sheets"]):
        for k, i in enumerate(s.get("inputs") or []):
            v = i["value"]
            if i.get("format", "number") in ("text", "date") or i.get("options") or not isinstance(v, (int, float)) or isinstance(v, bool):
                continue
            up = v * 1.25 if v > 0 else 0.05 if i.get("format") == "percent" else v + 1
            up = max(v + 1, round(up)) if i.get("format") == "int" else up
            if isinstance(i.get("max"), (int, float)) and up > i["max"]:
                up = i["max"]
            if up == v:
                continue
            new = copy.deepcopy(spec); new["sheets"][n]["inputs"][k]["value"] = up
            tries.append((s, i, up, new))
    out, cur = [], spec.get("currency", "")
    with tempfile.TemporaryDirectory() as tmp:
        files = [Path(tmp) / f"{j}.xlsx" for j in range(len(tries))]
        for f, t in zip(files, tries):
            _write(t[3], f, root)
        for (s, i, up, new), got in zip(tries, xlsx_calc.recalc_all(files)):
            if got is None:
                continue
            after = _write(new, Path(tmp) / "again.xlsx", root, {k: c["value"] for k, c in got.items() if c["formula"] is not None}).figures
            said = [f"{l} {before.get(l)} -> {after.get(l)}" for l in (k["label"] for k in s.get("kpis") or []) if before.get(l) != after.get(l)]
            kind = i.get("format", "number")
            out.append(f"{i['label']} {_shown(i['value'], kind, cur)} -> {_shown(up, kind, cur)}: " + ("; ".join(said[:4]) or "NOTHING CHANGES, so no figure uses it"))
    return out


def check(path, root=None) -> dict:
    """Problems a reader would notice, from a fresh calculation of the file."""
    p = safe(path, root)
    _need(p.is_file(), "file", f"not found: {path}")
    try:
        with zipfile.ZipFile(p) as z:
            bad = z.testzip()
            heads, issues = ({}, []) if bad else _layout(z)
    except zipfile.BadZipFile as e:
        bad = str(e)
    if bad:
        return {"ok": False, "stats": {},
                "issues": [{"sheet": "", "kind": "damaged", "detail": f"damaged file: {bad}"}]}
    fresh = xlsx_calc.recalc(p)
    cells = xlsx_calc.cells(p) if fresh is None else fresh
    for (sheet, a1), c in cells.items():
        issues += [{"sheet": sheet, "cell": a1, "kind": k, "detail": d}
                   for k, d in _cell_issues(c, a1 in heads.get(sheet, ()))]
    issues += sheet_views.chart_issues(cells)
    stats = {"sheets": len(heads), "cells": len(cells), "recalculated": fresh is not None,
             "formulas": sum(c["formula"] is not None for c in cells.values())}
    return {"ok": not issues, "issues": issues, "stats": stats}


def _cell_issues(c: dict, header: bool) -> list[tuple[str, str]]:
    v, f = c["value"], c["formula"]
    if c["error"] or v in xlsx_calc.ERRORS:
        return [("error", f"{v} from ={f.lstrip('=')}" if f else str(v))]
    if not isinstance(v, str):
        return []
    out = []
    if f is None and not header and re.search(r"\d", v) and PLAIN_NUMBER.fullmatch(v):
        out.append(("number_as_text", f"'{v}' is stored as text"))
    if "—" in v:
        out.append(("em_dash", v[:80]))
    if PLACEHOLDER.search(v):
        out.append(("placeholder", v[:80]))
    return out


def _layout(z: zipfile.ZipFile) -> tuple[dict[str, set], list[dict]]:
    """Table header cells per sheet (always text, even "2026"), and table sheets whose header scrolls away."""
    heads, issues, ns = {}, [], xlsx_calc.NS
    for sheet, part in xlsx_calc.sheet_parts(z).items():
        heads[sheet] = set()
        x = xlsx_calc.xml(z.read(part))
        if x.find("m:tableParts/m:tablePart", ns) is None:
            continue
        pane = x.find("m:sheetViews/m:sheetView/m:pane", ns)
        if pane is None or not pane.get("state", "").startswith("frozen"):
            issues.append({"sheet": sheet, "kind": "no_freeze", "detail": "the table header scrolls away; freeze it"})
        folder, name = part.rsplit("/", 1)
        for r in xlsx_calc.xml(z.read(f"{folder}/_rels/{name}.rels")):
            if r.get("Type").endswith("/table"):
                heads[sheet] |= _header_cells(xlsx_calc.xml(z.read("xl/tables/" + r.get("Target").rsplit("/", 1)[1])))
    return heads, issues


def _header_cells(table) -> set[str]:
    if table.get("headerRowCount") == "0":
        return set()
    (a, row), (b, _) = (re.match(r"([A-Z]+)(\d+)", x).groups() for x in table.get("ref").split(":"))
    return {xl_rowcol_to_cell(int(row) - 1, i) for i in range(_col(a), _col(b) + 1)}


def _col(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def render(path, root=None) -> dict:
    return _render(path, root, prefix="page")


from . import sheet_views  # noqa: E402  (last, because it uses the names above and adds its sheet types to them)
