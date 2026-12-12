"""sheet_edit: patch a real workbook and prove the parts it didn't touch are the same bytes."""
import struct
import zipfile
import zlib
from datetime import date

import pytest
import xlsxwriter

from lumacode.office import sheet_edit as se
from lumacode.office.xlsx_calc import NS, cells, soffice, xml

needs_office = pytest.mark.skipif(not soffice(), reason="LibreOffice not installed")


def _png():
    def chunk(k, d):
        return struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0" + b"\x80" * 6 + b"\0" + b"\x80" * 6)) + chunk(b"IEND", b""))


def make(path, total=False, macros=None):
    """Data (table Sales A1:E5, chart, picture), Summary (SUMIFS), Plain (no table), Arrays."""
    (path.parent / "p.png").write_bytes(_png())
    wb = xlsxwriter.Workbook(str(path))
    if macros:
        wb.add_vba_project(str(macros))
    day = wb.add_format({"num_format": "dd mmm yyyy"})
    ws = wb.add_worksheet("Data")
    rows = [[date(2026, 1, 5), "North", 2, 10], [date(2026, 1, 6), "South", 3, 20],
            [date(2026, 1, 7), "North", 4, 5], [date(2026, 1, 8), "East", 1, 7]]
    ws.add_table(0, 0, 5 if total else 4, 4, {"name": "Sales", "data": rows, "total_row": total, "columns": [
        {"header": "Day", "format": day}, {"header": "Region"}, {"header": "Qty"}, {"header": "Price"},
        {"header": "Total", "formula": "=Sales[@[Qty]]*Sales[@[Price]]"}]})
    chart = wb.add_chart({"type": "column"})
    chart.add_series({"values": "=Data!$E$2:$E$5"})
    ws.insert_chart("H2", chart)
    ws.insert_image("H20", str(path.parent / "p.png"))
    su = wb.add_worksheet("Summary")
    su.write_row(0, 0, ["Region", "Total"])
    su.write(1, 0, "North")
    su.write_formula(1, 1, "=SUMIFS(Sales[Total],Sales[Region],A2)")
    pl = wb.add_worksheet("Plain")
    pl.write_row(0, 0, ["Item", "Cost"])
    pl.write_row(1, 0, ["pen", 3])
    pl.write_row(2, 0, ["ink", 4])
    wb.add_worksheet("Arrays").write_array_formula("A1:A2", "{=Plain!B2:B3*2}")
    wb.close()
    return path


@pytest.fixture
def book(tmp_path):
    return make(tmp_path / "b.xlsx")


def parts(path):
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        out = {n: z.read(n) for n in z.namelist()}
    for n, b in out.items():
        if n.endswith((".xml", ".rels")):
            xml(b)
    return out


def rows(path, sheet):
    return se.read(path, sheet=sheet)["sheets"][0]["rows"]


def test_read(book):
    got = se.read("b.xlsx", root=book.parent, max_rows=2)
    data = got["sheets"][0]
    assert got["has"] == ["charts", "images"]
    assert data["size"] == "A1:E5" and len(data["rows"]) == 2
    assert data["tables"] == [{"name": "Sales", "ref": "A1:E5", "columns": ["Day", "Region", "Qty", "Price", "Total"]}]
    assert data["rows"][1][:4] == ["2026-01-05", "North", 2, 10]
    assert data["rows"][1][4].startswith("=Sales[[#This Row],[Qty]]*")


