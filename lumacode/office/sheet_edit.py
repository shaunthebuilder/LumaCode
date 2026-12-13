"""Read an existing Excel workbook, and change it by patching only the XML parts an edit touches.

Every other part (charts, images, pivots, macros) is copied with its original bytes. All ops run in memory first, so a
bad op leaves the file as it was. Formula results come from LibreOffice; Excel recalculates when it opens the file."""
from __future__ import annotations

import copy
import csv
import math
import os
import posixpath
import re
import shutil
import tempfile
import time
import zipfile
from datetime import date, timedelta
from pathlib import Path

from lxml import etree

from .deck import _need, safe
from .xlsx_calc import NS, cells, recalc, sheet_parts, xml

M, R = f"{{{NS['m']}}}", f"{{{NS['r']}}}"
WB, WB_RELS, TYPES, STYLES = "xl/workbook.xml", "xl/_rels/workbook.xml.rels", "[Content_Types].xml", "xl/styles.xml"
MAX_ROW, MAX_COL = 1048576, 16384
HOLDS = {"charts": r"xl/charts/chart\d", "images": "xl/media/", "pivot tables": "xl/pivotTables/",
         "macros": r".*vbaProject\.bin$"}
OPS = {"set": ({"sheet", "cell"}, {"value", "formula"}), "append_rows": ({"sheet", "rows"}, {"table", "after"}),
       "update_rows": ({"sheet", "where", "values"}, {"table"}), "delete_rows": ({"sheet", "where"}, {"table"}),
       "add_column": ({"sheet", "name"}, {"table", "formula", "values"}),
       "replace_text": ({"find", "replace"}, {"sheet"}), "add_sheet": ({"name", "columns", "rows"}, set())}
BEFORE_CALC = ("fileVersion", "fileSharing", "workbookPr", "workbookProtection", "bookViews", "sheets",
               "functionGroups", "externalReferences", "definedNames")
_REF = re.compile(r"\$?([A-Z]{1,3})\$?([1-9]\d{0,6})")
_SHIFT = re.compile(r""""(?:[^"]|"")*"|'(?:[^']|'')*'|\[[^\[\]]*\]"""
                    r"|(?<![\w.$])(\$?)([A-Z]{1,3})(\$?)(\d{1,7})(?![\w.(!])")
_AT = re.compile(r'"(?:[^"]|"")*"|([A-Za-z_][\w.]*)?\[@(?:\[([^\[\]]+)\]|([^\[\]]+))\]')
_COLUMN = re.compile(r'"(?:[^"]|"")*"|\w+\[\[[^"]*?\]\]|(?<![\w.\[\]])\[([^\[\]@#]+)\]')
_NEWER = re.compile(r'"(?:[^"]|"")*"|(?<![\w.])(IFS|SWITCH|TEXTJOIN|CONCAT|MAXIFS|MINIFS|XLOOKUP|XMATCH)(?=\()', re.I)


# ---------- references and formulas ----------

def _col(n: int) -> str:
    s = ""
    while n:
        n, k = divmod(n - 1, 26)
        s = chr(65 + k) + s
    return s


def _pos(ref: str) -> tuple[int, int]:
    """"B7" -> (7, 2)"""
    m = _REF.fullmatch(str(ref).strip().upper())
    n = 0
    for ch in m[1] if m else "":
        n = n * 26 + ord(ch) - 64
    if not m or n > MAX_COL or int(m[2]) > MAX_ROW:
        raise ValueError(f"'{ref}' is not a cell address like B7")
    return int(m[2]), n


def _box(ref: str) -> tuple[int, int, int, int]:
    """"A1:C9" -> (1, 1, 9, 3)"""
    a, _, b = ref.partition(":")
    return _pos(a) + _pos(b or a)


def _ref(r1, c1, r2=None, c2=None) -> str:
    return f"{_col(c1)}{r1}" + (f":{_col(c2)}{r2}" if r2 else "")


def _shift(formula: str, dr: int, dc: int = 0) -> str:
    """Move relative A1 references, as filling down or right does. Quoted text and [columns] stay."""
    def sub(m):
        if m[4] is None:
            return m[0]
        r, c = int(m[4]) + (0 if m[3] else dr), _pos(m[2] + "1")[1] + (0 if m[1] else dc)
        return f"{m[1]}{_col(c)}{m[3]}{r}" if r > 0 and c > 0 else "#REF!"
    return _SHIFT.sub(sub, formula)


def _is_formula(v) -> bool:
    return isinstance(v, str) and len(v) > 1 and v[0] == "="


# ---------- the workbook ----------

class _Table:
    def __init__(self, part, root):
        self.part, self.root, self.name = part, root, root.get("displayName") or root.get("name")
        self.r1, self.c1, self.r2, self.c2 = _box(root.get("ref"))
        self.head, self.totals = int(root.get("headerRowCount", 1)), int(root.get("totalsRowCount", 0))

    @property
    def columns(self):
        return [c.get("name") for c in self.root.iterfind("m:tableColumns/m:tableColumn", NS)]

    def grow(self, rows=0, cols=0):
        self.r2, self.c2 = self.r2 + rows, self.c2 + cols
        for el in [self.root, *self.root.iterfind("m:autoFilter", NS)]:
            r1, c1, r2, c2 = _box(el.get("ref"))
            el.set("ref", _ref(r1, c1, r2 + rows, c2 + cols))


