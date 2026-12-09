"""Unit tests for the battery hard checks on tiny generated files (no daemon)."""
import importlib.util
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("battery_run", ROOT / "eval/battery/run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)


def ctx(tmp, events=None, fixtures=None, kind="", task_kind=""):
    return run.Ctx(tmp, fixtures or {}, events or [], kind, task_kind)


def chk(spec_, c):
    return run.run_check(spec_, c)["ok"]


@pytest.fixture
def deck(tmp_path):
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches
    prs = Presentation()
    for i in range(3):
        s = prs.slides.add_slide(prs.slide_layouts[5])
        s.shapes.title.text = f"Slide {i}"
    cd = CategoryChartData(); cd.categories = ["a", "b"]; cd.add_series("s", (1, 2))
    prs.slides[1].shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, Inches(4), Inches(3), cd)
    prs.slides[0].notes_slide.notes_text_frame.text = "say this"
    prs.save(tmp_path / "d.pptx")
    return tmp_path


def test_deck_checks(deck):
    c = ctx(deck)
    assert chk("file:d.pptx", c) and not chk("file:x.pptx", c)
    assert chk("pptx_opens", c)
    assert chk("slides_between:3:4", c) and not chk("slides_between:5:6", c)
    assert chk("has_chart", c) and chk("slide_has_chart:2", c) and not chk("slide_has_chart:1", c)
    assert chk("has_notes", c)
    assert not chk("has_picture", c)


def test_fixture_inputs_are_not_outputs(deck):
    p = deck / "d.pptx"
    c = ctx(deck, fixtures={"d.pptx": p.stat().st_mtime})
    assert not chk("pptx_opens", c)


def test_docx_checks(tmp_path):
    from docx import Document
    d = Document(); d.add_heading("Top", 1); d.add_paragraph("Body"); d.add_table(rows=1, cols=2)
    d.save(tmp_path / "m.docx")
    c = ctx(tmp_path)
    assert chk("docx_opens", c) and chk("docx_headings", c) and chk("has_table", c)
    assert not chk("docx_tracked_changes", c)


def test_tracked_changes(tmp_path):
    from docx import Document
    Document().save(tmp_path / "t.docx")
    src = tmp_path / "t.docx"; dst = tmp_path / "r.docx"
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, "w") as zo:
        for n in zi.namelist():
            b = zi.read(n)
            if n == "word/document.xml":
                b = b.replace(b"<w:body>", b'<w:body><w:p><w:ins w:id="1" w:author="a"/><w:del w:id="2" w:author="a"/></w:p>')
            zo.writestr(n, b)
    src.unlink()
    assert chk("docx_tracked_changes", ctx(tmp_path))


def test_no_em_dash(tmp_path):
    (tmp_path / "a.md").write_text("fine - text")
    assert chk("no_em_dash", ctx(tmp_path))
    (tmp_path / "b.txt").write_text("bad — text")
    assert not chk("no_em_dash", ctx(tmp_path))
    (tmp_path / "b.txt").unlink()
    assert not chk("no_em_dash", ctx(tmp_path, [{"type": "email", "body_md": "x — y"}]))


def test_email_checks(tmp_path):
    ev = [{"type": "email", "subject": "Re", "body_md": "Thursday works. Agenda by Tuesday please."},
          {"type": "update", "update": {"sessionUpdate": "agent_message_chunk", "content": {"text": "Drafted."}}}]
    c = ctx(tmp_path, ev)
    assert chk("email_card", c) and chk("words_under:140", c) and not chk("words_under:3", c)
    assert chk("mentions:thursday", c) and not chk("mentions:Friday", c)
    assert not chk("email_card", ctx(tmp_path))


def test_html_static_checks(tmp_path):
    (tmp_path / "p.html").write_text("<style>@media print{body{}}</style><p>hi</p>")
    assert chk("prints_a4", ctx(tmp_path))
    (tmp_path / "p.html").write_text("<p>hi</p>")
    assert not chk("prints_a4", ctx(tmp_path))


def test_citations_and_dates(tmp_path):
    (tmp_path / "brief.md").write_text("Claim [1](https://a.example/x). Dated 2026-11-02.")
    fetched = [{"type": "update", "update": {"sessionUpdate": "tool_call", "toolCallId": "1",
               "rawInput": {"url": "https://a.example/x"}, "_meta": {"toolName": "fetch_page"}}}]
    assert chk("citations_fetched", ctx(tmp_path, fetched))
    assert not chk("citations_fetched", ctx(tmp_path))
    assert chk("dates_present", ctx(tmp_path))


def test_kind_and_unknown(tmp_path):
    assert chk("kind_matches", ctx(tmp_path, kind="write", task_kind="write"))
    assert not chk("kind_matches", ctx(tmp_path, kind="build", task_kind="write"))
    assert not chk("nope", ctx(tmp_path))
    assert not chk("swift_build", ctx(tmp_path))


def test_metrics():
    ev = [{"type": "model_call", "prompt_tokens": 900, "completion_tokens": 50, "retries": 1},
          {"type": "model_call", "prompt_tokens": 1200, "completion_tokens": 20, "retries": 0},
          {"type": "update", "update": {"sessionUpdate": "tool_call_update", "toolCallId": "x", "status": "failed"}}]
    m = run.metrics(ev, 12.3, 1)
    assert m["model_calls"] == 2 and m["peak_prompt_tokens"] == 1200 and m["completion_tokens"] == 70
    assert m["retries"] == 1 and m["tool_errors"] == 1 and m["parked"] == 1 and m["empty_final_reply"]