@needs_office
def test_every_op_in_one_edit(book):
    before = parts(book)
    got = se.edit("b.xlsx", [
        {"op": "append_rows", "sheet": "Data", "rows": [["2026-01-09", "North", 10, 3], {"Region": "West", "Qty": 1}]},
        {"op": "add_column", "sheet": "Data", "table": "Sales", "name": "Tax", "formula": "=[@Total]*0.1"},
        {"op": "append_rows", "sheet": "Plain", "rows": [["cap", 5]]},
        {"op": "add_column", "sheet": "Plain", "name": "Double", "formula": "=[@Cost]*2"},
        {"op": "set", "sheet": "Plain", "cell": "F1", "formula": "=SUM(B2:B4)"},
        {"op": "set", "sheet": "Plain", "cell": "E9", "value": True},
        {"op": "set", "sheet": "Data", "cell": "A2", "value": "2026-02-01"},
        {"op": "replace_text", "find": "East", "replace": "Far East "},
        {"op": "add_sheet", "name": "Notes", "columns": ["Who", "N"], "rows": [["a & b", 1], ["c", "=B2+1"]]},
    ], root=book.parent)
    after, v = parts(book), cells(book)
    assert got["warnings"] == [] and len(got["changed"]) == 9
    assert v["Summary", "B2"]["value"] == 2 * 10 + 4 * 5 + 10 * 3
    assert v["Data", "E6"]["value"] == 30 and v["Data", "F6"]["value"] == 3
    assert v["Plain", "C4"]["value"] == 10 and v["Plain", "C4"]["formula"] == "B4*2"
    assert v["Plain", "F1"]["value"] == 12 and v["Plain", "E9"]["value"] is True
    assert v["Data", "B5"]["value"] == "Far East " and v["Notes", "B3"]["value"] == 2
    assert [r[0] for r in rows(book, "Data")[1:]] == ["2026-02-01", "2026-01-06", "2026-01-07", "2026-01-08",
                                                     "2026-01-09", None]
    same = [n for n in before if n.startswith(("xl/charts/", "xl/drawings/", "xl/media/", "xl/theme/", "docProps/"))]
    assert len(same) >= 6 and all(before[n] == after[n] for n in same)
    assert [n for n in after if n in before] == [n for n in before if n in after]
    table = xml(after["xl/tables/table1.xml"])
    assert table.get("ref") == table.find("m:autoFilter", NS).get("ref") == "A1:F7"
    cols = table.find("m:tableColumns", NS)
    assert cols.get("count") == "6" and cols[-1][0].text == "Sales[[#This Row],[Total]]*0.1"
    assert len({c.get("id") for c in cols}) == 6
    assert xml(after["xl/workbook.xml"]).find("m:calcPr", NS).get("fullCalcOnLoad") == "1"
    assert (book.parent / ".luma/backups").is_dir()
    assert parts(got["backup"]) == before


@needs_office
def test_out_path_keeps_the_original_and_new_errors_warn(book):
    raw = book.read_bytes()
    got = se.edit(book, [{"op": "set", "sheet": "Plain", "cell": "D2", "formula": "=B2/0"}], book.parent / "c.xlsx")
    assert book.read_bytes() == raw and "backup" not in got
    assert len(got["warnings"]) == 1 and "Plain!D2" in got["warnings"][0]


@pytest.mark.parametrize("op, says", [
    ({"op": "append_rows", "sheet": "Dta", "rows": [[1]]}, "no sheet 'Dta'; sheets are Data, Summary"),
    ({"op": "append_rows", "sheet": "Data", "rows": [{"Regoin": "x"}]}, "no column 'Regoin'"),
    ({"op": "add_column", "sheet": "Data", "name": "X", "formula": "=[@Nope]"}, "no column 'Nope'"),
    ({"op": "replace_text", "find": "zzz", "replace": "y"}, "no text cell"),
    ({"op": "set", "sheet": "Arrays", "cell": "A2", "value": 1}, "array formula in A1:A2"),
    ({"op": "set", "sheet": "Data", "cell": "B1", "value": "Area"}, "column heading"),
    ({"op": "set", "sheet": "Data", "cell": "B2", "value": "\x00"}, "XML"),
    ({"op": "add_sheet", "name": "data", "columns": ["a"], "rows": []}, "already a sheet"),
])
def test_bad_op_names_itself_and_changes_nothing(book, op, says):
    raw = book.read_bytes()
    with pytest.raises(ValueError) as e:
        se.edit(book, [{"op": "set", "sheet": "Plain", "cell": "B2", "value": 9}, op])
    assert str(e.value).startswith(f"op 2 ({op['op']}): ") and says in str(e.value)
    assert book.read_bytes() == raw and not (book.parent / ".luma").exists()


