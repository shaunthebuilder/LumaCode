"""The deck, doc and sheet skills as the model meets them: every example in the guides works, the sheet tools answer
over MCP, and workbooks are picked up as attachments, previews and reviews."""
import json
import re
from pathlib import Path

import pytest

from lumacode import crafts, daemon, mcp_http, skills, vision
from lumacode.office import deck, doc, renderer, sheet, sheet_edit, slides
from lumacode.office.canvas import icon_name
from lumacode.office.xlsx_calc import cells, soffice
from tests.test_deck import Sess, call

needs_office = pytest.mark.skipif(not soffice(), reason="LibreOffice not installed")
GUIDES = {n: (skills.BUILTIN / n / "SKILL.md").read_text() for n in ("deck", "doc", "sheet")}


def examples(name):
    return [json.loads(m) for m in re.findall(r"```json\n(.*?)```", GUIDES[name], re.S)]


def made(mod, spec, name, root):
    (root / "spec.json").write_text(json.dumps(spec))
    r = mod.build("spec.json", name, root)
    assert r["warnings"] == [] and mod.check(name, root)["issues"] == []


def test_deck_guide_example_builds_clean_and_shows_every_layout(tmp_path):
    (spec,) = examples("deck")
    made(deck, spec, "d.pptx", tmp_path)
    shown = {s["layout"] for s in spec["slides"]}
    assert set(deck.LAYOUTS) - shown == {"image", "cover", "photo", "scene", "gallery"}  # the last four are the showcase guide's
    chooser = set(re.findall(r"`(\w+)`", GUIDES["deck"].split("## Choose the layout")[1].split("**Variety")[0]))
    assert set(deck.LAYOUTS) - chooser == {"title", "section", "closing", "cover", "photo", "scene", "gallery"}


def test_doc_guide_examples_build_clean(tmp_path):
    memo, figures = examples("doc")
    made(doc, memo, "m.docx", tmp_path)
    made(doc, {"title": "Figures", "blocks": figures}, "f.docx", tmp_path)


@needs_office
def test_sheet_guide_examples_build_clean_and_the_edits_apply(tmp_path):
    dash, calc, plan, ops = examples("sheet")
    made(sheet, dash, "d.xlsx", tmp_path)
    made(sheet, plan, "p.xlsx", tmp_path)
    assert {op["op"] for op in ops} == set(sheet_edit.OPS)
    got = sheet_edit.edit("d.xlsx", [op for op in ops if op.get("sheet") == "Orders" and op["op"] != "delete_rows"],
                          root=tmp_path)
    v = cells(tmp_path / "d.xlsx")
    assert got["warnings"] == [] and 8400 in [d["value"] for (s, _), d in v.items() if s == "Orders"]


def test_guides_name_real_icons_and_keep_to_house_rules():
    for name, text in GUIDES.items():
        assert "—" not in text and "–" not in text
        line = re.search(r"Icons \(optional[^)]*\): (.*)\.", text)
        for icon in line[1].split(", ") if line else []:
            assert icon_name(icon), f"{name}: {icon}"


def test_sheet_craft_is_found_and_offered():
    assert crafts.detect("Make an Excel tracker for the rollout") == ["sheet"]
    assert crafts.detect("what does this say?", ["orders.xlsx"]) == ["sheet"]
    assert "sheet" in skills.BUILTIN_KINDS and skills.BUILTIN_KINDS["sheet"] == ["write"]
    assert set(mcp_http.SHEET_TOOLS) <= set(mcp_http.MCP_TOOLS)


@needs_office
def test_sheet_tools_over_mcp(tmp_path):
    (tmp_path / "s.json").write_text(json.dumps(examples("sheet")[0]))
    s = Sess(tmp_path, "write")

    def tool(name, **args):
        r = call(s, "tools/call", {"name": name, "arguments": args})["result"]
        return r["isError"] or json.loads(r["content"][0]["text"]), r["content"][0]["text"]
    assert tool("sheet_build", spec_path="s.json", out_path="o.xlsx")[0]["sheets"] == ["Overview", "Orders", "Notes"]
    assert tool("sheet_check", path="o.xlsx")[0]["ok"] is True
    got = tool("sheet_read", path="o.xlsx", sheet="Orders", max_rows=5, csv=True)[0]
    assert ".luma/sheets/o.Orders.csv" in got["csv"] and len(got["sheets"][0]["rows"]) == 5
    assert tool("sheet_edit", path="o.xlsx", ops=[{"op": "update_rows", "sheet": "Orders", "where": {"Order": "A-102"},
                                                   "values": {"Status": "Delivered"}}])[0]["changed"]
    assert len(tool("sheet_render", path="o.xlsx")[0]["pngs"]) >= 2
    assert [(k, d["kind"], bool(d["pngs"])) for k, d in s.events] == [
        ("artifact", "xlsx", False), ("artifact", "xlsx", False), ("artifact", "xlsx", True)]
    bad, text = tool("sheet_edit", path="../o.xlsx", ops=[])
    assert bad is True and "outside" in text
    kind, pngs, _ = vision.collect("o.xlsx", tmp_path)
    assert kind == "sheet" and pngs and all(".luma/render/o.xlsx/" in str(p) for p in pngs)


