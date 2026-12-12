import pytest
import xlsxwriter

from lumacode.office import xlsx_calc


@pytest.mark.skipif(not xlsx_calc.soffice(), reason="needs LibreOffice")
def test_recalc_fills_in_results_and_keeps_errors(tmp_path):
    p = tmp_path / "a.xlsx"
    wb = xlsxwriter.Workbook(p)
    s, d = wb.add_worksheet("Summary"), wb.add_worksheet("My data")
    d.add_table(0, 0, 3, 1, {"name": "My_data", "columns": [{"header": "Region"}, {"header": "Revenue"}],
                             "data": [["N", 10], ["S", 20], ["N", 30]]})
    s.write_formula("A1", '=SUMIFS(My_data[Revenue],My_data[Region],"N")')
    s.write_formula("A2", "=1/0")
    s.write("A3", "plain & <text>")
    wb.close()
    assert xlsx_calc.cells(p)["Summary", "A1"]["value"] == 0  # what a preview would show
    got = xlsx_calc.recalc(p)
    assert got["Summary", "A1"]["value"] == 40
    assert got["Summary", "A2"]["error"] and got["Summary", "A2"]["value"] == "#DIV/0!"
    assert got["Summary", "A3"] == {"value": "plain & <text>", "formula": None, "error": False}
    assert got["My data", "B4"]["value"] == 30


def test_odd_but_legal_cells_read_as_empty(tmp_path):
    """Some writers leave an empty <v/> or a text cell with no text."""
    import zipfile
    from lumacode.office import sheet_edit
    a, b = tmp_path / "a.xlsx", tmp_path / "b.xlsx"
    wb = xlsxwriter.Workbook(a)
    wb.add_worksheet("S").write_row(0, 0, [1, 2, 3])
    wb.close()
    with zipfile.ZipFile(a) as z, zipfile.ZipFile(b, "w") as o:
        for n in z.namelist():
            o.writestr(n, z.read(n).replace(b'<c r="B1"><v>2</v></c>', b'<c r="B1"><v></v></c>')
                       .replace(b'<c r="C1"><v>3</v></c>', b'<c r="C1" t="inlineStr"></c>'))
    assert xlsx_calc.cells(b)["S", "A1"]["value"] == 1 and ("S", "B1") not in xlsx_calc.cells(b)
    assert sheet_edit.read("b.xlsx", str(tmp_path))["sheets"][0]["rows"][0][0] == 1