class _Sheet:
    def __init__(self, book, name, part):
        self.book, self.name, self.part, self.root = book, name, part, book.tree(part)
        self.data = self.root.find("m:sheetData", NS)
        self.rows, self.cells, self.masters, self.arrays, r = {}, {}, {}, [], 0
        for row in self.data:
            r, c = int(row.get("r", r + 1)), 0
            row.set("r", str(r))
            self.rows[r] = row
            for el in row.iterfind("m:c", NS):
                c = _pos(el.get("r"))[1] if el.get("r") else c + 1
                el.set("r", _ref(r, c))
                self.cells[r, c] = el
                f = el.find("m:f", NS)
                if f is not None and f.get("t") == "shared" and f.text:
                    self.masters[f.get("si")] = (r, c, f.text)
                elif f is not None and f.get("t") in ("array", "dataTable") and f.get("ref"):
                    self.arrays.append(_box(f.get("ref")))
        self.tables = [_Table(p, book.tree(p)) for p in book.related(part, "/table")]

    def used(self, r, c) -> bool:
        el = self.cells.get((r, c))
        return el is not None and any(el.find(f"m:{k}", NS) is not None for k in ("v", "f", "is"))

    def extent(self):
        at = [k for k in self.cells if self.used(*k)]
        return (min(r for r, _ in at), min(c for _, c in at), max(r for r, _ in at), max(c for _, c in at)) \
            if at else None

    def style(self, r, c):
        el = self.cells.get((r, c))
        return el.get("s") if el is not None else None

    def formula(self, r, c) -> str | None:
        el = self.cells.get((r, c))
        f = el.find("m:f", NS) if el is not None else None
        if f is None:
            return None
        if not f.text and f.get("si") in self.masters:
            mr, mc, text = self.masters[f.get("si")]
            return _shift(text, r - mr, c - mc)
        return f.text or ""

    def value(self, r, c):
        """The stored value: text, number, bool, or YYYY-MM-DD for a number shown as a date."""
        el = self.cells.get((r, c))
        if el is None:
            return None
        kind, v = el.get("t", "n"), el.findtext("m:v", namespaces=NS)
        if kind == "inlineStr":
            return _text(el.find("m:is", NS))
        if not v:
            return v if kind == "str" else None
        if kind == "s":
            return _text(self.book.strings[int(v)])
        if kind != "n":
            return v == "1" if kind == "b" else v
        x = float(v)
        day = self.book.day(x) if self.book.is_date(el.get("s")) else None
        return day or (int(x) if x.is_integer() and abs(x) < 1e15 else x)

    def cell(self, r, c, style=None):
        """The cell at r, c, made in row and column order when missing. style goes on cells that have none."""
        if r not in self.rows:
            self.rows[r] = row = etree.Element(M + "row", r=str(r))
            after = next((x for x in reversed(self.data) if int(x.get("r")) < r), None)
            self.data.insert(0, row) if after is None else after.addnext(row)
        if (r, c) not in self.cells:
            row, el = self.rows[r], etree.Element(M + "c", r=_ref(r, c))
            row.attrib.pop("spans", None)
            after = next((x for x in reversed(row) if x.tag == M + "c" and _pos(x.get("r"))[1] < c), None)
            row.insert(0, el) if after is None else after.addnext(el)
            self.cells[r, c] = el
        el = self.cells[r, c]
        if style and not el.get("s"):
            el.set("s", style)
        return el

    def put(self, r, c, v, style=None, formula=False):
        """Write a value, or a formula when asked for or when the text starts with =."""
        need = self.book.need
        need(r <= MAX_ROW and c <= MAX_COL, "that runs past the edge of the sheet")
        need(v is None or isinstance(v, (str, int, float)), f"{v!r} is not text, a number, true, false or null")
        el = self.cell(r, c, style)
        for k in list(el):
            el.remove(k)
        for k in ("t", "cm", "vm"):
            el.attrib.pop(k, None)
        self.book.touch(self.part)
        if v is None:
            return
        if formula or _is_formula(v):
            etree.SubElement(el, M + "f").text = str(v).removeprefix("=")
            return
        if isinstance(v, str) and self.book.is_date(el.get("s")):
            v = self.book.serial(v)
        if isinstance(v, str):
            need(len(v) <= 32767, f"text for {_ref(r, c)} is longer than the 32767 characters a cell can hold")
            el.set("t", "inlineStr")
            _set_text(etree.SubElement(etree.SubElement(el, M + "is"), M + "t"), v)
        else:
            need(math.isfinite(v), f"{v} is not a number Excel can hold")
            _result(el, v)

    def measure(self):
        """Bring <dimension> up to date."""
        if not self.cells:
            return
        rs, cs = [r for r, _ in self.cells], [c for _, c in self.cells]
        el = self.root.find("m:dimension", NS)
        if el is None:
            el = etree.Element(M + "dimension")
            self.root.insert(1 if self.root.find("m:sheetPr", NS) is not None else 0, el)
        el.set("ref", _ref(min(rs), min(cs), max(rs), max(cs)))


