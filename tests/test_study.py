import json
import shutil
from pathlib import Path

import pytest

from lumacode.office import study

FIX = Path(__file__).parent / "fixtures" / "study_all.json"


def test_build_renders_all_question_types_and_sanitizes(tmp_path):
    shutil.copy(FIX, tmp_path / "s.json")
    r = study.build("s.json", "out/s.html", tmp_path)
    assert r["sections"] == 2 and r["questions"] == 3 and r["words"] > 50 and r["minutes_estimate"] >= 1
    page = (tmp_path / "out/s.html").read_text()
    assert 'type="radio" name="q0" value="3"' in page and 'value="false"' in page and 'type="text"' in page
    svg = page[page.index("<svg"):page.index("</svg>")]
    assert "onload" not in svg and "<script" not in svg and "javascript:" not in svg and "foreignObject" not in svg
    assert "Sun heats sea" in svg
    assert "https://" not in page.replace("http://www.w3.org/2000/svg", "")
    assert "<strong>loop</strong>" in page and "—" not in page


def _spec(**kw):
    s = json.loads(FIX.read_text())
    s.update(kw)
    return s


def test_named_errors():
    bad = _spec()
    bad["quiz"].append({"type": "mcq", "q": "x", "choices": ["a", "b", "c", "d"], "answer": 5})
    with pytest.raises(ValueError, match=r"quiz 4 \(mcq\): answer 5 is out of range for 4 choices"):
        study.validate(bad)
    with pytest.raises(ValueError, match="quiz 1 \\(truefalse\\)"):
        study.validate(_spec(quiz=[{"type": "truefalse", "q": "x", "answer": "yes"}]))
    with pytest.raises(ValueError, match="sections"):
        study.validate(_spec(sections=[]))


def test_validate_passes_good_spec_unchanged():
    spec = _spec()
    assert study.validate(spec) is spec


def test_image_diagram_embedded_and_path_guard(tmp_path):
    (tmp_path / "d.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    spec = _spec(sections=[{"heading": "H", "body": "b", "diagram": {"path": "d.png"}}])
    assert "data:image/png;base64," in study.render(spec, tmp_path)
    with pytest.raises(ValueError, match="outside"):
        study.render(_spec(sections=[{"heading": "H", "diagram": {"path": "/etc/hosts"}}]), tmp_path)
