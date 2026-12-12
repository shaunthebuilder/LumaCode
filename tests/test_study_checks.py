import json
import os
import shutil
from pathlib import Path

import pytest

from lumacode.office import study

REAL = Path(os.environ.get("LUMA_TEST_STUDY", "/nonexistent"))  # a finished study project on this Mac


def spec(body="", quiz=None, **kw):
    s = {"title": "T", "minutes": 1, "sections": [{"heading": "H", "body": body}], "quiz": quiz or []}
    s.update(kw)
    return s


def test_reading_words_counts_parts_and_strips_markup():
    s = spec("**one** two <b>three</b> <svg><text>x y z</text></svg>",
             intro="a b", summary=["c d"],
             examples=[{"question": "q1", "steps": ["s1 s2"], "answer": "ans"}])
    s["sections"][0]["key_terms"] = [{"term": "ignored", "meaning": "m1 m2"}]
    assert study.reading_words(s) == 3 + 2 + 2 + 4 + 2


def test_reading_range():
    assert study.checks(spec(" ".join(["w"] * 120)))["reading"]["ok"]
    r = study.checks(spec("w " * 50))["reading"]
    assert r["target_words"] == [100, 140] and not r["ok"]
    assert not study.checks(spec("w " * 200))["reading"]["ok"]


def test_quiz_minutes():
    q = [{"type": "mcq"}, {"type": "truefalse"}, {"type": "short"}]
    assert study.quiz_minutes(q) == 3.0
    c = study.checks(spec("w " * 120, quiz=q * 4, quiz_minutes=10))["quiz"]
    assert c["minutes_est"] == 12 and c["target_minutes"] == [8, 12] and c["ok"]
    assert study.checks(spec("w " * 120, quiz=q))["quiz"]["target_minutes"] == [12, 18]


def test_messages():
    c = study.checks(spec("w " * 50, quiz=[{"type": "mcq"}], minutes=1, quiz_minutes=10))
    assert not c["checks_ok"]
    assert "reading is 50 words; 1 min needs 100-140: add ~50 words" in c["message"]
    assert "quiz is ~1 min; 10 min needs 8-12 min of questions: add ~7 questions or more short answers" in c["message"]


def test_headings_and_coverage(tmp_path):
    d = tmp_path / "attachments" / "a"
    d.mkdir(parents=True)
    (d / "p1.jpg.txt").write_text("2.4 Expanding brackets\nsome text\n2.4 Expanding brackets\n8.3 Circles\n12.10 lowercase no\n")
    (d / "p2.jpg.txt").write_text("8.1 Using angles with lines\n")
    assert study.headings((d / "p1.jpg.txt").read_text()) == {"2.4": "Expanding brackets", "8.3": "Circles"}
    s = spec("We learn about brackets and angles today.")
    c = study.checks(s, tmp_path)
    cov = c["coverage"]
    assert cov["headings"] == 3 and cov["covered"] == 2
    assert cov["missing"] == ["8.3 Circles"] and not cov["ok"]
    assert cov["units"] == 2 and cov["units_covered"] == 2
    assert "not covered: 8.3 Circles" in c["message"]
    assert "coverage" not in study.checks(s, tmp_path / "none")


@pytest.mark.skipif(not REAL.exists(), reason="real project absent")
def test_real_project(tmp_path):
    shutil.copytree(REAL, tmp_path / "p")
    s = json.loads((tmp_path / "p" / "study.json").read_text())
    c = study.checks(s, tmp_path / "p")
    print(json.dumps({k: c[k] for k in ("reading", "quiz", "coverage")}, indent=1))
    assert c["reading"]["ok"] is False
    assert c["coverage"]["missing"]