class _Book:
    def __init__(self, path: Path):
        _need(path.suffix.lower() in (".xlsx", ".xlsm"), path.name, "only .xlsx and .xlsm files work here")
        _need(path.is_file(), path.name, "no such file")
        _need(zipfile.is_zipfile(path), path.name, "not a readable workbook (damaged, or locked with a password)")
        with zipfile.ZipFile(path) as z:
            self.infos = z.infolist()
            self.parts = {i.filename: z.read(i) for i in self.infos}
            _need(WB in self.parts and WB_RELS in self.parts, path.name, "not an Excel workbook")
            self.sheets = sheet_parts(z)
        self.trees, self.dirty, self.open, self.where, self.warnings = {}, set(), {}, path.name, []
        self.bold = self._strings = self._dates = None
        pr = self.tree(WB).find("m:workbookPr", NS)
        self.epoch1904 = pr is not None and pr.get("date1904") in ("1", "true")

    def need(self, cond, msg):
        _need(cond, self.where, msg)

    def tree(self, part):
        if part not in self.trees:
            self.trees[part] = xml(self.parts[part])
        return self.trees[part]

    def touch(self, part):
        self.dirty.add(part)
        return self.tree(part)

    def related(self, part, kind) -> list[str]:
        folder, name = posixpath.split(part)
        rels = f"{folder}/_rels/{name}.rels"
        return [posixpath.normpath(posixpath.join("/" + folder, r.get("Target"))).lstrip("/")
                for r in (self.tree(rels) if rels in self.parts else ()) if (r.get("Type") or "").endswith(kind)]

    def sheet(self, name) -> _Sheet:
        self.need(name in self.sheets, f"no sheet '{name}'; sheets are {', '.join(self.sheets)}")
        part = self.sheets[name]
        self.need(part.startswith("xl/worksheets/"), f"'{name}' is a chart sheet and has no cells")
        if name not in self.open:
            self.open[name] = _Sheet(self, name, part)
        return self.open[name]

    def worksheets(self):
        return [self.sheet(n) for n, p in self.sheets.items() if p.startswith("xl/worksheets/")]

    @property
    def strings(self):
        if self._strings is None:
            self._strings = self.tree("xl/sharedStrings.xml").findall("m:si", NS)
        return self._strings

    # dates

    def is_date(self, s) -> bool:
        if self._dates is None:
            root = self.tree(STYLES) if STYLES in self.parts else etree.Element("none")
            custom = {f.get("numFmtId"): re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", f.get("formatCode", ""))
                      for f in root.iterfind("m:numFmts/m:numFmt", NS)}
            ids = [x.get("numFmtId", "0") for x in root.iterfind("m:cellXfs/m:xf", NS)]
            self._dates = {k for k, i in enumerate(ids)
                           if i in ("14", "15", "16", "17", "22") or re.search("[yd]", custom.get(i, ""), re.I)}
        return int(s or 0) in self._dates

    def day(self, x: float) -> str | None:
        start = date(1904, 1, 1) if self.epoch1904 else date(1899, 12, 30 if x >= 60 else 31)
        try:
            return (start + timedelta(days=int(x))).isoformat() if x >= 0 else None
        except OverflowError:
            return None

    def serial(self, text: str):
        """An Excel day number for YYYY-MM-DD, or the text itself."""
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", text):
            return text
        try:
            n = (date.fromisoformat(text) - (date(1904, 1, 1) if self.epoch1904 else date(1899, 12, 30))).days
        except ValueError:
            return text
        return text if n < 0 else n if self.epoch1904 or n > 60 else n - 1

    # package

    def add_part(self, part, data: bytes, content_type: str):
        self.parts[part] = data
        etree.SubElement(self.touch(TYPES), "{%s}Override" % self.tree(TYPES).nsmap[None],
                         PartName="/" + part, ContentType=content_type)

    def bold_style(self) -> str:
        """Index of a bold cell style, added to styles.xml on first use."""
        if self.bold is None:
            self.need(STYLES in self.parts, "the workbook has no styles part")
            fonts, xfs = (self.touch(STYLES).find(f"m:{k}", NS) for k in ("fonts", "cellXfs"))
            font = copy.deepcopy(fonts[0])
            if font.find("m:b", NS) is None:
                font.insert(0, etree.Element(M + "b"))
            fonts.append(font)
            etree.SubElement(xfs, M + "xf", numFmtId="0", fontId=str(len(fonts) - 1), fillId="0", borderId="0",
                             xfId="0", applyFont="1")
            for el in (fonts, xfs):
                el.set("count", str(len(el)))
            self.bold = str(len(xfs) - 1)
        return self.bold

    def recalc_on_load(self):
        """Drop the calculation chain and have Excel work everything out when it opens the file."""
        root = self.touch(WB)
        calc = root.find("m:calcPr", NS)
        if calc is None:
            calc = etree.Element(M + "calcPr")
            [el for el in root if el.tag in {M + k for k in BEFORE_CALC}][-1].addnext(calc)
        calc.set("fullCalcOnLoad", "1")
        if self.parts.pop("xl/calcChain.xml", None) is None:
            return
        for part, key, end in ((WB_RELS, "Type", "/calcChain"), (TYPES, "PartName", "/xl/calcChain.xml")):
            for el in [x for x in self.touch(part) if (x.get(key) or "").endswith(end)]:
                el.getparent().remove(el)

    def save(self, dest: Path):
        for part in self.dirty:
            self.parts[part] = etree.tostring(self.tree(part), xml_declaration=True, encoding="UTF-8",
                                              standalone=True)
        self.dirty.clear()
        old = {i.filename: i for i in self.infos}
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
            for name in [n for n in old if n in self.parts] + [n for n in self.parts if n not in old]:
                info = copy.copy(old[name]) if name in old else name
                if name in old:
                    info.extra = b""
                z.writestr(info, self.parts[name])


