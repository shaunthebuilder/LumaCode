"""Workbook sheets made to be read at a glance: dashboard and tracker. sheet.py writes the workbook around them.

  dashboard: {"title", "subtitle"?, "inputs"?: [{"label", "value", "format"?, "min"?, "max"?, "options"?, "note"?}], "kpis": [{"label", "formula": "=SUM(Sales[Revenue])", "format"?, "note"?, "good"?}],
              "charts"?: [{"title", "type", "from": sheet, "by": column, "values": [columns] or "count", "agg"?,
                           "sort"?, "top"?, "highlight"?}],
              "tables"?: [{"title"?, "from", "columns", "sort"?, "top"?}], "notes"?: [str]}
  tracker:   {"title"?, "source"?, "columns": [as a table, plus formats status, choice and progress, "options"?],
              "rows" or "csv", "done"?: [status], "due"?: date column, "gantt"?: {"start", "end", "unit"?: day|week}}

Charts read live formulas on one helper sheet, "Chart data". The categories there are typed, so each block ends with a
"Not shown" row that stops being 0 when the source gains a category the chart lacks; check() reports that."""
from __future__ import annotations

import re
from datetime import date, timedelta

from xlsxwriter.utility import xl_rowcol_to_cell

from .sheet import (
    NUMERIC, VALIDATORS, WRITERS, _check_table, _height, _lines, _need, _page, _rows, _shown, _table, _table_name,
    _title, ref)

HELPER = "Chart data"
NOT_SHOWN = "Not shown"
CHARTS = {"column": {"type": "column"}, "bar": {"type": "bar"}, "line": {"type": "line"}, "area": {"type": "area"},
          "stacked": {"type": "column", "subtype": "stacked"}, "donut": {"type": "doughnut"}}
KPI_FORMATS = ("int", "number", "money", "percent", "text")
COUNTABLE = (*NUMERIC, "progress")
LAST = 23  # columns A to X; content runs from B to X
COL_W, COL_PX, CHART_ROWS, ROW_PT = 5.0, 40, 15, 18
STATUSES = ["Not started", "In progress", "At risk", "Blocked", "Done"]
DONE_WORDS = ("done", "complete", "completed", "closed")
ASKED = "Inputs"  # how a formula names a dashboard's own inputs: Inputs[Loan rate]
INPUT_FORMATS = ("int", "number", "money", "percent", "date", "text")
TONES = {"in progress": "info", "at risk": "gold", "blocked": "negative", "late": "negative", "overdue": "negative"}
SPARE = 200  # rows under a tracker that already behave like it
MAX_PERIODS = 60


# ---------- validation ----------

def _text(v, where: str, required: bool = True) -> None:
    if v is None and not required:
        return
    _need(isinstance(v, str) and (v.strip() or not required) and len(v) < 2000, where, "must be text")


def _items(s: dict, key: str, low: int, high: int, where: str, kind: type = dict) -> list:
    got = s.get(key, [])
    _need(isinstance(got, list) and low <= len(got) <= high and all(isinstance(x, kind) for x in got),
          f"{where}, {key}", f"must be a list of {low} to {high} {'objects' if kind is dict else 'texts'}")
    return got


def _whole(v, low: int, high: int, where: str) -> None:
    _need(v is None or type(v) is int and low <= v <= high, where, f"must be a whole number from {low} to {high}")


def _sources(spec: dict) -> dict[str, tuple[str, list[str]]]:
    """Sheet name -> (Excel table name, column names), for every sheet that holds a table."""
    out, used = {}, set()
    for s in spec["sheets"]:
        if isinstance(s, dict) and s.get("type") in ("table", "tracker") and isinstance(s.get("name"), str):
            cols = s.get("columns") if isinstance(s.get("columns"), list) else []
            out[s["name"]] = _table_name(s["name"], used), [c.get("name") for c in cols if isinstance(c, dict)]
    return out


def _asked(spec: dict) -> dict[str, str]:
    """An input's label -> the name its cell carries in Excel, such as Loan_rate."""
    used = {t.lower() for t, _ in _sources(spec).values()} | {"r", "c"}
    return {k["label"]: _table_name(k["label"], used) for s in spec["sheets"] if isinstance(s, dict) and s.get("type") == "dashboard" and isinstance(s.get("inputs"), list)
            for k in s["inputs"] if isinstance(k, dict) and isinstance(k.get("label"), str)}


def _formula(f: str, spec: dict, where: str, own: str | None = None) -> str:
    """The formula with Sheet[Column] turned into the real table name; text in quotes is left alone.
    own is the sheet whose table the formula sits in: there [@Column] is this row and [Column] the whole column."""
    known = {k: v for sheet, v in _sources(spec).items() for k in (v[0], sheet)}
    asked = {} if ASKED in known else _asked(spec)
    if asked:
        known[ASKED] = ASKED, list(asked)
    names = "|".join(re.escape(n) for n in sorted(known, key=len, reverse=True))
    pattern = re.compile(rf"(?:(?<![\w.])({names or '(?!)'})|([\w.]*))\[(?:@\[?([^\[\]]+)\]\]?|([^\[\]]*)(\]?))")

    def swap(m):
        sheet = m[1] or (own if not m[2] else None)
        _need(not m[3] or sheet and sheet == own, where, "[@Column] is for a table's own rows; use Sheet[Column] here")
        _need(sheet, where, f"no table sheet '{m[2]}'; there is {', '.join(_sources(spec)) or 'none'}")
        table, cols = known[sheet]
        if sheet == ASKED and asked and not m[3]:
            _need(m[5] and m[4] in asked, where, f"no input '{m[4]}'; there is {', '.join(asked)}")
            return asked[m[4]]
        if m[3]:
            _need(m[3] in cols, where, f"no column '{m[3]}'; there is {', '.join(map(str, cols))}")
            return f"{table}[[#This Row],[{m[3]}]]"
        _need(m[5] and m[4] in cols, where, f"no column '{m[4]}' in '{sheet}'; it has {', '.join(map(str, cols))}")
        return f"{table}[{m[4]}]"
    return "".join(p if p.startswith('"') else pattern.sub(swap, p) for p in re.split(r'("[^"]*")', f))