def test_one_name_three_files_keep_their_own_pages(tmp_path):
    dirs = {deck.render_dir(tmp_path / f"plan.{e}", tmp_path) for e in ("pptx", "docx", "xlsx")}
    assert len(dirs) == 3
    assert [renderer(e)[0] for e in (".PPTX", ".doc", ".xlsm", ".txt")] == ["pptx", "docx", "xlsx", None]


@needs_office
def test_attached_workbook_becomes_one_csv_per_sheet(tmp_path):
    (tmp_path / "s.json").write_text(json.dumps(examples("sheet")[0]))
    (tmp_path / "attachments").mkdir()
    sheet.build("s.json", "attachments/My orders.xlsx", tmp_path)
    out = daemon.make_sidecar(tmp_path / "attachments/My orders.xlsx", tmp_path)
    assert out["sidecar"].startswith("attachments/My orders.") and "note" not in out
    line = daemon.describe_attachment("attachments/My orders.xlsx", tmp_path)
    assert "attachments/My orders.Orders.csv" in line and "sheet_read" in line


def test_csv_columns_can_be_renamed_and_left_out(tmp_path):
    (tmp_path / "o.csv").write_text("order_id,amt_usd,junk\nA-1,\"1,200\",x\nA-2,300,y\n")
    cols = [{"name": "Order", "source": "order_id"}, {"name": "Revenue", "source": "amt_usd", "format": "money"}]
    assert sheet._rows({"columns": cols, "csv": "o.csv"}, "sheet 'O'", tmp_path) == [["A-1", 1200], ["A-2", 300]]
    cols[0]["source"] = "id"
    with pytest.raises(ValueError, match="has no column 'id'; its header is order_id, amt_usd, junk"):
        sheet._rows({"columns": cols, "csv": "o.csv"}, "sheet 'O'", tmp_path)


@needs_office
def test_table_formulas_reach_whole_columns_and_other_sheets(tmp_path):
    spec = {"title": "T", "sheets": [
        {"name": "Order list", "type": "table", "columns": [
            {"name": "Region"}, {"name": "Net sales", "format": "money"},
            {"name": "Share", "format": "percent", "formula": "=[@[Net sales]]/SUM([Net sales])"}],
         "rows": [["North", 30], ["South", 50], ["North", 20]]},
        {"name": "By region", "type": "table", "columns": [
            {"name": "Region"}, {"name": "Sales", "format": "money",
                                 "formula": "=SUMIFS(Order list[Net sales],Order list[Region],[@Region])"}],
         "rows": [["North"], ["South"]]}]}
    made(sheet, spec, "t.xlsx", tmp_path)
    got = [d["value"] for (s, _), d in cells(tmp_path / "t.xlsx").items() if d["formula"]]
    assert got == [0.3, 0.5, 0.2, 50, 50]
    spec["sheets"][1]["columns"][1]["formula"] = "=SUM(Orders[Net sales])"
    (tmp_path / "spec.json").write_text(json.dumps(spec))
    with pytest.raises(ValueError, match="no table sheet 'Orders'; there is Order list, By region"):
        sheet.build("spec.json", "t.xlsx", tmp_path)
    sheet_edit.edit("t.xlsx", [{"op": "add_column", "sheet": "Order list", "name": "Of top",
                                "formula": "=[@[Net sales]]/MAX([Net sales])"}], root=tmp_path)
    assert [d["value"] for (s, a), d in cells(tmp_path / "t.xlsx").items() if a[0] == "D" and d["formula"]] == [0.6, 1, 0.4]