def _text(el) -> str:
    """The text of a shared or inline string, without phonetic hints."""
    if el is None:  # some writers leave an empty text cell with no <is>
        return ""
    return "".join(t.text or "" for t in el.iterfind(".//m:t", NS) if t.getparent().tag != M + "rPh")


def _set_text(t, text):
    t.text = text
    if text != text.strip() or "\n" in text:
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _result(el, v):
    """Set a cell's <v> and type, leaving its formula alone."""
    el.attrib.pop("t", None)
    if isinstance(v, (bool, str)):
        el.set("t", "b" if isinstance(v, bool) else "str")
    out = el.find("m:v", NS)
    if out is None:
        out = etree.Element(M + "v")
        f = el.find("m:f", NS)
        el.insert(0, out) if f is None else f.addnext(out)
    out.text = str(int(v)) if isinstance(v, bool) else v if isinstance(v, str) else repr(v)


# ---------- ops ----------

def _find_table(sh: _Sheet, name) -> _Table | None:
    names = ", ".join(t.name for t in sh.tables) or "none"
    if name is None:
        sh.book.need(len(sh.tables) < 2, f"'{sh.name}' has several tables, so name one: {names}")
        return sh.tables[0] if sh.tables else None
    hit = [t for t in sh.tables if t.name.lower() == str(name).lower()]
    sh.book.need(hit, f"no table '{name}' on '{sh.name}'; tables are {names}")
    return hit[0]


def _plain_range(sh: _Sheet):
    """(header row, first column, last row, last column) of a sheet without a table."""
    box = sh.extent()
    sh.book.need(box, f"'{sh.name}' is empty")
    filled = {}
    for r, c in sh.cells:
        if sh.used(r, c):
            filled.setdefault(r, []).append(c)
    most = max(map(len, filled.values()))
    head = next((r for r in sorted(filled) if len(filled[r]) * 2 > most
                 and all(isinstance(sh.value(r, c), str) for c in filled[r])), min(filled))
    return head, min(filled[head]), box[2], max(filled[head])


def _formula(sh: _Sheet, text, columns: list, table=None, at=None) -> str:
    """Formula text as the file stores it. at = (row, first column) when [@Col] must become a plain cell."""
    need = sh.book.need
    need(isinstance(text, str) and text.strip(" ="), "the formula is empty")

    def this_row(m):
        col = m[2] or m[3]
        if col is None or (m[1] and table and m[1].lower() != table.name.lower()):
            return m[0]
        need(col in columns, f"no column '{col}' for [@{col}]; columns are {', '.join(map(str, columns)) or 'none'}")
        if not table:
            return _ref(at[0], at[1] + columns.index(col))
        return "%s[[#This Row],[%s]]" % (table.name, re.sub(r"(['#@])", r"'\1", col))

    def whole(m):
        if m[1] is None or m[1] not in columns:
            return m[0]
        need(table, f"[{m[1]}] needs an Excel table; this sheet has none, so write the cells, such as $C$2:$C$9")
        return f"{table.name}[{m[1]}]"

    out = _AT.sub(this_row, text.strip().removeprefix("="))
    out = _COLUMN.sub(whole, out)
    out = _NEWER.sub(lambda m: "_xlfn." + m[1].upper() if m[1] else m[0], out)
    bare = re.sub(r'"[^"]*"', "", out)
    need("[@" not in bare, "write this-row references as [@Column] or [@[Column name]], one column each")
    need(bare.count("(") == bare.count(")"), "the formula's brackets don't match")
    return out


def _set(book, sheet, cell, **kw):
    sh, (r, c) = book.sheet(sheet), _pos(cell)
    at = _ref(r, c)
    book.need(len(kw) == 1, "give either 'value' or 'formula'")
    f = sh.cells[r, c].find("m:f", NS) if (r, c) in sh.cells else None
    if f is not None and f.get("t") == "shared" and f.text:
        mates = sh.root.xpath("count(//m:f[@si=$si])", namespaces=NS, si=f.get("si"))
        book.need(mates < 2, f"{at} holds the formula other cells share ({f.get('ref')}), so it can't change alone")
    for a in sh.arrays:
        book.need(a[:2] == a[2:] or not (a[0] <= r <= a[2] and a[1] <= c <= a[3]),
                  f"{at} is part of the array formula in {_ref(*a)}, so it can't change alone")
    table = next((t for t in sh.tables if t.r1 <= r <= t.r2 and t.c1 <= c <= t.c2), None)
    book.need(not (table and r < table.r1 + table.head),
              f"{at} is a column heading of table {table and table.name}; renaming table columns isn't supported")
    v = kw.get("formula", kw.get("value"))
    formula = "formula" in kw or _is_formula(v)
    sh.put(r, c, _formula(sh, v, table.columns if table else [], table, (r, c)) if formula else v, formula=formula)
    return f"{sheet}!{at} set to {'=' + sh.formula(r, c) if formula else v!r}"