def test_refuses_to_write_over_things(tmp_path, monkeypatch):
    monkeypatch.setattr(se, "recalc", lambda p: None)
    with pytest.raises(ValueError, match="total row"):
        se.edit(make(tmp_path / "t.xlsx", total=True), [{"op": "append_rows", "sheet": "Data", "rows": [[None]]}])
    p = make(tmp_path / "u.xlsx")
    se.edit(p, [{"op": "set", "sheet": "Data", "cell": c, "value": 1} for c in ("B9", "F3")])
    with pytest.raises(ValueError, match="B9 below table Sales is in use"):
        se.edit(p, [{"op": "append_rows", "sheet": "Data", "rows": [[None]]}])
    with pytest.raises(ValueError, match="F3 to the right is in use"):
        se.edit(p, [{"op": "add_column", "sheet": "Data", "name": "X", "values": [1, 2, 3, 4]}])


def test_calc_chain_goes_and_macros_and_shared_formulas_stay(tmp_path, monkeypatch):
    monkeypatch.setattr(se, "recalc", lambda p: None)
    (tmp_path / "vba.bin").write_bytes(b"macro bytes")
    p = make(tmp_path / "m.xlsm", macros=tmp_path / "vba.bin")
    old = parts(p)
    old["xl/calcChain.xml"] = b'<calcChain xmlns="%s"><c r="B2" i="2"/></calcChain>' % NS["m"].encode()
    old["xl/_rels/workbook.xml.rels"] = old["xl/_rels/workbook.xml.rels"].replace(
        b"</Relationships>", b'<Relationship Id="rId99" Type="x/calcChain" Target="calcChain.xml"/></Relationships>')
    old["[Content_Types].xml"] = old["[Content_Types].xml"].replace(
        b"</Types>", b'<Override PartName="/xl/calcChain.xml" ContentType="x"/></Types>')
    old["xl/worksheets/sheet3.xml"] = old["xl/worksheets/sheet3.xml"].replace(
        b"</row></sheetData>", b'<c r="C3"><f t="shared" ref="C3:C4" si="0">B3+$B$2</f><v>7</v></c></row>'
        b'<row r="4"><c r="C4"><f t="shared" si="0"/><v>3</v></c></row></sheetData>')
    with zipfile.ZipFile(p, "w") as z:
        for n, b in old.items():
            z.writestr(n, b)
    assert se.read(p)["has"] == ["charts", "images", "macros"]
    assert rows(p, "Plain")[3][2] == "=B4+$B$2 -> 3"
    with pytest.raises(ValueError, match="other cells share"):
        se.edit(p, [{"op": "set", "sheet": "Plain", "cell": "C3", "value": 1}])
    se.edit(p, [{"op": "set", "sheet": "Plain", "cell": "C4", "value": 1}])
    new = parts(p)
    assert not any(b"calcChain" in b for b in new.values()) and "xl/calcChain.xml" not in new
    assert new["xl/vbaProject.bin"] == b"macro bytes"
    changed = {n for n in new if new[n] != old[n]}
    assert changed == {"xl/worksheets/sheet3.xml", "xl/workbook.xml", "xl/_rels/workbook.xml.rels",
                       "[Content_Types].xml"}


def test_results_refresh_in_a_workbook_with_a_chart(tmp_path):
    """LibreOffice trusts stored results when a workbook has charts, so an edit used to leave old totals behind."""
    import xlsxwriter
    from lumacode.office import sheet_edit, xlsx_calc
    wb = xlsxwriter.Workbook(str(tmp_path / "c.xlsx"))
    ws = wb.add_worksheet("Data")
    for i, v in enumerate((10, 20, 30)):
        ws.write_number(i, 0, v)
    ws.write_formula(3, 0, "=SUM(A1:A3)", None, 60)
    ch = wb.add_chart({"type": "column"})
    ch.add_series({"values": "=Data!$A$1:$A$3"})
    ws.insert_chart("C2", ch)
    wb.close()
    sheet_edit.edit("c.xlsx", [{"op": "set", "sheet": "Data", "cell": "A1", "value": 100}], root=tmp_path)
    assert xlsx_calc.cells(tmp_path / "c.xlsx")["Data", "A4"]["value"] == 150