def _source(spec: dict, name, where: str, root) -> dict:
    """The table or tracker sheet called name, already checked."""
    for s in spec["sheets"]:
        if name in _sources(spec) and isinstance(s, dict) and s.get("name") == name:
            VALIDATORS[s["type"]](spec, s, f"sheet '{name}'", root)
            return s
    raise ValueError(f"{where}: no table or tracker sheet '{name}'; there is {', '.join(_sources(spec)) or 'none'}")


def _pick(name, cols: dict, where: str) -> dict:
    _need(isinstance(name, str) and name in cols, where, f"no column '{name}'; there is {', '.join(cols)}")
    return cols[name]


def _check_dashboard(spec: dict, s: dict, where: str, root) -> None:
    _text(s.get("title"), f"{where}, title")
    _text(s.get("subtitle"), f"{where}, subtitle", False)
    labels = []
    for i, k in enumerate(_items(s, "inputs", 0, 15, where)):
        at = f"{where}, inputs[{i}]"
        _text(k.get("label"), f"{at}.label")
        _need(len(k["label"]) <= 40 and not re.search(r"[\[\]#'@\n]", k["label"]), f"{at}.label", "must be 40 characters or fewer, without [ ] # ' @")
        _need(k["label"].lower() not in labels, f"{at}.label", f"'{k['label']}' is used twice")
        labels.append(k["label"].lower())
        kind, v = k.get("format", "number"), k.get("value")
        _need(kind in INPUT_FORMATS, f"{at}.format", f"must be one of {', '.join(INPUT_FORMATS)}")
        _need(isinstance(v, str) and v.strip() if kind in ("text", "date") else type(v) in (int, float), f"{at}.value", "must be the starting figure (a percentage as 0.085), or text for text and date")
        if kind == "date":
            _need(re.fullmatch(r"\d{4}-\d\d-\d\d", v), f"{at}.value", "must look like 2026-12-31")
        for key in ("min", "max"):
            _need(k.get(key) is None or type(k[key]) in (int, float) and kind not in ("text", "date"), f"{at}.{key}", "must be a number")
        _need(k.get("options") is None or isinstance(k["options"], list) and 2 <= len(k["options"]) <= 20 and v in k["options"], f"{at}.options", "must be a list of 2 to 20 that holds the value")
        _text(k.get("note"), f"{at}.note", False)
    if labels:
        _need(ASKED not in _sources(spec), f"{where}, inputs", f"the sheet name '{ASKED}' is kept for these; leave that sheet out, or rename it")
        _need(sum(bool(x.get("inputs")) for x in spec["sheets"] if isinstance(x, dict) and x.get("type") == "dashboard") == 1, f"{where}, inputs", "only one dashboard can hold them")
    for i, k in enumerate(_items(s, "kpis", 1, 6, where)):
        at = f"{where}, kpis[{i}]"
        _text(k.get("label"), f"{at}.label")
        at = f"{where}, kpi '{k['label']}'"
        _need(isinstance(k.get("formula"), str) and re.match("=.", k["formula"]), f"{at}, formula",
              "must start with =")
        _formula(k["formula"], spec, f"{at}, formula")
        _need(k.get("format", "number") in KPI_FORMATS, f"{at}, format", f"must be one of {', '.join(KPI_FORMATS)}")
        _need(k.get("good") in (None, True, False), f"{at}, good", "must be true or false")
        _text(k.get("note"), f"{at}, note", False)
        if (k.get("note") or "").startswith("="):
            _formula(k["note"], spec, f"{at}, note")
    for i, c in enumerate(_items(s, "charts", 0, 6, where)):
        _text(c.get("title"), f"{where}, charts[{i}].title")
        _check_chart(spec, c, f"{where}, chart '{c['title']}'", root)
    for i, t in enumerate(_items(s, "tables", 0, 2, where)):
        at = f"{where}, tables[{i}]"
        _text(t.get("title"), f"{at}.title", False)
        cols = {c["name"]: c for c in _source(spec, t.get("from"), f"{at}.from", root)["columns"]}
        for name in _items(t, "columns", 2, 6, at, str) + ([t["sort"]] if t.get("sort") is not None else []):
            _pick(name, cols, at)
        _whole(t.get("top"), 3, 10, f"{at}.top")
    for i, n in enumerate(_items(s, "notes", 0, 4, where, str)):
        _text(n, f"{where}, notes[{i}]")
    if s.get("charts"):
        _need(all(not isinstance(x, dict) or str(x.get("name")).lower() != HELPER.lower() for x in spec["sheets"]),
              f"{where}, charts", f"the sheet name '{HELPER}' is kept for the chart figures; rename yours")


def _check_chart(spec: dict, c: dict, where: str, root) -> None:
    _need(not c["title"].startswith("="), f"{where}, title", "must be plain text")
    for key, ok, default in (("type", tuple(CHARTS), None), ("agg", ("sum", "avg", "count"), "sum"),
                             ("sort", ("desc", "asc", "none"), "none")):
        _need(c.get(key, default) in ok, f"{where}, {key}", f"must be one of {', '.join(ok)}")
    _whole(c.get("top"), 3, 12, f"{where}, top")
    src = _source(spec, c.get("from"), f"{where}, from", root)
    cols = {x["name"]: x for x in src["columns"]}
    by = _pick(c.get("by"), cols, f"{where}, by")
    _need("formula" not in by, f"{where}, by", "must be a typed column, not a formula")
    if c.get("values") != "count":
        _need(isinstance(c.get("values"), list) and 1 <= len(c["values"]) <= 4, f"{where}, values",
              'must be a list of 1 to 4 columns, or "count"')
        for v in c["values"]:
            kind = _pick(v, cols, f"{where}, values").get("format", "text")
            _need(kind in COUNTABLE or c.get("agg") == "count", f"{where}, values", f"'{v}' is not a number column")
    one = len(_series(c)) == 1
    _need(c["type"] != "donut" or one and c.get("agg") != "avg", f"{where}, type",
          "a donut shows parts of one total: use one column, and sum or count")
    if c.get("highlight") is not None:
        _need(one and c["type"] in ("column", "bar"), f"{where}, highlight",
              "needs a column or bar chart of one series")
        rows = _rows(plain(src), f"sheet '{src['name']}'", root)
        labels = [str(_label(v)) for v, _ in _groups(rows, list(cols).index(c["by"]))]
        _need(str(c["highlight"]) in labels, f"{where}, highlight",
              f"no category '{c['highlight']}'; there is {', '.join(labels[:12])}")