def _computed(sh: _Sheet, t: _Table, last: int) -> dict[int, str]:
    """Column -> the formula its next row gets, for the table's computed columns."""
    out, first = {}, t.r1 + t.head
    for c, col in enumerate(t.root.iterfind("m:tableColumns/m:tableColumn", NS), t.c1):
        fs = [sh.formula(r, c) for r in range(first, last + 1)]
        same = bool(fs) and all(f and f == _shift(fs[0], k) for k, f in enumerate(fs))
        stored = col.findtext("m:calculatedColumnFormula", namespaces=NS)
        if same or stored:
            out[c] = _shift(fs[-1], 1) if fs and fs[-1] else stored or _shift(fs[0], len(fs))
    return out


TOTAL = re.compile(r"\s*(grand |sub-?)?totals?\b", re.I)


def _area(sh: _Sheet, table) -> tuple[_Table | None, int, int, list, int]:
    """(table, header row, first column, column names, last row before a table's total row)."""
    t = _find_table(sh, table)
    if t:
        return t, t.r1 + t.head - 1, t.c1, t.columns, t.r2 - t.totals
    head, c1, end, c2 = _plain_range(sh)
    return None, head, c1, [sh.value(head, c) for c in range(c1, c2 + 1)], end


def _data_end(sh: _Sheet, t, head: int, c1: int, names: list, end: int) -> tuple[int, bool]:
    """(last row with data, whether totals follow it)."""
    cols = range(c1, c1 + len(names))
    if t:
        return max((r for r, c in sh.cells if head < r <= end and c in cols and sh.used(r, c)
                    and sh.formula(r, c) is None), default=head), bool(t.totals)
    filled = {}
    for r, c in sh.cells:
        if head < r and c in cols and sh.used(r, c):
            filled.setdefault(r, []).append(c)
    sums = [r for r in sorted(filled) if any(TOTAL.match(str(sh.value(r, c) or "")) for c in filled[r])]
    if not sums:
        return end, False
    more = [r for r in filled if r > sums[0] and r not in sums and len(filled[r]) * 2 > len(names)]
    sh.book.need(not more, f"'{sh.name}' has totals in between its rows, so say where the new ones go with 'after'")
    return max((r for r in filled if r < sums[0]), default=head), True


def _same(have, want) -> bool:
    if isinstance(have, str) and isinstance(want, str):
        return have.strip().lower() == want.strip().lower()
    return have == want and isinstance(have, bool) == isinstance(want, bool)


def _find_rows(sh: _Sheet, where, names: list, head: int, c1: int, last: int) -> list[int]:
    """Data rows whose cells match every column in where, e.g. {"Status": "Cancelled"}."""
    need = sh.book.need
    need(isinstance(where, dict) and where, "needs column values to match, such as {\"Order\": \"A-102\"}")
    for k in where:
        need(k in names, f"no column '{k}'; columns are {', '.join(map(str, names))}")
    hits = [r for r in range(head + 1, last + 1)
            if all(_same(sh.value(r, c1 + names.index(k)), v) for k, v in where.items())]
    if not hits:
        k = next(iter(where))
        seen = list(dict.fromkeys(str(sh.value(r, c1 + names.index(k))) for r in range(head + 1, last + 1)))
        need(False, f"no row has {', '.join(f'{k} = {v}' for k, v in where.items())}; '{k}' holds {', '.join(seen[:12])}")
    return hits


def _append_rows(book, sheet, rows, table=None, after=None):
    sh = book.sheet(sheet)
    need = book.need
    t, head, c1, names, end = _area(sh, table)
    if after is None:
        last, push = _data_end(sh, t, head, c1, names, end)
    else:
        last, push = _find_rows(sh, after, names, head, c1, end)[-1], True
    auto = _computed(sh, t, last) if t else _plain_computed(sh, c1, len(names), head, last)
    need(isinstance(rows, list) and rows, "'rows' must be a list with at least one row")
    free = [c for c in range(c1, c1 + len(names)) if c not in auto]
    filled = []
    for i, row in enumerate(rows, 1):
        if isinstance(row, dict):
            bad = [k for k in row if k not in names]
            need(not bad, f"row {i}: no column '{bad and bad[0]}'; columns are {', '.join(map(str, names))}")
            given = {c1 + names.index(k): v for k, v in row.items()}
        else:
            need(isinstance(row, list) and len(row) <= len(names),
                 f"row {i} must be a list of up to {len(names)} values or an object keyed by column")
            given = dict(zip(free if len(row) <= len(free) else range(c1, c1 + len(names)), row))
        for c in auto:
            need(given.get(c) is None, f"row {i}: column '{names[c - c1]}' is computed, so leave it out")
        filled.append(given)
    room = end - last if t and after is None else 0  # empty rows already in the table
    extra = max(0, len(rows) - room)
    if extra:
        at = last + room + 1
        under = [k for k in sh.cells if k[0] >= at and (not t or t.c1 <= k[1] <= t.c2) and sh.used(*k)]
        need(not t or push or not under,
             f"{_ref(*min(under, default=(1, 1)))} below table {t and t.name} is in use")
        side = [x.name for x in sh.tables if x is not t and x.r1 < at <= x.r2]
        need(not side or not push, f"table {side and side[0]} sits beside these rows, so rows can't go in between")
        sheet_rows.move_rows(book, sh, at, extra, push, head)
        auto = {c: _shift(sh.formula(last, c), 1) if sh.formula(last, c) else f for c, f in auto.items()}
    for i, given in enumerate(filled):
        r = last + 1 + i
        for c in range(c1, c1 + len(names)):
            style = sh.style(r - 1, c) if r - 1 > head else None
            v = given.get(c)
            if c in auto:
                sh.put(r, c, _shift(auto[c], i), style, formula=True)
            elif _is_formula(v):
                sh.put(r, c, _formula(sh, v, names, t, (r, c1)), style, formula=True)
            elif v is not None or style:
                sh.put(r, c, v, style)
        for k in ("ht", "customHeight"):
            if r - 1 > head and r - 1 in sh.rows and sh.rows[r - 1].get("customHeight") and sh.rows[r - 1].get(k):
                sh.rows[r].set(k, sh.rows[r - 1].get(k))
    end = last + len(rows)
    if t and end > t.r2 - t.totals:
        book.touch(t.part)
        t.grow(rows=end - t.r2 + t.totals)
    return f"{sheet}: {len(rows)} rows added at {_ref(last + 1, c1, end, c1 + len(names) - 1)}" + \
        (f" in table {t.name}" if t else "")


