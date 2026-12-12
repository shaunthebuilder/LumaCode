"""Add or take out whole rows of a workbook opened by sheet_edit, and bring along everything that points at them:
formulas on every sheet, tables, names, chart and pivot source ranges, dropdowns, conditional formats, merged cells,
comments and pictures. A range that ended on the last data row grows to take in rows added below it."""
from __future__ import annotations

import re

from .sheet_edit import NS, WB, _box, _col, _pos, _ref, _Book, _Sheet

NAME = r"(?:'(?:[^']|'')+'|[^\W\d][\w.]*)!"
_REFS = re.compile(
    r'"(?:[^"]|"")*"|\[\d+\][\w.]+![$\w:]+|\[(?:[^\[\]]|\[[^\[\]]*\])*\]'  # text, other files, [table columns]
    rf"|(?<![\w.$!'])({NAME})?(?:(\$?[A-Z]{{1,3}})(\$?)(\d{{1,7}})(?::(\$?[A-Z]{{1,3}})(\$?)(\d{{1,7}}))?"
    r"|(\$?)(\d{1,7}):(\$?)(\d{1,7}))(?![\w.(!])")
SQUARE = ("ref", "sqref", "activeCell")
TEXTS = ("f", "formula", "formula1", "formula2", "sqref", "calculatedColumnFormula", "totalsRowFormula")


class Move:
    """Rows at.. go down by n (n > 0), or rows at..at-n-1 go away (n < 0). shift=False only grows ranges."""

    def __init__(self, sh: _Sheet, at: int, n: int, shift: bool = True, head: int = 0):
        self.sh, self.at, self.n, self.shift, self.head = sh, at, n, shift, head

    def span(self, r1: int, r2: int, grow: bool = True) -> tuple[int, int] | None:
        at, n = self.at, self.n
        if n > 0:
            end = r2 + n * (self.shift and r2 >= at or grow and r1 < r2 == at - 1)
            return r1 + n * (self.shift and r1 >= at), end
        last = at - n - 1
        if at <= r1 and r2 <= last:
            return None
        return (r1 if r1 < at else at if r1 <= last else r1 + n), (r2 if r2 < at else at - 1 if r2 <= last else r2 + n)

    def square(self, text: str) -> str:
        """A list of plain ranges such as a merged cell or the cells a dropdown covers."""
        out = []
        for part in text.split():
            r1, c1, r2, c2 = _box(part.replace("$", ""))
            if got := self.span(r1, r2):
                out.append(_ref(got[0], c1, got[1], c2) if ":" in part else _ref(got[0], c1))
        return " ".join(out)

    def formula(self, text: str, home: str | None, row: int = 0) -> str:
        """Rewrite the references to this sheet. home is the sheet the formula sits on, row its row there. A data
        row's own range, like a running total, only grows when its end is fixed with $."""
        inside = home == self.sh.name and self.head < row < self.at

        def sub(m):
            if not (m[4] or m[9]):
                return m[0]
            if (m[1][:-1].strip("'").replace("''", "'") if m[1] else home) != self.sh.name:
                return m[0]
            one, two, fixed = (m[4], m[7], m[6]) if m[4] else (m[9], m[11], m[10])
            got = self.span(int(one), int(two or one), not inside or bool(fixed))
            if got is None:
                return (m[1] or "") + "#REF!"
            if m[9]:
                return f"{m[1] or ''}{m[8]}{got[0]}:{m[10]}{got[1]}"
            return f"{m[1] or ''}{m[2]}{m[3]}{got[0]}" + (f":{m[5]}{m[6]}{got[1]}" if two else "")
        return _REFS.sub(sub, text)


def move_rows(book: _Book, sh: _Sheet, at: int, n: int, shift: bool = True, head: int = 0) -> None:
    mv = Move(sh, at, n, shift, head)
    for other in book.worksheets():
        _split_shared(other, sh.name)
        for (r, c), el in other.cells.items():
            f = el.find("m:f", NS)
            if f is not None and f.text:
                _set(book, other.part, f, mv.formula(f.text, other.name, r))
    if shift:
        _move_cells(mv)
    for other in book.worksheets():
        _outside(book, mv, other.part, [x for x in other.root if x is not other.data], other.name)
        for t in other.tables:
            _outside(book, mv, t.part, [t.root], other.name)
            t.r1, t.c1, t.r2, t.c2 = _box(t.root.get("ref"))
    for x in book.tree(WB).iterfind("m:definedNames/m:definedName", NS):
        _set(book, WB, x, mv.formula(x.text or "", None))
    for part in [p for p in book.parts if re.match(r"xl/(charts|chartEx)/[^/]+\.xml$", p)]:
        for x in book.tree(part).iter("{*}f"):
            _set(book, part, x, mv.formula(x.text or "", None))
    for part in [p for p in book.parts if re.match(r"xl/pivotCache/pivotCacheDefinition\d+\.xml$", p)]:
        for x in book.tree(part).iter("{*}worksheetSource"):
            if x.get("sheet") == sh.name and x.get("ref"):
                x.set("ref", mv.square(x.get("ref")))
                book.touch(part)
    if shift:
        _attachments(book, mv)


