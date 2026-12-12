"""Workbooks from a spec: the numbers stored in the file, the checks, and the refusals."""
import copy
import json

import pytest
import xlsxwriter

from lumacode.office import sheet, xlsx_calc

needs_soffice = pytest.mark.skipif(not xlsx_calc.soffice(), reason="LibreOffice is not installed")
SPEC = {
    "title": "Sales & margin", "currency": "$",
    "sheets": [
        {"name": "Data", "type": "table", "title": "Revenue by region", "source": "Source: ledger export, March 2026",
         "columns": [
             {"name": "Region"}, {"name": "Closed on", "format": "date", "total": "max"},
             {"name": "Revenue", "format": "money", "total": "sum", "rule": "bars"},
             {"name": "Unit cost", "format": "money", "total": "avg", "rule": "scale"},
             {"name": "Margin", "format": "money", "formula": "=[@Revenue]-[@[Unit cost]]", "total": "sum",
              "rule": "updown"},
             {"name": "Margin %", "format": "percent", "formula": "=[@Margin]/[@Revenue]", "rule": "above:0.4"},
             {"name": "2026", "format": "int", "total": "min", "rule": "below:10"},
             {"name": "Comment", "formula": '=IF([@Margin]<0,"Loss","")'}],
         "rows": [["North", "2026-03-31", 120000, 70000, 12], ["South", "2026-02-28", 80000, 95000, 7],
                  ["East and the islands beyond it, counted together because they share one office and one ledger",
                   "2026-01-31", 50000, 20000, None]]},
        {"name": "Q1", "type": "notes", "blocks": [
            {"heading": "How to read this", "text": "Margin is revenue less cost. " * 8},
            {"heading": "Caveats", "items": ["Blue figures are typed in.", "Dark figures are worked out."]}]}]}


def make(tmp_path, spec):
    (tmp_path / "s.json").write_text(json.dumps(spec), encoding="utf-8")
    return sheet.build("s.json", "out/book.xlsx", root=tmp_path)


@needs_soffice
@pytest.mark.parametrize("theme", ["blue", "warm"])
def test_builds_clean_with_stored_results(tmp_path, theme):
    got = make(tmp_path, {**SPEC, "theme": theme})
    assert got["sheets"] == ["Data", "Q1"] and got["warnings"] == []
    c = {a1: x["value"] for (s, a1), x in xlsx_calc.cells(got["path"]).items() if s == "Data"}
    assert [c["E5"], c["E6"], c["E7"], c["E8"]] == [50000, -15000, 30000, 65000]
    assert c["C8"] == 250000 and c["D8"] == pytest.approx(185000 / 3) and c["G8"] == 7
    assert c["F5"] == pytest.approx(5 / 12) and c["A8"] == "Total" and c["H6"] == "Loss"
    res = sheet.check(got["path"])
    assert res["ok"], res["issues"]
    assert res["stats"]["recalculated"] and res["stats"]["formulas"] == 14


@needs_soffice
def test_csv_rows(tmp_path):
    (tmp_path / "d.csv").write_text('Spend,Team,Share\n"$1,200",Ops,12.5%\n300,Tax,\n', encoding="utf-8-sig")
    got = make(tmp_path, {"title": "T", "sheets": [{"name": "Q1", "type": "table", "csv": "d.csv", "columns": [
        {"name": "Team"}, {"name": "Spend", "format": "money", "total": "sum"}, {"name": "Share", "format": "percent"},
        {"name": "Double", "format": "int", "formula": "=[@Spend]*2", "total": "sum"}]}]})
    c = {a1: x["value"] for (_, a1), x in xlsx_calc.cells(got["path"]).items()}
    assert (c["A4"], c["B4"], c["C4"], c["D4"]) == ("Ops", 1200, 0.125, 2400)
    assert c["B6"] == 1500 and c["D6"] == 3000


def _set(*path, value):
    def change(spec):
        for p in path[:-1]:
            spec = spec[p]
        spec[path[-1]] = value
    return change


@pytest.mark.parametrize("change, field", [
    (_set("type", value="pivot"), "type"),
    (_set("columns", 0, "name", value="Reg[ion"), "name"),
    (_set("columns", 2, "format", value="cash"), "format"),
    (_set("columns", 4, "formula", value="=[@Sales]*2"), "formula"),
    (_set("columns", 0, "total", value="sum"), "total"),
    (_set("columns", 2, "rule", value="above:lots"), "rule"),
    (_set("rows", 1, value=["South", "2026-02-28"]), "rows row 2"),
    (_set("rows", 0, 1, value="31/03/2026"), "Closed on"),
    (_set("rows", 0, 2, value="120000"), "Revenue"),
])
def test_bad_specs_name_the_sheet_and_field(tmp_path, change, field):
    spec = copy.deepcopy(SPEC)
    change(spec["sheets"][0])
    with pytest.raises(ValueError) as e:
        make(tmp_path, spec)
    assert "sheet 'Data'" in str(e.value) and field in str(e.value)


def test_ref_and_missing_libreoffice(tmp_path, monkeypatch):
    monkeypatch.setattr(xlsx_calc, "recalc", lambda p: None)
    assert "LibreOffice" in make(tmp_path, SPEC)["warnings"][0]
    book = sheet._write(SPEC, tmp_path / "b.xlsx", tmp_path)
    assert sheet.ref(book, "Data.Unit cost") == "Data[Unit cost]"
    with pytest.raises(ValueError, match="Region, Closed on"):
        sheet.ref(book, "Data.Nope")
    with pytest.raises(ValueError, match="Data"):
        sheet.ref(book, "Other.Revenue")


@needs_soffice
def test_check_finds_planted_problems(tmp_path):
    wb = xlsxwriter.Workbook(str(tmp_path / "bad.xlsx"))
    ws = wb.add_worksheet("Bad")
    ws.add_table("A1:B2", {"columns": [{"header": "2025"}, {"header": "B"}]})
    ws.write_formula("A2", "=1/0")
    for i, v in enumerate(["1,234", "00123", "a — b", "TODO: ask"]):
        ws.write_string(i + 3, 0, v)
    wb.close()
    res = sheet.check("bad.xlsx", tmp_path)
    assert not res["ok"]
    assert {(i["kind"], i.get("cell")) for i in res["issues"]} == {
        ("no_freeze", None), ("error", "A2"), ("number_as_text", "A4"), ("em_dash", "A6"), ("placeholder", "A7")}
    assert "1/0" in next(i["detail"] for i in res["issues"] if i["kind"] == "error")
    (tmp_path / "bad.xlsx").write_bytes((tmp_path / "bad.xlsx").read_bytes()[:500])
    assert sheet.check("bad.xlsx", tmp_path)["issues"][0]["kind"] == "damaged"