def _plain_computed(sh: _Sheet, c1: int, count: int, head: int, last: int) -> dict[int, str]:
    """As _computed, for a sheet without a table: columns where the last row repeats a neighbour's formula."""
    out = {}
    for c in range(c1, c1 + count):
        f, up, down = sh.formula(last, c), sh.formula(last - 1, c) if last - 1 > head else None, sh.formula(last + 1, c)
        if f and (up and f == _shift(up, 1) or down and down == _shift(f, 1)):
            out[c] = _shift(f, 1)
    return out


def _update_rows(book, sheet, where, values, table=None):
    sh = book.sheet(sheet)
    t, head, c1, names, last = _area(sh, table)
    book.need(isinstance(values, dict) and values, "'values' must be columns and their new values")
    for k in values:
        book.need(k in names, f"no column '{k}'; columns are {', '.join(map(str, names))}")
    hits = _find_rows(sh, where, names, head, c1, last)
    for r in hits:
        for k, v in values.items():
            key = "formula" if _is_formula(v) else "value"
            _set(book, sheet, _ref(r, c1 + names.index(k)), **{key: v})
    return f"{sheet}: {', '.join(values)} changed in {len(hits)} rows ({_list(hits)})"


def _delete_rows(book, sheet, where, table=None):
    sh = book.sheet(sheet)
    t, head, c1, names, last = _area(sh, table)
    hits = _find_rows(sh, where, names, head, c1, last)
    book.need(len(hits) < last - head, "that would take out every row; a table keeps at least one")
    side = [x.name for x in sh.tables if x is not t and x.r1 <= hits[-1] and x.r2 >= hits[0]]
    book.need(not side, f"table {side and side[0]} sits beside these rows, so they can't go")
    for r in reversed(hits):
        sheet_rows.move_rows(book, sh, r, -1)
    return f"{sheet}: {len(hits)} rows taken out (they were {_list(hits)})"


def _list(rows: list[int]) -> str:
    return "row " + ", ".join(map(str, rows[:20])) + (f" and {len(rows) - 20} more" if len(rows) > 20 else "")


def _add_column(book, sheet, name, table=None, **kw):
    sh = book.sheet(sheet)
    need, t = book.need, _find_table(sh, table)
    need(isinstance(name, str) and name.strip() and "\n" not in name, "'name' must be one line of text")
    need(len(kw) == 1, "give either 'formula' or 'values'")
    if t:
        need(t.head, f"table {t.name} has no heading row")
        head, c1, last, c2, names = t.r1, t.c1, t.r2 - t.totals, t.c2, t.columns
    else:
        head, c1, last, c2 = _plain_range(sh)
        names = [sh.value(head, c) for c in range(c1, c2 + 1)]
    c, count = c2 + 1, last - head
    need(name.lower() not in [str(n).lower() for n in names], f"there is already a column '{name}'")
    for r in range(head, (t.r2 if t else last) + 1):
        need(not sh.used(r, c), f"{_ref(r, c)} to the right is in use")
    if "formula" in kw:
        formula = _formula(sh, kw["formula"], names, t, (head + 1, c1))
        values = [_shift(formula, i) for i in range(count)]
    else:
        values, formula = kw["values"], None
        need(isinstance(values, list) and len(values) == count, f"'values' must be a list of {count}, one per row")
    sh.put(head, c, name, sh.style(head, c2))
    for r, v in enumerate(values, head + 1):
        if formula is None and _is_formula(v):
            sh.put(r, c, _formula(sh, v, names, t, (r, c1)), sh.style(r, c2), formula=True)
        else:
            sh.put(r, c, v, sh.style(r, c2), formula=formula is not None)
    if t:
        if t.totals and sh.style(t.r2, c2):
            sh.cell(t.r2, c, sh.style(t.r2, c2))
        cols = book.touch(t.part).find("m:tableColumns", NS)
        new = etree.SubElement(cols, M + "tableColumn", name=name, id=str(max(int(x.get("id")) for x in cols) + 1))
        cols.set("count", str(len(cols)))
        if formula and _shift(formula, 1) == formula:
            etree.SubElement(new, M + "calculatedColumnFormula").text = formula
        t.grow(cols=1)
    if count and book.is_date(sh.style(last, c2)) and not isinstance(sh.value(last, c), str):
        book.warnings.append(f"{sheet}: column '{name}' copied a date format from the column to its left")
    return f"{sheet}: column '{name}' added at {_ref(head, c, last, c)}" + (f" in table {t.name}" if t else "")