def plain(s: dict, progress: str = "progress") -> dict:
    """The tracker as a table: status and choice columns are text."""
    kinds = {"status": "text", "choice": "text", "progress": progress}
    return {**s, "columns": [{**c, "format": kinds.get(c.get("format", "text"), c.get("format", "text"))}
                             for c in s["columns"]]}


def _check_tracker(spec: dict, s: dict, where: str, root) -> None:
    cols = s.get("columns")
    _need(isinstance(cols, list) and cols and all(isinstance(c, dict) for c in cols), f"{where}, columns",
          "must be a list of objects")
    _need(all(isinstance(c.get("format", "text"), str) for c in cols), f"{where}, columns", "format must be text")
    _check_table(spec, plain(s, "percent"), where, root)
    rows = _rows(plain(s), where, root)
    for i, c in enumerate(cols):
        at, kind = f"{where}, column '{c['name']}'", c.get("format", "text")
        _need(c.get("total") is None and c.get("rule") is None, at, "a tracker has no total or rule; its strip counts")
        values = [r[i] for r in rows if r[i] is not None]
        if kind in ("status", "choice"):
            _need("formula" not in c, f"{at}, formula", f"a {kind} column is typed")
            opts = _options(c)
            _need(isinstance(opts, list) and opts and all(isinstance(o, str) and o.strip() == o and o for o in opts)
                  and not any(re.search(r'[,"]', o) for o in opts), f"{at}, options",
                  "must be a list of texts without commas or double quotes")
            _need(len(",".join(opts)) <= 255, f"{at}, options", "are over the 255 characters a dropdown can hold")
            odd = [v for v in values if v not in opts]
            _need(not odd, f"{at}, rows", f"'{(odd or [''])[0]}' is not one of {', '.join(opts)}")
        if kind == "progress":
            _need(all(0 <= v <= 1 for v in values), f"{at}, rows", "progress runs from 0 to 1")
    status = [c for c in cols if c.get("format") == "status"]
    _need(len(status) <= 1, f"{where}, columns", "only one status column")
    if s.get("done") is not None:
        _need(status and isinstance(s["done"], list) and all(d in _options(status[0]) for d in s["done"]),
              f"{where}, done", "must be a list of values from the status column")
    dates = {c["name"]: c for c in cols if c.get("format") == "date"}
    if s.get("due") is not None:
        _pick(s["due"], dates, f"{where}, due")
    if s.get("gantt") is not None:
        _check_gantt(s, dates, rows, f"{where}, gantt")


def _check_gantt(s: dict, dates: dict, rows: list, where: str) -> None:
    g = s["gantt"]
    _need(isinstance(g, dict) and g.get("unit", "week") in ("day", "week"), f"{where}.unit", "must be day or week")
    for key in ("start", "end"):
        _need("formula" not in _pick(g.get(key), dates, f"{where}.{key}"), f"{where}.{key}", "must be a typed column")
    spans = _spans(s, rows)
    _need(spans, where, "no row has both dates")
    for n, a, b in spans:
        _need(a <= b, f"{where}, row {n}", f"ends {b} before it starts {a}")


def _options(c: dict) -> list:
    return c.get("options", STATUSES if c.get("format") == "status" else None)


def _spans(s: dict, rows: list) -> list[tuple[int, date, date]]:
    names = [c["name"] for c in s["columns"]]
    a, b = names.index(s["gantt"]["start"]), names.index(s["gantt"]["end"])
    return [(n, r[a], r[b]) for n, r in enumerate(rows, 1) if r[a] and r[b]]


# ---------- chart data ----------

def _groups(rows: list, i: int) -> list[tuple[object, list[int]]]:
    """(category, row numbers) in first-seen order. Dates become the first of their month, in time order. Case is
    ignored, as SUMIFS does, so one category is never counted twice."""
    seen: dict[str, tuple] = {}
    for n, r in enumerate(rows):
        v = r[i].replace(day=1) if isinstance(r[i], date) else r[i] if r[i] != "" else None
        key = f"{v:.15g}" if isinstance(v, (int, float)) else str(v).casefold() if v is not None else ""
        seen.setdefault(key, (v, []))[1].append(n)
    out = list(seen.values())
    if any(isinstance(v, date) for v, _ in out):
        out.sort(key=lambda g: g[0] or date.max)
    return out


def _label(v):
    return "(blank)" if v is None else f"{v:%b %Y}" if isinstance(v, date) else v


def _series(c: dict) -> list[str]:
    return ["Count"] if c["values"] == "count" or c.get("agg") == "count" else c["values"]


def _cells(book, sheet: str, col: str) -> list:
    """A column's values; a computed column gives its first-pass results, or None in the first pass."""
    t = book.tables[sheet]
    i = t["cols"].index(col)
    return [r[i] if r[i] is not None else book.values.get((sheet, xl_rowcol_to_cell(t["first"] + n, i)))
            for n, r in enumerate(t["rows"])]


