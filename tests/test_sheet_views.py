"""Dashboards and trackers: the figures behind the charts, the parts in the file, and the refusals."""
import copy
import json
import re
import zipfile
from collections import defaultdict

import pytest

from lumacode.office import sheet, sheet_views, xlsx_calc

needs_soffice = pytest.mark.skipif(not xlsx_calc.soffice(), reason="LibreOffice is not installed")
REGIONS = ["North", "South", "East", "West"]
ORDERS = [[f"A-{100 + i}", REGIONS[(i * i + i // 5) % 4], f"2026-{9 + i // 6:02d}-{3 + i % 6 * 4:02d}",
           8000 + i * 1370 % 9100, 5200 + i * 910 % 4300] for i in range(24)]
TASKS = [["Agree the scope", "Asha", "Done", "2026-11-02", "2026-11-13", 1],
         ["Map the source data", "Ben", "Done", "2026-11-09", "2026-11-27", 1],
         ["Build the first model", "Chen", "In progress", "2026-11-23", "2026-12-18", 0.6],
         ["Security review", "Dana", "Blocked", "2026-11-30", "2026-12-09", 0.2],
         ["Pilot with two teams", "Asha", "At risk", "2026-12-14", "2027-01-15", 0.1],
         ["Write the guide", "Ben", "Not started", "2027-01-04", "2027-01-22", 0],
         ["Train the teams", "Dana", "Not started", "2027-01-18", "2027-02-05", 0],
         ["Go live", "Chen", "Not started", "2027-02-08", "2027-02-12", 0]]
SPEC = {
    "title": "Orders review", "currency": "$", "sheets": [
        {"name": "Overview", "type": "dashboard", "title": "Orders review", "subtitle": "September to December 2026",
         "kpis": [
             {"label": "Revenue", "formula": "=SUM(Order list[Revenue])", "format": "money",
              "note": '=TEXT(COUNTA(Order list[Order]),"0")&" orders"'},
             {"label": "Margin", "formula": "=SUM(Order list[Margin])/SUM(Order list[Revenue])", "format": "percent",
              "note": "Above the 35% target", "good": True},
             {"label": "Average order", "formula": "=AVERAGE(Order list[Revenue])", "format": "money"},
             {"label": "Tasks blocked", "formula": '=COUNTIFS(Plan[Status],"Blocked")', "format": "int",
              "note": "Security review", "good": False}],
         "charts": [
             {"title": "Revenue by month", "type": "column", "from": "Order list", "by": "Date", "values": ["Revenue"],
              "highlight": "Nov 2026"},
             {"title": "Margin by region", "type": "bar", "from": "Order list", "by": "Region", "values": ["Margin"],
              "sort": "desc"},
             {"title": "Revenue and cost by month", "type": "line", "from": "Order list", "by": "Date",
              "values": ["Revenue", "Cost"]},
             {"title": "Orders by region", "type": "donut", "from": "Order list", "by": "Region", "values": "count"},
             {"title": "Largest three regions", "type": "stacked", "from": "Order list", "by": "Region",
              "values": ["Cost", "Margin"], "top": 3}],
         "tables": [{"from": "Order list", "columns": ["Order", "Region", "Revenue"], "sort": "Revenue"},
                    {"title": "Best margins", "from": "Order list", "columns": ["Order", "Date", "Margin"],
                     "sort": "Margin"}],
         "notes": ["Margin is revenue less cost.", "Months follow the order date."]},
        {"name": "Order list", "type": "table", "columns": [
            {"name": "Order"}, {"name": "Region"}, {"name": "Date", "format": "date"},
            {"name": "Revenue", "format": "money", "total": "sum"}, {"name": "Cost", "format": "money", "total": "sum"},
            {"name": "Margin", "format": "money", "formula": "=[@Revenue]-[@Cost]", "total": "sum"}], "rows": ORDERS},
        {"name": "Plan", "type": "tracker", "title": "Rollout plan", "source": "Owner: programme office", "columns": [
            {"name": "Task"}, {"name": "Owner", "format": "choice", "options": ["Asha", "Ben", "Chen", "Dana"]},
            {"name": "Status", "format": "status"}, {"name": "Start", "format": "date"},
            {"name": "End", "format": "date"}, {"name": "Progress", "format": "progress"}],
         "rows": TASKS, "due": "End", "gantt": {"start": "Start", "end": "End"}}]}


def make(tmp_path, spec):
    (tmp_path / "s.json").write_text(json.dumps(spec), encoding="utf-8")
    return sheet.build("s.json", "book.xlsx", root=tmp_path)


def block(cells, title):
    """{category: [figures]} of one chart on the helper sheet."""
    c = {a1: x["value"] for (s, a1), x in cells.items() if s == "Chart data"}
    row = next(int(a[1:]) for a, v in c.items() if a[0] == "A" and v == title) + 2
    out = {}
    while c.get(f"A{row}"):
        out[c[f"A{row}"]] = [c[f"{x}{row}"] for x in "BCDE" if f"{x}{row}" in c]
        row += 1
    return out


def sums(key, *values):
    out = defaultdict(lambda: [0] * len(values))
    for r in ORDERS:
        for i, v in enumerate(values):
            out[key(r)][i] += v(r)
    return dict(out)


def region(r):
    return r[1]


def month(r):
    return {"09": "Sep", "10": "Oct", "11": "Nov", "12": "Dec"}[r[2][5:7]] + " 2026"


def revenue(r):
    return r[3]


def cost(r):
    return r[4]


def margin(r):
    return r[3] - r[4]


@needs_soffice
@pytest.mark.parametrize("theme", ["blue", "warm"])
def test_figures_add_up(tmp_path, theme):
    got = make(tmp_path, {**SPEC, "theme": theme})
    assert got["warnings"] == []
    said = got["figures"]  # what the writer quotes, so its claims come from the results
    assert said["Revenue"] == f"${sum(map(revenue, ORDERS)):,.0f}" and said["Tasks blocked"] == "1"
    assert said["Orders by region"].count(",") == 3 and " / $" in said["Revenue and cost by month"]
    res = sheet.check(got["path"])
    assert res["ok"], res["issues"]
    stored, fresh = xlsx_calc.cells(got["path"]), xlsx_calc.recalc(got["path"])
    by_region = sums(region, cost, margin)
    top = sorted(by_region, key=lambda k: -by_region[k][0])[:3]
    for cells in (stored, fresh):
        assert block(cells, "Revenue by month") == {**sums(month, revenue), "Not shown": [0]}
        m = block(cells, "Margin by region")
        assert m == {**sums(region, margin), "Not shown": [0]}
        assert list(m)[:4] == sorted(list(m)[:4], key=lambda k: -m[k][0])
        assert block(cells, "Orders by region") == {**sums(region, lambda r: 1), "Not shown": [0]}
        cut = block(cells, "Largest three regions")
        assert {k: cut[k] for k in top} == {k: by_region[k] for k in top}
        assert cut["Not shown (outside the top 3)"] == next(v for k, v in by_region.items() if k not in top)
        assert cells["Overview", "B5"]["value"] == sum(map(revenue, ORDERS))
    plan = {a1: x["value"] for (s, a1), x in fresh.items() if s == "Plan"}
    assert [plan[f"{c}4"] for c in "ABCDEF"] == ["Total", "Not started", "In progress", "At risk", "Blocked", "Done"]
    assert [plan[f"{c}5"] for c in "ABCDEF"] == [8, 3, 1, 1, 1, 2] and plan["H5"] == 0.25


@needs_soffice
def test_a_wrong_not_shown_is_flagged(tmp_path):
    path = make(tmp_path, SPEC)["path"]
    bad = tmp_path / "bad.xlsx"
    with zipfile.ZipFile(path) as a, zipfile.ZipFile(bad, "w") as b:
        for n in a.namelist():
            b.writestr(n, a.read(n).replace(b"ROUND(ROWS(", b"ROUND(2+ROWS("))
    issues = sheet.check("bad.xlsx", root=tmp_path)["issues"]
    assert [(i["sheet"], i["kind"]) for i in issues] == [("Chart data", "chart data")] and "2" in issues[0]["detail"]


@needs_soffice
def test_odd_categories_and_averages(tmp_path):
    rows = [["<5", 1], ["a*", 2], ["ab", 4], ["AB", 8], [None, 16], [2026, 32], ["~x?", None]]
    chart = {"title": "C", "type": "bar", "from": "Q1", "by": "K", "values": ["V"]}
    got = make(tmp_path, {"title": "T", "sheets": [
        {"name": "D", "type": "dashboard", "title": "D", "kpis": [{"label": "L", "formula": "=SUM(Q1[V])"}],
         "charts": [chart, {**chart, "title": "A", "agg": "avg"}]},
        {"name": "Q1", "type": "table", "columns": [{"name": "K"}, {"name": "V", "format": "int"}], "rows": rows}]})
    cells = xlsx_calc.recalc(got["path"])
    assert block(cells, "C") == {"<5": [1], "a*": [2], "ab": [12], "(blank)": [16], 2026: [32], "~x?": [0],
                                 "Not shown": [0]}
    avg = block(cells, "A")
    assert avg["ab"] == [6] and "Not shown" not in avg and cells["D", "B5"]["value"] == 63
    assert sheet.check(got["path"])["ok"]


def test_parts_in_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(xlsx_calc, "recalc", lambda p: None)
    with zipfile.ZipFile(make(tmp_path, SPEC)["path"]) as z:
        names, plan = z.namelist(), z.read("xl/worksheets/sheet3.xml").decode()
        assert len([n for n in names if n.startswith("xl/charts/chart")]) == 5
        assert len([n for n in names if n.startswith("xl/tables/")]) == 2
        assert 'name="Chart data"' in z.read("xl/workbook.xml").decode()
    assert '"Not started,In progress,At risk,Blocked,Done"' in plan and 'sqref="C8:C215"' in plan
    assert 'type="dataBar"' in plan and 'type="date"' in plan and "tablePart" in plan
    assert re.search(r'xSplit="1" ySplit="7"', plan) and "TODAY()" in plan


def test_long_gantt_switches_to_weeks_and_clips(tmp_path, monkeypatch):
    monkeypatch.setattr(xlsx_calc, "recalc", lambda p: None)
    spec = copy.deepcopy(SPEC)
    spec["sheets"] = spec["sheets"][2:]
    spec["sheets"][0]["gantt"]["unit"] = "day"
    assert not any("gantt" in w for w in make(tmp_path, spec)["warnings"])
    spec["sheets"][0]["rows"][-1][4] = "2029-02-12"
    assert any("only the first 60" in w for w in make(tmp_path, spec)["warnings"])


def change(i, *path, to):
    def go(spec):
        at = spec["sheets"][i]
        for p in path[:-1]:
            at = at[p]
        at[path[-1]] = to
    return go


@pytest.mark.parametrize("edit, words", [
    (change(0, "kpis", 0, "formula", to="=SUM(Order list[Sales])"), "sheet 'Overview', kpi 'Revenue', formula.*Sales"),
    (change(0, "kpis", 0, "formula", to="=SUM(Orders[Revenue])"), "sheet 'Overview', kpi 'Revenue', formula.*Orders"),
    (change(0, "kpis", to=[]), "sheet 'Overview', kpis"),
    (change(0, "charts", 0, "type", to="pie"), "sheet 'Overview', chart 'Revenue by month', type"),
    (change(0, "charts", 0, "from", to="Nope"), "chart 'Revenue by month', from"),
    (change(0, "charts", 0, "by", to="Margin"), "chart 'Revenue by month', by"),
    (change(0, "charts", 0, "highlight", to="May 2026"), "chart 'Revenue by month', highlight"),
    (change(0, "tables", 0, "top", to=50), r"sheet 'Overview', tables\[0\].top"),
    (change(2, "columns", 1, "options", to=[f"Person number {i}" for i in range(30)]),
     "sheet 'Plan', column 'Owner', options.*255"),
    (change(2, "rows", 0, 2, to="Nearly"), "sheet 'Plan', column 'Status', rows.*Nearly"),
    (change(2, "rows", 0, 5, to=60), "sheet 'Plan', column 'Progress', rows"),
    (change(2, "due", to="Owner"), "sheet 'Plan', due"),
    (change(2, "gantt", "end", to="Finish"), "sheet 'Plan', gantt.end")])
def test_bad_specs_name_the_place(edit, words):
    spec = copy.deepcopy(SPEC)
    edit(spec)
    with pytest.raises(ValueError, match=words):
        sheet.validate(spec)


def test_formula_leaves_quoted_text_alone():
    f = sheet_views._formula('=COUNTIFS(Order list[Region],"x[y]")', SPEC, "k")
    assert f == '=COUNTIFS(Order_list[Region],"x[y]")'


def test_top_table_follows_the_data(tmp_path):
    """A ranked table is live: after an edit it re-ranks, and tied rows each show once."""
    from lumacode.office import sheet_edit
    rows = [["a", 5], ["b", 9], ["c", 9], ["d", 1]]
    (tmp_path / "s.json").write_text(json.dumps({"title": "T", "sheets": [
        {"name": "Board", "type": "dashboard", "title": "T", "kpis": [{"label": "Sum", "formula": "=SUM(List[V])"}],
         "tables": [{"title": "Top", "from": "List", "columns": ["K", "V"], "sort": "V", "top": 3}]},
        {"name": "List", "type": "table", "columns": [{"name": "K"}, {"name": "V", "format": "int"}], "rows": rows}]}))
    sheet.build("s.json", "s.xlsx", tmp_path)

    def top():
        cells = xlsx_calc.cells(tmp_path / "s.xlsx")
        return [c["value"] for (s, _), c in cells.items() if s == "Board" and "LARGE" in (c["formula"] or "")]
    assert top() == ["b", 9, "c", 9, "a", 5]
    at = next(a for (s, a), c in xlsx_calc.cells(tmp_path / "s.xlsx").items() if s == "List" and c["value"] == 1)
    sheet_edit.edit("s.xlsx", [{"op": "set", "sheet": "List", "cell": at, "value": 50}], root=tmp_path)
    assert top() == ["d", 50, "b", 9, "c", 9]


@needs_soffice
def test_bare_numbers_in_key_figures_read_well(tmp_path):
    spec = copy.deepcopy(SPEC)
    spec["sheets"][0]["kpis"] = [
        {"label": "Revenue", "formula": "=SUM(Order list[Revenue])", "note": "=1/8"},
        {"label": "Average", "formula": "=2.25", "note": "=COUNTA(Order list[Order])"}]
    got = make(tmp_path, spec)
    assert got["figures"]["Revenue"] == f"{sum(map(revenue, ORDERS)):,.0f}" and got["figures"]["Average"] in ("2.2", "2.3")
    with zipfile.ZipFile(got["path"]) as z:
        styles, page = z.read("xl/styles.xml").decode(), z.read("xl/worksheets/sheet1.xml").decode()
    xfs = re.findall(r"<xf [^>]*", styles.split("<cellXfs")[1])
    ids = [int(re.search(r'numFmtId="(\d+)"', xfs[int(re.search(rf'<c r="{a1}" s="(\d+)"', page)[1])])[1])
           for a1 in ("B6",)]
    code = re.search(rf'numFmtId="{ids[0]}" formatCode="([^"]+)"', styles)
    assert "%" in (code[1] if code else "%" if ids[0] in (9, 10) else "")


def test_a_calculators_inputs_sit_on_the_first_sheet_and_drive_it(tmp_path):
    import json, re, zipfile
    from pathlib import Path
    guide = (Path(sheet.__file__).parent.parent / "builtin_skills/sheet/SKILL.md").read_text()
    spec = json.loads(next(b for b in re.findall(r"```json\n(.*?)```", guide, re.S) if '"inputs"' in b))
    (tmp_path / "s.json").write_text(json.dumps(spec))
    got = sheet.build("s.json", "s.xlsx", tmp_path)
    names = re.findall(r'<definedName name="(\w+)"[^>]*>([^<]*)', zipfile.ZipFile(tmp_path / "s.xlsx").read("xl/workbook.xml").decode())
    assert ("Price_of_the_panels", "'Answer'!$F$9") in names and "Years_to_compare" in dict(names)
    if "figures" in got:   # LibreOffice is here
        ahead = sum(85 * 12 * 1.03 ** k for k in range(15)) - 9000 - 1100
        assert got["figures"]["The verdict"] == "Buy them" and got["figures"]["Paid back in year"] == "9" and got["figures"]["Ahead by then"] == f"${ahead:,.0f}"
        assert sheet.check("s.xlsx", tmp_path)["ok"]
        up = {m.split(" ")[0]: m for m in got["moves"]}
        assert "Price of the panels $9,000 -> $11,250" in up["Price"] and f"Ahead by then ${ahead:,.0f} -> ${ahead - 2250:,.0f}" in up["Price"] and len(up) == 5
        from lumacode import second
        assert "Price of the panels $9,000 -> $11,250" in second.inside(str(tmp_path / "s.xlsx"), str(tmp_path))
    for change, said in ((lambda d: d["inputs"].append({"label": "price of the panels", "value": 1}), "used twice"), (lambda d: d["inputs"][0].update(value="9000"), "starting figure"),
                         (lambda d: d["kpis"][0].update(formula="=Inputs[Prize]"), "no input 'Prize'")):
        bad = json.loads(json.dumps(spec)); change(bad["sheets"][0])
        with pytest.raises(ValueError, match=said): sheet.validate(bad, tmp_path)


@needs_soffice
def test_rupees_are_grouped_the_indian_way(tmp_path):
    assert [sheet._shown(v, "money", "₹") for v in (12345, 739579, 9000000, 123456789, -1648065)] == ["₹12,345", "₹7,39,579", "₹90,00,000", "₹12,34,56,789", "-₹16,48,065"]
    spec = copy.deepcopy(SPEC); spec["currency"] = "₹"
    spec["sheets"][0]["kpis"] = [{"label": n, "formula": f"={v}", "format": "money"} for n, v in (("a", 12345), ("b", 739579), ("c", 9000000), ("d", 123456789), ("e", -1648065))]
    assert list(make(tmp_path, spec)["figures"].values())[:5] == ["₹12,345", "₹7,39,579", "₹90,00,000", "₹12,34,56,789", "-₹16,48,065"]