def _replace_text(book, find, replace, sheet=None):
    book.need(isinstance(find, str) and find and isinstance(replace, str), "'find' and 'replace' must be text")
    hits, heads = 0, []
    for sh in [book.sheet(sheet)] if sheet is not None else book.worksheets():
        for (r, c), el in sh.cells.items():
            if el.get("t") not in ("s", "inlineStr") or el.find("m:f", NS) is not None:
                continue
            old = sh.value(r, c) or ""
            if find not in old:
                continue
            if any(t.r1 <= r < t.r1 + t.head and t.c1 <= c <= t.c2 for t in sh.tables):
                heads.append(f"{sh.name}!{_ref(r, c)}")
                continue
            _swap(sh, r, c, find, replace, old.replace(find, replace))
            hits += 1
    book.need(hits, f"no text cell holds '{find}'" + (f" except table headings {', '.join(heads)}" if heads else ""))
    if heads:
        book.warnings.append(f"'{find}' was left in table column headings: {', '.join(heads)}")
    return f"'{find}' replaced with '{replace}' in {hits} cells"


def _swap(sh: _Sheet, r, c, find, replace, want):
    """Replace inside the runs of a rich text cell; fall back to plain text when a match spans runs."""
    el = sh.cells[r, c]
    src = el.find("m:is", NS) if el.get("t") == "inlineStr" else sh.book.strings[int(el.findtext("m:v", "", NS))]
    runs = etree.Element(M + "is")
    runs.extend(copy.deepcopy(k) for k in src if k.tag in (M + "t", M + "r"))
    for t in runs.iterfind(".//m:t", NS):
        _set_text(t, (t.text or "").replace(find, replace))
    if _text(runs) != want or len(want) > 32767:
        for k in list(runs):
            runs.remove(k)
        sh.book.need(len(want) <= 32767, f"the new text in {_ref(r, c)} is longer than a cell can hold")
        _set_text(etree.SubElement(runs, M + "t"), want)
    for k in list(el):
        el.remove(k)
    el.set("t", "inlineStr")
    el.append(runs)
    sh.book.touch(sh.part)


