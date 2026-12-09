import shutil
from pathlib import Path

import pytest

from lumacode import skills as sk

FIX = Path(__file__).parent / "fixtures" / "skills" / "claude"


@pytest.fixture
def found():
    return {s.name: s for s in sk.discover(FIX)}


def test_discovery_and_dedupe(found):
    assert {n for n, s in found.items() if s.source != "builtin"} == {"plain", "tooly", "webby", "agenty", "plug"}
    assert {"deck", "doc", "email", "study", "webapp", "macapp", "research"} <= set(found)
    assert found["plug"].source == "plugin" and ".openclaw" not in found["plug"].path
    # "dupe" folder has the same content as "plain": deduped by name and hash
    assert sum(1 for s in sk.discover(FIX) if s.name == "plain") == 1


def test_frontmatter():
    meta, body = sk.parse_frontmatter((FIX / "skills/plain/SKILL.md").read_text())
    assert meta["description"] == "A plain skill that needs no tools."
    assert body.strip().startswith("Read the brief")
    meta, _ = sk.parse_frontmatter((FIX / "skills/tooly/SKILL.md").read_text())
    assert sk.parse_allowed_tools(meta["allowed-tools"]) == {"Bash", "Read", "Edit"}
    assert sk.parse_allowed_tools(["Bash(git add:*, git commit:*)", "Grep"]) == {"Bash", "Grep"}


def test_prose_words_not_matched():
    assert sk.scan_tools("Read the file and Write a summary, then Edit it.") == set()
    assert sk.scan_tools("Use `Read` and the Write tool and `Edit`.") == {"Read", "Write", "Edit"}


def test_verdicts(found):
    assert found["plain"].verdict == "ready"
    assert found["tooly"].verdict == "adapted"
    assert found["plug"].verdict == "adapted" and found["plug"].required == ["Grep"]
    assert found["webby"].verdict == "incompatible" and found["webby"].missing == ["WebSearch"]
    assert found["agenty"].missing == ["Task", "mcp__drive__search"]
    # once web_search is registered, webby turns adapted
    later = sk.discover(FIX, available=sk.HARNESS_TOOLS | {"web_search", "fetch_page"})
    assert {s.name: s for s in later}["webby"].verdict == "adapted"
    assert found["plain"].desc_tokens > 0 and found["plain"].body_tokens > 0


def test_header_names_only_used_tools():
    h = sk.header({"Bash", "Read"}, Path("/x/skills/t"))
    assert "Bash is run_shell_command" in h and "Read is read_file" in h
    assert "Edit" not in h and "web_search" not in h and "/x/skills/t" in h


def test_install_rewrites_and_header(tmp_path, found):
    dest = sk.install(found["tooly"], tmp_path)
    text = (dest / "SKILL.md").read_text()
    assert text.startswith("---\nname: tooly")
    assert "In this harness: Bash is run_shell_command, Edit is edit, Read is read_file." in text
    assert f"Run {dest}/scripts/go.sh then check." in text
    assert (dest / "scripts/go.sh").is_file()
    plug = sk.install(found["plug"], tmp_path)
    assert f"Run {plug}/x.sh" in (plug / "SKILL.md").read_text()
    reg = sk.load_registry(tmp_path)
    assert reg["tooly"]["source_hash"] == found["tooly"].hash and reg["tooly"]["source"] == "user"
    with pytest.raises(ValueError, match="adapt with Claude Code"):
        sk.install(found["webby"], tmp_path)


def test_update_by_hash(tmp_path):
    src = tmp_path / "claude"
    shutil.copytree(FIX, src)
    s = {x.name: x for x in sk.discover(src)}["plain"]
    home = tmp_path / "home"
    sk.install(s, home)
    assert not sk.update(s, home)
    (src / "skills/plain/SKILL.md").write_text((src / "skills/plain/SKILL.md").read_text() + "\nMore.\n")
    s2 = {x.name: x for x in sk.discover(src)}["plain"]
    assert sk.needs_update(s2, home) and sk.update(s2, home)
    assert "More." in (home / "skills/plain/SKILL.md").read_text()


def test_remove_to_trash(tmp_path, found):
    sk.install(found["plain"], tmp_path)
    trash = tmp_path / "Trash"
    moved = sk.remove("plain", tmp_path, trash)
    assert moved == trash / "plain" and (moved / "SKILL.md").is_file()
    assert not (tmp_path / "skills/plain").exists() and "plain" not in sk.load_registry(tmp_path)


def test_adapted_copy_wins(tmp_path):
    (tmp_path / "skills-adapted/x").mkdir(parents=True)
    assert sk.source_dir("x", Path("/orig"), tmp_path) == tmp_path / "skills-adapted/x"
    assert sk.source_dir("y", Path("/orig"), tmp_path) == Path("/orig")