def _agg(values: list, agg: str):
    nums = [v for v in values if isinstance(v, (int, float))]
    return (sum(nums) / len(nums) if nums else "") if agg == "avg" else sum(nums)


def _figures(book, c: dict) -> list[tuple[object, list]]:
    """(category, one figure per series) in chart order, after sort and top."""
    t, agg = book.tables[c["from"]], c.get("agg", "sum")
    groups = _groups(t["rows"], t["cols"].index(c["by"]))
    if _series(c) == ["Count"] and (c["values"] == "count" or agg == "count"):
        out = [(v, [len(ns)]) for v, ns in groups]
    else:
        data = [_cells(book, c["from"], name) for name in c["values"]]
        out = [(v, [_agg([d[n] for n in ns], agg) for d in data]) for v, ns in groups]
    size = lambda f: f[1][0] or 0  # noqa: E731
    if c.get("top"):
        keep = sorted(range(len(out)), key=lambda n: -size(out[n]))[:c["top"]]
        out = [out[n] for n in sorted(keep)]
    if c.get("sort", "none") != "none":
        out.sort(key=size, reverse=c["sort"] == "desc")
    return out


def _criteria(by: str, v, cell: str) -> str:
    """The SUMIFS condition for one category, safe for text that reads as an operator or a wildcard."""
    if isinstance(v, date):
        nxt = (v + timedelta(days=32)).replace(day=1)
        return f'{by},">="&DATE({v.year},{v.month},1),{by},"<"&DATE({nxt.year},{nxt.month},1)'
    if v is None:
        return f'{by},"="'
    if isinstance(v, str) and re.search(r"[*?~]|^[<>=]", v):
        return f'{by},"="&"' + re.sub(r"([*?~])", r"~\1", v).replace('"', '""') + '"'
    return f"{by},{cell}"


def _kind(book, c: dict, name: str) -> str:
    return "int" if _series(c) == ["Count"] else book.tables[c["from"]]["formats"][name]


def _header(name: str):
    """A column called 2026 is a number here, so it isn't reported as a number stored as text."""
    return int(name) if re.fullmatch(r"[1-9]\d{0,14}", name) else name


def _helper(book):
    """The shared helper sheet and the next free row on it."""
    ws = book.wb.get_worksheet_by_name(HELPER)
    if ws:
        return ws, ws.dim_rowmax + 3
    ws = book.wb.add_worksheet(HELPER)
    _page(book, ws, False)
    _title(book, ws, {"name": HELPER, "source": "The dashboard charts read from here. Each figure is worked out from "
                                                "its table; a Not shown row catches what a chart leaves out."})
    ws.set_column(0, 0, 34)
    ws.set_column(1, 4, 18)
    return ws, 3


def _block(book, c: dict) -> tuple[list, int]:
    """Write one chart's figures; returns them and the row of their header."""
    ws, row = _helper(book)
    figures, names, agg = _figures(book, c), _series(c), c.get("agg", "sum")
    count, by = names == ["Count"], ref(book, f"{c['from']}.{c['by']}")
    ws.write_string(row, 0, c["title"], book.fmt(bold=True, font_color="accent"))
    head = row + 1
    by_kind = book.tables[c["from"]]["formats"][c["by"]]
    for i, name in enumerate([c["by"], *names]):
        ws.write(head, i, _header(name), book.fmt(bold=True, font_color="soft", bottom=1, bottom_color="muted",
                                                  align="right" if i else "left"))
    first, last = head + 1, head + len(figures)
    for n, (v, _) in enumerate(figures):
        num = "General" if isinstance(v, (str, date, type(None))) else book.num(by_kind)
        _write(ws, first + n, 0, _label(v), book.fmt(font_color="ink", align="left", num_format=num))
    for i, name in enumerate(names, 1):
        fmt = {"num_format": book.num(_kind(book, c, name)), "align": "right"}
        col = None if count else ref(book, f"{c['from']}.{name}")
        for n, (v, got) in enumerate(figures):
            crit = _criteria(by, v, xl_rowcol_to_cell(first + n, 0, col_abs=True))
            f = (f"=COUNTIFS({crit})" if count else f'=IFERROR(AVERAGEIFS({col},{crit}),"")' if agg == "avg"
                 else f"=SUMIFS({col},{crit})")
            _live(book, ws, first + n, i, f, got[i - 1], book.fmt(font_color="ink", **fmt))
        if agg != "avg" or count:
            span = f"{xl_rowcol_to_cell(first, i)}:{xl_rowcol_to_cell(last, i)}"
            whole = f"ROWS({by})" if count else f"SUM({col})"
            rows = book.tables[c["from"]]["rows"]
            total = len(rows) if count else _agg(_cells(book, c["from"], name), "sum")
            _live(book, ws, last + 1, i, f"=ROUND({whole}-SUM({span}),6)",
                  round(total - sum(got[i - 1] for _, got in figures), 6), book.fmt(font_color="muted", **fmt))
    if agg != "avg" or count:
        ws.write_string(last + 1, 0, f"{NOT_SHOWN} (outside the top {c['top']})" if c.get("top") else NOT_SHOWN,
                        book.fmt(font_color="muted"))
    return figures, head


def _live(book, ws, row: int, col: int, f: str, value, fmt) -> None:
    """A formula with the result we know. A sort on computed figures moves rows between the two passes, so the first
    pass can't supply it."""
    book.values[ws.get_name(), xl_rowcol_to_cell(row, col)] = value
    book.formula(ws, row, col, f, fmt)


def chart_issues(cells: dict) -> list[dict]:
    """Charts that no longer add up to their source, for check()."""
    out = []
    for (sheet, a1), c in cells.items():
        label = cells.get((sheet, "A" + a1.lstrip("ABCDE")), {}).get("value")
        if sheet == HELPER and a1[0] != "A" and label == NOT_SHOWN and c["value"] not in (0, "", None):
            out.append({"sheet": sheet, "cell": a1, "kind": "chart data",
                        "detail": f"{c['value']} of the source is in no category; add the missing one to the chart"})
    return out


