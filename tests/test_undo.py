"""What a task changed, and taking it back."""
import os
import time
from types import SimpleNamespace

import pytest

from lumacode import undo


@pytest.fixture
def chat(tmp_path):
    (tmp_path / "proj" / "sub").mkdir(parents=True)
    (tmp_path / "chats" / "s1").mkdir(parents=True)
    p = tmp_path / "proj"
    (p / "a.txt").write_text("one")
    (p / "sub" / "b.txt").write_text("two")
    (p / "same.txt").write_text("x")
    return SimpleNamespace(dir=tmp_path / "chats" / "s1", meta={"dir": str(p)}), p


def task(s, p):
    n = undo.begin(s)
    time.sleep(0.01)
    (p / "a.txt").write_text("ONE!")
    (p / "sub" / "b.txt").unlink()
    (p / "new").mkdir()
    (p / "new" / "c.txt").write_text("three")
    os.utime(p / "same.txt")  # touched, not changed
    return n, undo.finish(s, n)


def state(p):
    return {str(f.relative_to(p)): f.read_text() for f in p.rglob("*") if f.is_file()}


def test_undo_and_redo(chat):
    s, p = chat
    before = state(p)
    n, files = task(s, p)
    after = state(p)
    assert [(f["path"], f["how"]) for f in files] == [("a.txt", "changed"), ("new/c.txt", "made"), ("sub/b.txt", "deleted")]
    assert undo.swap(s, n) == {"undone": True, "done": 3, "left": []} and state(p) == before and not (p / "new").exists()
    assert undo.swap(s, n) == {"undone": False, "done": 3, "left": []} and state(p) == after


def test_only_what_changed_is_kept(chat):
    s, p = chat
    (p / "big.bin").write_bytes(b"1" * 5_000_000)
    n, _ = task(s, p)
    kept = [str(f.relative_to(s.dir / "undo" / str(n))) for f in (s.dir / "undo").rglob("*") if f.is_file()]
    assert sorted(kept) == ["keep/a.txt", "keep/sub/b.txt", "task.json"]
    m = undo.begin(s)
    assert undo.finish(s, m) == [] and not (s.dir / "undo" / str(m)).exists()


def test_a_file_you_changed_since_is_left_alone(chat):
    s, p = chat
    n, _ = task(s, p)
    (p / "a.txt").write_text("my own words")
    r = undo.swap(s, n)
    assert r["left"] == ["a.txt"] and r["done"] == 2 and (p / "a.txt").read_text() == "my own words"
    assert [x["path"] for x in undo.review(s, n)["files"] if x["since"]] == ["a.txt"]


def test_two_tasks_undone_one_after_the_other(chat):
    s, p = chat
    first = state(p)
    n, _ = task(s, p)
    m = undo.begin(s)
    time.sleep(0.01)
    (p / "a.txt").write_text("and again")
    undo.finish(s, m)
    assert undo.swap(s, n)["left"] == ["a.txt"]  # the later one first
    undo.swap(s, n)
    assert undo.swap(s, m)["done"] == 1 and undo.swap(s, n)["left"] == [] and state(p) == first


def test_a_folder_swapped_for_a_link_is_not_followed(chat, tmp_path):
    s, p = chat
    n, _ = task(s, p)
    out = tmp_path / "elsewhere"
    out.mkdir()
    (p / "sub").rmdir()
    (p / "sub").symlink_to(out)
    assert "sub/b.txt" in undo.swap(s, n)["left"] and not any(out.iterdir())


def test_review_shows_words_even_in_word_files(chat):
    from docx import Document
    s, p = chat
    d = Document(); d.add_paragraph("Old price"); d.save(p / "m.docx")
    n = undo.begin(s)
    time.sleep(0.01)
    d = Document(); d.add_paragraph("New price"); d.save(p / "m.docx")
    undo.finish(s, n)
    x = undo.review(s, n)["files"][0]
    assert (x["old"], x["new"]) == ("Old price", "New price")
    undo.swap(s, n)
    assert undo.review(s, n)["files"][0]["old"] == "Old price"


def test_room_is_limited(chat, monkeypatch, tmp_path):
    s, p = chat
    monkeypatch.setattr(undo, "KEEP", 3)
    for i in range(5):
        n = undo.begin(s)
        (p / "a.txt").write_text("v" * (i + 10))
        undo.finish(s, n)
    undo.begin(s)  # cut off
    undo.clean(tmp_path / "chats")
    assert sorted(int(d.name) for d in (s.dir / "undo").iterdir()) == [3, 4, 5]
    monkeypatch.setattr(undo, "CAP", 1)
    undo.trim(tmp_path / "chats")
    assert not list((s.dir / "undo").iterdir())
    with pytest.raises(LookupError):
        undo.swap(s, 5)
    monkeypatch.setattr(undo, "MAX_FILES", 2)
    with pytest.raises(undo.TooBig):
        undo.begin(s)
