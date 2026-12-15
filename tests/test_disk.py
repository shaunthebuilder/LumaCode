"""LumaCode keeps its own footprint small: shared copies of skills and a log with a size."""
import logging
import os

from lumacode import clones, daemon


def test_equal_big_files_become_clones_and_the_rest_stay(tmp_path):
    a, b = tmp_path / "claude" / "skills" / "x", tmp_path / "home" / "skills" / "x"
    for d in (a, b):
        d.mkdir(parents=True)
        (d / "big.bin").write_bytes(b"z" * clones.BIG)
        (d / "SKILL.md").write_text(str(d))
    (b / "mine.bin").write_bytes(b"m" * clones.BIG)
    before = os.stat(b / "big.bin").st_ino
    clones.share_skills(tmp_path / "home", tmp_path / "claude")
    assert os.stat(b / "big.bin").st_ino != before and (b / "big.bin").read_bytes() == b"z" * clones.BIG
    assert (b / "SKILL.md").read_text() == str(b) and (b / "mine.bin").exists() and (tmp_path / "home/skills/.shared").exists()
    (b / "big.bin").write_bytes(b"new")  # a clone is a file of its own
    assert (a / "big.bin").stat().st_size == clones.BIG


def test_a_huge_log_is_cut_to_its_end(tmp_path, monkeypatch):
    p = tmp_path / "lumad.log"
    p.write_bytes(b"old line\n" * 700_000 + b"last line\n")
    monkeypatch.setattr(daemon, "LOG_FILE", p)
    monkeypatch.setattr(logging, "basicConfig", lambda **k: [h.close() for h in k["handlers"]])
    daemon.log_to_file()
    assert p.stat().st_size <= 1_000_000 and p.read_bytes().endswith(b"last line\n") and p.read_bytes().startswith(b"old line\n")