# ---------- dashboard ----------

def _write(ws, row: int, col: int, v, fmt) -> None:
    if v is None:
        ws.write_blank(row, col, None, fmt)
    elif isinstance(v, date):
        ws.write_datetime(row, col, v, fmt)
    else:
        (ws.write_string if isinstance(v, str) else ws.write_number)(row, col, v, fmt)


def _put(ws, row: int, a: int, b: int, v, fmt) -> None:
    """One value across columns a to b."""
    if b > a:
        ws.merge_range(row, a, row, b, "", fmt)
    _write(ws, row, a, v, fmt)


def _dashboard(book, ws, s: dict) -> None:
    ws.set_column(0, LAST, COL_W)
    ws.set_row(0, 36, band := book.fmt(bg_color="dark"))
    ws.set_row(1, 24, band)
    for row in (0, 1):
        ws.write_blank(row, 0, None, band)
    _put(ws, 0, 1, LAST, s["title"], book.fmt(font_name=book.t["fonts"]["head"], font_size=20, bold=True,
                                              font_color="on_dark", bg_color="dark"))
    _put(ws, 1, 1, LAST, s.get("subtitle") or None, book.fmt(font_color="on_dark_muted", bg_color="dark", valign="top"))
    ws.set_row(2, 8)
    _kpis(book, ws, s["kpis"], 3)
    ws.set_row(6, 12)
    row = _charts(book, ws, s.get("charts", []), _inputs(book, ws, s["inputs"], 7) if s.get("inputs") else 7)
    row = _tables(book, ws, s.get("tables", []), row)
    for text in s.get("notes", []):
        ws.set_row(row, _height(_lines(text, LAST * COL_W)))
        _put(ws, row, 1, LAST, f"•  {text}", book.fmt(font_color="soft", text_wrap=True))
        row += 1
    ws.print_area(0, 0, row - 1, LAST)
    ws.fit_to_pages(1, 1)
    ws.center_horizontally()
    if row > 32:  # taller than a landscape page is wide
        ws.set_portrait()


def _tidy(kind: str, vals: list) -> str:
    """The format to show numbers in: no decimals once they reach the thousands."""
    return "int" if kind == "number" and any(isinstance(v, (int, float)) and abs(v) >= 1000 for v in vals) else kind


def _kpis(book, ws, kpis: list, row: int) -> None:
    gap = 2 if len(kpis) == 5 else 1  # five equal cards only fill the width with wider gaps
    w = (LAST - gap * (len(kpis) - 1)) // len(kpis)
    cur = book.spec.get("currency", "")
    vals = [book.value(ws, row + 1, 1 + i * (w + gap)) for i in range(len(kpis))]
    kinds = [_tidy(k.get("format", "number"), [v]) for k, v in zip(kpis, vals)]
    shown = [_shown(v, kind, cur) for v, kind in zip(vals, kinds)]
    book.figures.update(zip((k["label"] for k in kpis), shown))
    size = max(12, min(22, int((w * COL_PX - 16) / (0.75 * max(1, *map(len, shown))))))
    lines = 1
    for i, k in enumerate(kpis):
        a, b = 1 + i * (w + gap), i * (w + gap) + w
        card = {"bg_color": "card", "indent": 1, "align": "left"}
        tone = {True: "positive", False: "negative"}.get(k.get("good"), "muted")
        _put(ws, row, a, b, k["label"], book.fmt(font_size=10, font_color="muted", top=2, top_color="accent",
                                                 text_wrap=True, **card))
        fmt = book.fmt(font_name=book.t["fonts"]["num"], font_size=size, bold=True, font_color="accent", shrink=True,
                       num_format=book.num(kinds[i]), **card)
        _put(ws, row + 1, a, b, None, fmt)
        where = f"sheet '{ws.get_name()}', kpi '{k['label']}'"
        book.formula(ws, row + 1, a, _formula(k["formula"], book.spec, where), fmt)
        note, fmt = k.get("note") or "", book.fmt(font_size=10, font_color=tone, text_wrap=True, valign="top", **card)
        live = note.startswith("=")
        was = book.value(ws, row + 2, a, "") if live else ""
        if isinstance(was, (int, float)):  # a bare number: a share reads as a percentage, the rest without a tail
            kind = "percent" if 0 < abs(was) < 1 else "int" if float(was).is_integer() or abs(was) >= 1000 else "number"
            fmt = book.fmt(font_size=10, font_color=tone, text_wrap=True, valign="top", num_format=book.num(kind), **card)
        _put(ws, row + 2, a, b, None if live else note or None, fmt)
        if live:
            book.formula(ws, row + 2, a, _formula(note, book.spec, where), fmt)
            note = str(book.value(ws, row + 2, a, ""))
        lines = max(lines, _lines(note, w * COL_W))
    ws.set_row(row, 8 + 14 * max(_lines(k["label"], w * COL_W) for k in kpis))
    ws.set_row(row + 1, 34)
    ws.set_row(row + 2, 8 + 14 * lines)


