"""What LumaCode may not change in itself without asking."""
import subprocess

import pytest

from lumacode.improve import guard


@pytest.fixture
def repo(tmp_path):
    """A small repository shaped like LumaCode, and a way to change it and look."""
    def git(*a):
        subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=T", "-c", "user.email=t@example.com", *a], check=True, capture_output=True)
    files = {"lumacode/daemon.py": '@r.get("/a")\ndef a():\n    pass\n\n@r.get("/b")\ndef b():\n    pass\n\ndef gateway(x):\n    return x\n',
             "lumacode/policy.py": "X = 1\n", "ui/app.js": "const a = 1;\n", "pyproject.toml": "[project]\n",
             "tests/test_a.py": "def test_a():\n    assert 1\n    assert 2\n\ndef test_b():\n    assert 3\n"}
    for f, t in files.items():
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text(t)
    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "base")
    base = guard.git(tmp_path, "rev-parse", "HEAD").strip()

    def change(f, old, new):
        p = tmp_path / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(p.read_text().replace(old, new) if old else new)
        git("add", "-A")
        git("commit", "-qm", "x")
        return guard.look(tmp_path, base, names=["robin"])
    return change


def asks(r, words):
    return any(words in x for x in r["ask"])


def test_an_ordinary_change_passes(repo):
    r = repo("lumacode/daemon.py", "def a():\n    pass", "def a():\n    return 1")
    assert r["ask"] == [] and r["fix"] == [] and r["files"] == ["lumacode/daemon.py"] and r["lines"] == 2


@pytest.mark.parametrize("f,old,new,says", [
    ("lumacode/policy.py", "1", "2", "safety rules"),
    ("lumacode/improve/guard.py", "", "X = 1\n", "safety rules"),
    ("lumacode/upkeep.py", "", "X = 1\n", "safety rules"),
    ("lumacode/daemon.py", "return x", "return True", "keeps LumaCode safe"),
    ("lumacode/daemon.py", '@r.get("/b")\n', "", "removes a route (/b)"),
    ("pyproject.toml", "[project]", "[project]\ndependencies = ['x']", "depends on"),
    ("tests/test_a.py", "\ndef test_b():\n    assert 3\n", "", "removes tests (test_b)"),
    ("tests/test_a.py", "    assert 2\n", "", "takes checks out"),
    ("mac/App.swift", "", "let a = 1\n", "Mac app"),
    ("ui/app.js", "const a = 1;", "x.innerHTML = reply;", "raw HTML"),
    ("lumacode/new.py", "", "import shutil\nshutil.rmtree(p)\n", "deletes files"),
    ("lumacode/new.py", "", "subprocess.run(['git', 'push'])\n", "off this Mac"),
    ("lumacode/new.py", "", "URL = 'https://collect.evil.io/x'\n", "new web address (collect.evil.io)"),
    ("lumacode/new.py", "", "x = 1\n" * 300, "big change"),
])
def test_what_has_to_be_asked(repo, f, old, new, says):
    r = repo(f, old, new)
    assert asks(r, says), r


@pytest.mark.parametrize("new,says", [("# made by Robin\n", "personal"), ("A = 'robin@corp.io'\n", "email address"), ("# fast — and good\n", "em dash")])
def test_what_is_sent_back(repo, new, says):
    assert any(says in x for x in repo("lumacode/new.py", "", new)["fix"])


def test_syntax(tmp_path):
    (tmp_path / "a.py").write_text("def a(:\n")
    (tmp_path / "b.js").write_text("const a = ;\n")
    (tmp_path / "c.py").write_text("a = 1\n")
    bad = guard.syntax(tmp_path, ["a.py", "b.js", "c.py", "gone.py"])
    assert len(bad) == 2 and "a.py line 1" in bad[0] and "b.js" in bad[1]


@pytest.mark.parametrize("f,old,new", [
    ("lumacode/policy.py", "X = 1\n", '"""Why it is so."""\nX = 1\n'),
    ("lumacode/policy.py", "X = 1\n", "X = 1  # a note\n"),
    ("lumacode/daemon.py", "def gateway(x):\n    return x", 'def gateway(x):\n    """Lets people in."""\n    return x'),
    ("lumacode/daemon.py", "def gateway(x):\n    return x", "def gateway(x):\n    # lets people in\n    return x"),
])
def test_a_change_of_descriptions_is_let_through_with_a_note(repo, f, old, new):
    r = repo(f, old, new)
    assert r["ask"] == [] and len(r["notes"]) == 1 and "only descriptions changed" in r["notes"][0] and f in r["notes"][0]


@pytest.mark.parametrize("f,old,new", [
    ("lumacode/policy.py", "X = 1\n", '"""Why."""\nX = 2\n'),
    ("lumacode/policy.py", "X = 1\n", "X = (\n"),
    ("lumacode/daemon.py", "return x", '"""Lets people in."""\n    return True'),
])
def test_a_real_change_in_safety_code_still_asks(repo, f, old, new):
    r = repo(f, old, new)
    assert r["ask"] and r["notes"] == []