def _set(book, part, el, text):
    if text != (el.text or ""):
        el.text = text
        book.touch(part)


def _split_shared(sh: _Sheet, name: str) -> None:
    """Write out formulas that cells share, where a move could change some of them and not the others."""
    if not any(sh.name == name or name in text.replace("''", "'") for _, _, text in sh.masters.values()):
        return
    for at, text in [(k, sh.formula(*k)) for k, el in sh.cells.items() if el.find("m:f[@t='shared']", NS) is not None]:
        f = sh.cells[at].find("m:f", NS)
        f.attrib.clear()
        f.text = text
    sh.masters = {}
    sh.book.touch(sh.part)


def _move_cells(mv: Move) -> None:
    sh, rows = mv.sh, {}
    sh.book.touch(sh.part)
    for a in sh.arrays:
        sh.book.need(mv.n > 0 and not a[0] < mv.at <= a[2] or mv.n < 0 and not (a[0] < mv.at - mv.n and a[2] >= mv.at),
                     f"the array formula in {_ref(*a)} is in the way")
    for r, row in sh.rows.items():
        got = mv.span(r, r)
        if got is None:
            sh.data.remove(row)
            continue
        rows[got[0]] = row
        row.set("r", str(got[0]))
        for el in row.iterfind("m:c", NS):
            c = _pos(el.get("r"))[1]
            el.set("r", _ref(got[0], c))
            f = el.find("m:f", NS)
            if f is not None and f.get("ref"):
                f.set("ref", mv.square(f.get("ref")))
    sh.rows = rows
    sh.cells = {(r, _pos(el.get("r"))[1]): el for r, row in rows.items() for el in row.iterfind("m:c", NS)}
    sh.arrays = [_box(mv.square(_ref(*a))) for a in sh.arrays]


def _outside(book, mv: Move, part: str, roots: list, home: str) -> None:
    """Everything on a sheet besides its cells, or a table's own part."""
    mine = home == mv.sh.name
    for x in [x for root in roots for x in root.iter() if isinstance(x.tag, str)]:
        kind = x.tag.rpartition("}")[2]
        if kind in TEXTS and x.text:
            if kind != "sqref":
                _set(book, part, x, mv.formula(x.text, home))
            elif mine:
                _set(book, part, x, mv.square(x.text))
        if x.get("location"):
            x.set("location", mv.formula(x.get("location"), None))
        if not mine or kind == "dimension":
            continue
        for key in SQUARE:
            if x.get(key):
                new = mv.square(x.get(key)) or ("A1" if kind == "selection" else "")
                if new != x.get(key):
                    book.touch(part)
                    x.set(key, new) if new else _drop(x)
        if kind == "brk" and mv.shift and x.getparent().tag.endswith("rowBreaks") and (
                got := mv.span(int(x.get("id")), int(x.get("id")))):
            x.set("id", str(got[0]))


def _drop(x) -> None:
    """Take an element out, and its list with it when that leaves the list empty."""
    up = x.getparent()
    up.remove(x)
    if "count" in up.attrib:
        up.set("count", str(len(up)))
    if not len(up) and up.getparent() is not None:
        up.getparent().remove(up)


def _attachments(book, mv: Move) -> None:
    """Pictures, charts and comments that sit at or below the moved rows."""
    part = mv.sh.part
    for p in book.related(part, "/drawing"):
        for anchor in book.tree(p):
            ends = [e for e in (anchor.find("{*}from/{*}row"), anchor.find("{*}to/{*}row")) if e is not None]
            if ends and int(ends[0].text) + 1 >= mv.at + (0 if mv.n > 0 else -mv.n):
                for e in ends:
                    e.text = str(int(e.text) + mv.n)
                book.touch(p)
    for p in book.related(part, "/comments") + book.related(part, "/threadedComment"):
        for x in [x for x in book.tree(p).iter("{*}comment", "{*}threadedComment") if x.get("ref")]:
            new = mv.square(x.get("ref"))
            x.set("ref", new) if new else x.getparent().remove(x)
            book.touch(p)
    for p in book.related(part, "/vmlDrawing"):  # the yellow note boxes, kept as loose XML
        def note(m):
            got = mv.span(int(m[2]) + 1, int(m[2]) + 1)
            return m[1] + (str(got[0] - 1).encode() if got else m[2]) + m[3]
        book.parts[p] = re.sub(rb"(<x:Row>\s*)(\d+)(\s*</x:Row>)", note, book.parts[p])