def _inputs(book, ws, items: list, row: int) -> int:
    """The figures the owner changes, three to a line beside their labels, each a named cell so that formulas read well."""
    _put(ws, row, 1, LAST, "Change the yellow cells. Everything else follows.", book.fmt(bold=True, font_color="accent", bottom=1, bottom_color="line"))
    ws.set_row(row, 24)
    names = _asked(book.spec)
    for i, k in enumerate(items):
        r, a, kind = row + 1 + i // 3, 1 + 8 * (i % 3), k.get("format", "number")
        ws.set_row(r, 32 if any(len(x["label"]) > 24 for x in items[i // 3 * 3:i // 3 * 3 + 3]) else 24)
        _put(ws, r, a, a + 3, k["label"], book.fmt(font_size=10.5, font_color="soft", text_wrap=True))
        fmt = book.fmt(bold=True, bg_color="#FFF3C4", border=1, border_color="#E3C766", align="right", num_format=book.num(kind))
        _put(ws, r, a + 4, a + 6, date.fromisoformat(k["value"]) if kind == "date" else k["value"], fmt)
        book.wb.define_name(names[k["label"]], f"='{ws.get_name().replace(chr(39), chr(39) * 2)}'!{xl_rowcol_to_cell(r, a + 4, True, True)}")
        lo, hi = k.get("min"), k.get("max")
        rule = {"validate": "list", "source": k["options"]} if k.get("options") else {"validate": "any"} if kind in ("text", "date") or lo is None and hi is None else \
            {"validate": "decimal", **({"criteria": "between", "minimum": lo, "maximum": hi} if None not in (lo, hi) else {"criteria": ">=", "value": lo} if hi is None else {"criteria": "<=", "value": hi}),
             "error_title": "Check this figure", "error_message": f"It should be {f'from {lo} to {hi}' if None not in (lo, hi) else f'{lo} or more' if hi is None else f'{hi} or less'}."}
        if k.get("note"):
            rule.update(input_title=k["label"][:32], input_message=k["note"][:255])
        if len(rule) > 1:
            ws.data_validation(r, a + 4, r, a + 4, rule)
    end = row + 1 + -(-len(items) // 3)
    ws.set_row(end, 12)
    return end + 1


def _charts(book, ws, charts: list, row: int) -> int:
    """Two to a row; the last of an odd count takes the full width. Returns the next free row."""
    for i, c in enumerate(charts):
        wide = i == len(charts) - 1 and i % 2 == 0
        chart = _chart(book, c, (LAST if wide else 11) * COL_PX)
        ws.insert_chart(row, 1 + 12 * (i % 2), chart, {"object_position": 2, "description": c["title"]})
        if wide or i % 2:
            for r in range(row, row + CHART_ROWS + 1):
                ws.set_row(r, ROW_PT)
            row += CHART_ROWS + 1
    return row


def _chart(book, c: dict, width: int):
    figures, head = _block(book, c)
    t, names, n, kind = book.t, _series(c), len(figures), c["type"]
    labels = len(names) == 1 and n <= 12
    kinds = [_tidy(_kind(book, c, name), [row[i] for _, row in figures]) for i, name in enumerate(names)]
    cur = book.spec.get("currency", "")
    said = [f"{_label(v)} " + " / ".join(_shown(x, k, cur) for x, k in zip(row, kinds)) for v, row in figures]
    book.figures[c["title"]] = ", ".join(said[:12]) + (f" and {n - 12} more" if n > 12 else "")
    num = book.num(kinds[0])
    font = lambda role, size=9, **kw: {"name": t["fonts"]["body"], "size": size, "color": t[role],  # noqa: E731
                                        **kw}
    chart = book.wb.add_chart(CHARTS[kind])
    for i, _ in enumerate(names):
        color, line = t["cats"][i], kind == "line"
        s = {"name": [HELPER, head, i + 1], "categories": [HELPER, head + 1, 0, head + n, 0],
             "values": [HELPER, head + 1, i + 1, head + n, i + 1], "gap": 60}
        s.update({"line": {"color": color, "width": 2.25}, "marker": {
            "type": "circle", "size": 5, "fill": {"color": color}, "border": {"color": color}}} if line
            else {"fill": {"color": color}, "border": {"none": True}})
        if kind == "donut":
            colors = [t["cats"][k % len(t["cats"])] for k in range(n)]
            s["points"] = [{"fill": {"color": x}, "border": {"color": "white", "width": 1.5}} for x in colors]
            s["data_labels"] = {"category": True, "percentage": True, "separator": "\n", "font": font("ink"),
                                "custom": [{"font": font(_over(x), bold=True)} for x in colors]}
        elif labels:
            s["data_labels"] = {"value": True, "num_format": num, "font": font("soft"),
                                **({"position": "above"} if line else {})}
        if c.get("highlight") is not None:
            s["points"] = [{"fill": {"color": t["accent" if str(_label(v)) == str(c["highlight"]) else "accent2"]}}
                           for v, _ in figures]
        chart.add_series(s)
    chart.set_title({"name": c["title"], "overlay": False, "layout": {"x": 0.02, "y": 0.03},
                     "name_font": {**font("ink", 12, bold=True), "name": t["fonts"]["head"]}})
    chart.set_chartarea({"border": {"none": True}, "fill": {"color": "white"}})
    chart.set_legend({"position": "bottom", "font": font("soft")} if len(names) > 1 else {"none": True})
    chart.set_size({"width": width, "height": CHART_ROWS * ROW_PT * 4 // 3})
    if kind == "donut":
        chart.set_hole_size(60)
        return chart
    cats = {"label_position": "low", "num_font": font("soft"), "line": {"color": t["line"]}, "major_tick_mark": "none",
            "major_gridlines": {"visible": False}, **({"reverse": True, "crossing": "max"} if kind == "bar" else {})}
    vals = {"num_font": font("muted"), "num_format": num, "line": {"none": True}, "major_tick_mark": "none",
            "visible": not labels,
            "major_gridlines": {"visible": not labels, "line": {"color": t["line"], "width": 0.5}}}
    if kind != "line" and all((v or 0) >= 0 for _, row in figures for v in row):
        vals["min"] = 0  # a cut axis makes bars lie about their size
    (chart.set_y_axis if kind == "bar" else chart.set_x_axis)(cats)
    (chart.set_x_axis if kind == "bar" else chart.set_y_axis)(vals)
    return chart


def _over(color: str) -> str:
    """The text role that reads on this fill."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return "ink" if 0.299 * r + 0.587 * g + 0.114 * b > 135 else "on_dark"


def _tables(book, ws, tables: list, row: int) -> int:
    """Side by side when both are narrow enough, otherwise one under the other."""
    if not tables:
        return row
    half = len(tables) == 2 and all(len(t["columns"]) <= 4 for t in tables)
    if not half:
        for t in tables:
            row = _ranked(book, ws, t, row, 1, LAST) + 1
        return row
    return max(_ranked(book, ws, t, row, 1 + 12 * i, 11 + 12 * i) for i, t in enumerate(tables)) + 1


def _ranked(book, ws, t: dict, row: int, left: int, right: int) -> int:
    """The first rows of a source in order. Live when sorted by a number or a date, so new data re-ranks it; plain
    values otherwise. Returns the row after them."""
    kinds, names, sort = book.tables[t["from"]]["formats"], t["columns"], t.get("sort")
    data = list(zip(*[_cells(book, t["from"], c) for c in names]))
    live = False
    if sort:
        key, down = _cells(book, t["from"], sort), kinds[sort] != "text"
        filled = sorted((n for n, v in enumerate(key) if v is not None), reverse=down,
                        key=lambda n: (isinstance(key[n], str), key[n], -n if down else n))
        data = [data[n] for n in filled + [n for n, v in enumerate(key) if v is None]]
        live = down and len(filled) >= min(len(data), t.get("top") or 5)
    data = data[:t.get("top") or 5]
    title = t.get("title") or (f"Top {len(data)} by {sort}" if sort else f"{t['from']}: first {len(data)} rows")
    ws.set_row(row, 22)
    _put(ws, row, left, right, title, book.fmt(font_name=book.t["fonts"]["head"], font_size=12, bold=True,
                                               font_color="ink"))
    cur = book.spec.get("currency", "")
    texts = [[c, *(_shown(r[i], kinds[c], cur) for r in data)] for i, c in enumerate(names)]
    spans = _split(right - left + 1, [min(40, max(map(len, x))) + 3 for x in texts])
    for n, r in enumerate([names, *data]):
        at = left
        if n:
            ws.set_row(row + 1 + n, ROW_PT * max(_lines(x[n], w * COL_W * 1.1) for x, w in zip(texts, spans)))
        else:
            ws.set_row(row + 1, 20)
        for c, v, w in zip(names, r, spans):
            align = "left" if kinds[c] == "text" else "right"
            fmt = (book.fmt(align=align, font_color="ink", num_format=book.num(kinds[c]), bottom=1, bottom_color="line",
                            text_wrap=kinds[c] == "text") if n else
                   book.fmt(align=align, font_size=10, bold=True, font_color="soft", bg_color="tint_neutral"))
            _put(ws, row + 1 + n, at, at + w - 1, None if n and live else v if n else _header(v), fmt)
            if n and live:
                _live(book, ws, row + 1 + n, at, _nth(book.tables[t["from"]]["table"], c, sort, n, kinds[c] == "text"),
                      _serial(v), fmt)
            at += w
    return row + len(data) + 2


def _nth(table: str, col: str, sort: str, n: int, text: bool) -> str:
    """Column col of the row ranked n by sort, largest first, ties in sheet order. SUMPRODUCT makes Excel and
    LibreOffice work on whole columns without an array formula, which merged cells can't hold."""
    key = f"{table}[{sort}]"
    top = f"LARGE({key},{n})"
    nth = f"{n}-SUMPRODUCT(--({key}>{top}))"
    back = f"SUMPRODUCT(LARGE(({key}={top})*(1000000-ROW({key})+ROW({table}[[#Headers],[{sort}]])),{nth}))"
    return f"=INDEX({table}[{col}],1000000-{back})" + ('&""' if text else "")


def _serial(v):
    """A date as the number Excel stores."""
    return (v - date(1899, 12, 30)).days if isinstance(v, date) else "" if v is None else v


def _split(total: int, needs: list[int]) -> list[int]:
    """Share out the columns by need, at least one each."""
    out = [1] * len(needs)
    for _ in range(total - len(needs)):
        i = max(range(len(needs)), key=lambda k: needs[k] / out[k])
        out[i] += 1
    return out


# ---------- tracker ----------

def _tracker(book, ws, s: dict) -> None:
    t, cols = book.tables[s["name"]], s["columns"]
    _table(book, ws, plain(s))
    status = next((i for i, c in enumerate(cols) if c.get("format") == "status"), None)
    done = _done(s)
    cell = lambda i: xl_rowcol_to_cell(t["first"], i, col_abs=True)  # noqa: E731
    finished = "OR(" + ",".join(f'{cell(status)}="{d}"' for d in done) + ")" if done else "FALSE"
    for i, c in enumerate(cols):
        _behave(book, ws, c, (t["first"], i, t["last"] + SPARE, i), done)
        if c["name"] == s.get("due"):
            ws.conditional_format(t["first"], i, t["last"] + SPARE, i, {
                "type": "formula", "criteria": f'=AND({cell(i)}<>"",{cell(i)}<TODAY(),NOT({finished}))',
                "format": book.wb.add_format({"bold": True, "font_color": book.t["negative"]})})
    if s.get("gantt"):
        _gantt(book, ws, s, finished, cell)
    _strip(book, ws, s, status, done)
    ws.freeze_panes(t["first"], 1)


def _done(s: dict) -> list[str]:
    status = next((c for c in s["columns"] if c.get("format") == "status"), None)
    if not status:
        return []
    return s["done"] if s.get("done") is not None else [o for o in _options(status) if o.lower() in DONE_WORDS]


def _behave(book, ws, c: dict, area: tuple, done: list[str]) -> None:
    """Dropdown, entry check and colours for one column, rows to come included."""
    kind, t = c.get("format", "text"), book.t
    if "formula" not in c:
        rule = {"status": {"validate": "list", "source": _options(c)},
                "choice": {"validate": "list", "source": _options(c)},
                "date": {"validate": "date", "criteria": ">=", "value": date(1900, 1, 1),
                         "error_title": "Not a date", "error_message": "Type a date, such as 31 Mar 2027."},
                "progress": {"validate": "decimal", "criteria": "between", "minimum": 0, "maximum": 1,
                             "error_title": "Progress", "error_message": "Type a share from 0% to 100%."}}.get(kind)
        if rule:
            ws.data_validation(*area, rule)
    if kind == "progress":
        ws.conditional_format(*area, {"type": "data_bar", "bar_solid": True, "bar_color": t["accent2"],
                                      "min_type": "num", "max_type": "num", "min_value": 0, "max_value": 1})
    for o in _options(c) if kind == "status" else []:
        tone = "positive" if o in done else TONES.get(o.lower(), "neutral")
        ws.conditional_format(*area, {"type": "cell", "criteria": "==", "value": f'"{o}"', "format": book.wb.add_format(
            {"bg_color": t[f"tint_{tone}"], "font_color": t["soft" if tone == "neutral" else tone]})})


def _strip(book, ws, s: dict, status: int | None, done: list[str]) -> None:
    """Live counts above the table, one per column. Counts past the last column use four timeline columns each."""
    t = book.tables[s["name"]]
    total = f"ROWS({t['table']}[{t['cols'][0]}])"
    items = [("Total", f"={total}", "int", "accent")]
    if status is not None:
        col = f"{t['table']}[{t['cols'][status]}]"
        used = {r[status] for r in t["rows"]}
        items += [(o, f'=COUNTIFS({col},"{o}")', "int", "ink")
                  for o in [o for o in _options(s["columns"][status]) if o in used][:5]]
        count = "+".join(f'COUNTIFS({col},"{d}")' for d in done) or "0"
        items.append(("% done", f"=({count})/{total}", "progress", "positive"))
    if s.get("due"):
        late = f"{t['table']}[{s['due']}],\"<\"&TODAY()"
        minus = "".join(f'-COUNTIFS({late},{col},"{d}")' for d in done)
        items.append(("Overdue", f"=COUNTIFS({late}){minus}", "int", "ink"))
    row, n = t["header"] - 3, len(t["cols"])
    ws.set_row(row, 18)
    ws.set_row(row + 1, 26)
    for i, (label, f, kind, role) in enumerate(items):
        a = i if i < n else n + 1 + 4 * (i - n) if s.get("gantt") else i + 1
        b = a + 3 if i >= n and s.get("gantt") else a
        base = {"align": "left", "bg_color": "card", "indent": 1}
        _put(ws, row, a, b, label, book.fmt(font_size=10, font_color="muted", shrink=True, top=1, top_color="accent",
                                            **base))
        fmt = book.fmt(font_name=book.t["fonts"]["num"], font_size=16, bold=True, font_color=role,
                       num_format=book.num(kind), **base)
        _put(ws, row + 1, a, b, None, fmt)
        book.formula(ws, row + 1, a, f, fmt)
        if label == "Overdue":
            ws.conditional_format(row + 1, a, row + 1, a, {"type": "cell", "criteria": ">", "value": 0, "format":
                                                           book.wb.add_format({"font_color": book.t["negative"]})})


def _periods(book, s: dict, rows: list) -> tuple[int, int]:
    """(days per period, number of periods) to cover every bar."""
    spans = _spans(s, rows)
    first, last = min(a for _, a, _ in spans), max(b for _, _, b in spans)
    days = (last - first).days + 1
    if s["gantt"].get("unit") == "day" and days <= MAX_PERIODS:
        return 1, days
    weeks = ((last - first).days + first.weekday()) // 7 + 1
    if weeks > MAX_PERIODS:
        book.warnings.append(f"sheet '{s['name']}', gantt: {weeks} weeks; only the first {MAX_PERIODS} are drawn")
    return 7, min(weeks, MAX_PERIODS)


def _gantt(book, ws, s: dict, finished: str, cell) -> None:
    """A timeline drawn with conditional formats, so it follows the dates when they change."""
    t = book.tables[s["name"]]
    step, n = _periods(book, s, t["rows"])
    left, head, names = len(t["cols"]) + 1, t["header"], t["cols"]
    start, end = (names.index(s["gantt"][k]) for k in ("start", "end"))
    ws.set_column(left - 1, left - 1, 2)
    ws.set_column(left, left + max(n, 16) - 1, 3.2)
    ws.set_row(head, 48)
    low = f"MIN({t['table']}[{s['gantt']['start']}])"
    for i in range(n):
        shown = step == 7 or i % 4 == 0
        f = f"={xl_rowcol_to_cell(head, left + i - 1)}+{step}" if i else (
            f"={low}-WEEKDAY({low},3)" if step == 7 else f"={low}")
        book.formula(ws, head, left + i, f, book.fmt(
            font_size=9, font_color="soft", rotation=90, align="center", valign="bottom", bottom=1,
            bottom_color="muted", num_format="d mmm" if shown else ";;;"))
        for r in range(t["first"], t["last"] + 1):
            ws.write_blank(r, left + i, None, book.fmt(bottom=1, bottom_color="line"))
    at = xl_rowcol_to_cell(head, left, row_abs=True)
    bar = f'{cell(start)}<>"",{cell(end)}<>"",{cell(start)}<{at}+{step},{cell(end)}>={at}'
    for rule, role in ((f"=AND({bar},{finished})", "positive"), (f"=AND({bar})", "accent"),
                       (f'=AND({cell(0)}<>"",TODAY()>={at},TODAY()<{at}+{step})', "tint_gold")):
        ws.conditional_format(t["first"], left, t["last"] + SPARE, left + n - 1, {
            "type": "formula", "criteria": rule, "stop_if_true": True,
            "format": book.wb.add_format({"bg_color": book.t[role]})})


WRITERS.update(dashboard=_dashboard, tracker=_tracker)
VALIDATORS.update(dashboard=_check_dashboard, tracker=_check_tracker)