def _add_sheet(book, name, columns, rows):
    need = book.need
    need(isinstance(name, str) and name.strip() and len(name) <= 31 and not re.search(r"[\[\]:*?/\\]|^'|'$", name),
         "a sheet name needs 1 to 31 characters, without [ ] : * ? / \\ or a quote at either end")
    need(name.lower() not in [n.lower() for n in book.sheets], f"there is already a sheet '{name}'")
    need(isinstance(columns, list) and columns, "'columns' must list at least one heading")
    need(isinstance(rows, list) and all(isinstance(r, list) and len(r) <= len(columns) for r in rows),
         f"each row must be a list of up to {len(columns)} values")
    n = 1
    while f"xl/worksheets/sheet{n}.xml" in book.parts:
        n += 1
    part = f"xl/worksheets/sheet{n}.xml"
    book.add_part(part, (
        f'<worksheet xmlns="{NS["m"]}" xmlns:r="{NS["r"]}"><dimension ref="A1"/><sheetViews><sheetView '
        'workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/><selection '
        'pane="bottomLeft" activeCell="A2" sqref="A2"/></sheetView></sheetViews><sheetFormatPr '
        'defaultRowHeight="15"/><sheetData/></worksheet>').encode(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml")
    rels, ids, k = book.touch(WB_RELS), {r.get("Id") for r in book.tree(WB_RELS)}, 1
    while f"rId{k}" in ids:
        k += 1
    etree.SubElement(rels, "{%s}Relationship" % rels.nsmap[None], Id=f"rId{k}", Type=NS["r"] + "/worksheet",
                     Target=f"worksheets/sheet{n}.xml")
    tabs = book.touch(WB).find("m:sheets", NS)
    tab = etree.SubElement(tabs, M + "sheet", name=name, sheetId=str(max(int(s.get("sheetId")) for s in tabs) + 1))
    tab.set(R + "id", f"rId{k}")
    book.sheets[name] = part
    sh, bold = book.sheet(name), book.bold_style()
    for c, head in enumerate(columns, 1):
        sh.put(1, c, str(head), bold)
    for r, row in enumerate(rows, 2):
        for c, v in enumerate(row, 1):
            if v is not None:
                sh.put(r, c, _formula(sh, v, columns, None, (r, 1)) if _is_formula(v) else v, formula=_is_formula(v))
    return f"sheet '{name}' added with {len(rows)} rows"


RUN = {"set": _set, "append_rows": _append_rows, "update_rows": _update_rows, "delete_rows": _delete_rows, "add_column": _add_column, "replace_text": _replace_text,
       "add_sheet": _add_sheet}


def _apply(book: _Book, i: int, op) -> str:
    name = op.get("op") if isinstance(op, dict) else None
    book.where = f"op {i} ({name})"
    book.need(name in OPS, f"unknown op; ops are {', '.join(OPS)}")
    must, may = OPS[name]
    args = {k: v for k, v in op.items() if k != "op"}
    for k in sorted(must - set(args)):
        book.need(False, f"needs '{k}'")
    for k in sorted(set(args) - must - may):
        book.need(False, f"doesn't know '{k}'; it takes {', '.join(sorted(must | may))}")
    try:
        return RUN[name](book, **args)
    except ValueError as e:
        raise e if str(e).startswith(book.where) else ValueError(f"{book.where}: {e}") from None


# ---------- results ----------

def _fill_results(book: _Book, made: Path, src: Path):
    """Store fresh formula results, and warn about formulas that give an error they didn't give before."""
    fresh, bad = recalc(made), {}
    if fresh is None:
        book.warnings.append("LibreOffice couldn't calculate the file, so results update when Excel opens it")
        return
    now = cells(made)
    for sh in book.worksheets():
        for (r, c), el in sh.cells.items():
            key = sh.name, _ref(r, c)
            got = fresh.get(key)
            if el.find("m:f", NS) is None or not got or got["value"] is None:
                continue
            v, had = got["value"], now[key]["value"]
            if got["error"]:
                bad[key] = f"{sh.name}!{key[1]}: ={sh.formula(r, c)} gives {v}"
            elif type(v) is not type(had) or v != had:
                _result(el, v)
                book.touch(sh.part)
    if bad:
        before = {k for k, d in cells(src).items() if d["error"]}
        if set(bad) - before:
            before |= {k for k, d in (recalc(src) or {}).items() if d["error"]}
        book.warnings += [msg for k, msg in bad.items() if k not in before]


def _backup(path: Path, root) -> Path:
    folder = safe(".luma/backups", Path(root) if root else path.parent)
    folder.mkdir(parents=True, exist_ok=True)
    stem, n = f"{path.stem}-{time.strftime('%Y%m%d-%H%M%S')}", 1
    dest = folder / (stem + path.suffix)
    while dest.exists():
        n += 1
        dest = folder / f"{stem}-{n}{path.suffix}"
    shutil.copy2(path, dest)
    return dest


# ---------- public ----------

def read(path, root=None, sheet=None, max_rows=50) -> dict:
    """What a workbook holds: each sheet's size, tables and first rows, keyed by row number and starting at the first
    column of its size."""
    book = _Book(safe(path, root))
    book.need(sheet is None or sheet in book.sheets, f"no sheet '{sheet}'; sheets are {', '.join(book.sheets)}")
    out = []
    for name in [sheet] if sheet is not None else book.sheets:
        info = {"name": name, "size": "", "tables": [], "rows": {}}
        out.append(info)
        if not book.sheets[name].startswith("xl/worksheets/"):
            continue
        sh = book.sheet(name)
        info["tables"] = [{"name": t.name, "ref": t.root.get("ref"), "columns": t.columns} for t in sh.tables]
        box = sh.extent()
        if box:
            info["size"] = _ref(*box)
            info["rows"] = {r: [_shown(sh, r, c) for c in range(box[1], box[3] + 1)]
                            for r in range(box[0], min(box[2], box[0] + max_rows - 1) + 1)}
    return {"sheets": out, "has": [k for k, pat in HOLDS.items() if any(re.match(pat, p) for p in book.parts)]}


def to_csv(path, root=None) -> list[str]:
    """Write every sheet's values (formula results, dates as YYYY-MM-DD) to <stem>.<sheet>.csv beside the workbook."""
    src = safe(path, root)
    book, out = _Book(src), []
    base = Path(root).resolve() if root is not None else src.parent
    for name, part in book.sheets.items():
        sh = book.sheet(name) if part.startswith("xl/worksheets/") else None
        box = sh.extent() if sh else None
        if not box:
            continue
        p = src.with_name(f"{src.stem}.{re.sub(r'[^\w -]', '_', name)}.csv")
        with p.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows([sh.value(r, c) for c in range(box[1], box[3] + 1)] for r in range(box[0], box[2] + 1))
        out.append(str(p.relative_to(base)))
    return out


def _shown(sh: _Sheet, r, c):
    f, v = sh.formula(r, c), sh.value(r, c)
    return v if f is None else f"={f}" if v is None else f"={f} -> {v}"


def edit(path, ops, out_path=None, root=None) -> dict:
    """Apply ops to a workbook. Without out_path the file is replaced, after a backup in .luma/backups."""
    src = safe(path, root)
    dest = safe(out_path, root) if out_path else src
    book = _Book(src)
    book.need(dest.suffix.lower() == src.suffix.lower(), f"the new file must also end in {src.suffix}")
    book.need(isinstance(ops, list) and ops, "'ops' must be a list with at least one op")
    changed = [_apply(book, i, op) for i, op in enumerate(ops, 1)]
    book.where = src.name
    for sh in book.open.values():
        if sh.part in book.dirty:
            sh.measure()
    book.recalc_on_load()
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".luma-", suffix=src.suffix, dir=dest.parent)
    os.close(fd)
    out = {"path": str(dest), "changed": changed, "warnings": book.warnings}
    try:
        book.save(Path(tmp))
        _fill_results(book, Path(tmp), src)
        book.save(Path(tmp))
        shutil.copymode(src, tmp)
        if dest.exists():
            out["backup"] = str(_backup(dest, root))
        os.replace(tmp, dest)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return out


from . import sheet_rows  # noqa: E402  (last, because it uses the names above)
