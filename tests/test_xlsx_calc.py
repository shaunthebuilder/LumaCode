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
