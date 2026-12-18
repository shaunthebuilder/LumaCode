"""A command that failed for a reason the harness can name gets one line saying what to do, carried by the reminder the
next model call already makes. The two strings below are the errors the last fortnight's real calls produced most."""
import asyncio
import json
from types import SimpleNamespace

from lumacode.daemon import Session
from lumacode.gateway import fold, prepare_request


def _session(tmp):
    said = []

    async def emit(kind, data):
        said.append((kind, data))

    return SimpleNamespace(id="t1", meta={"id": "t1", "dir": str(tmp)}, tools={}, emit=emit), said


def _update(s, text, status="failed", name="run_shell_command"):
    u = {"sessionUpdate": "tool_call_update", "toolCallId": "1", "status": status, "_meta": {"toolName": name},
         "content": [{"type": "content", "content": {"type": "text", "text": text}}]}
    asyncio.run(Session.on_notify(s, "session/update", {"update": u}))


def test_a_missing_file_names_the_nearest_names(tmp_path):
    for n in ("notes.txt", "notes.md.bak", "readme.md"):
        (tmp_path / n).write_text("x")
    s, said = _session(tmp_path)
    _update(s, "cat: notes.md: No such file or directory")
    assert "notes.txt" in s.shell_hint and "notes.md.bak" in s.shell_hint and str(tmp_path) in s.shell_hint
    assert "No such file or directory" in json.dumps(said)  # the error itself still travels, unchanged


def test_a_refused_path_points_at_the_project_folder(tmp_path):
    private = tmp_path / "Desktop"  # beside the project, not in it
    private.mkdir()
    (tmp_path / "proj").mkdir()
    s, _ = _session(tmp_path / "proj")
    _update(s, f"cp: {private}/plan.md: Operation not permitted")
    assert "Desktop" in s.shell_hint and str(tmp_path / "proj") in s.shell_hint and "user" in s.shell_hint
    other, _ = _session(tmp_path / "proj")
    _update(other, "sed: rewriting /etc/hosts in place: Operation not permitted")
    assert "project folder" in other.shell_hint and str(tmp_path / "proj") in other.shell_hint


def test_the_hint_rides_one_call_and_a_command_that_worked_says_nothing(tmp_path):
    (tmp_path / "notes.txt").write_text("x")
    s, _ = _session(tmp_path)
    _update(s, "cat: notes.md: No such file or directory")
    hint = s.shell_hint
    body = {"model": "m", "tools": [{"type": "function"}], "messages": [{"role": "user", "content": "go"}]}
    cards = []
    once = prepare_request(body, fold(None, hint), cards)
    assert [m["content"] for m in once["messages"] if m["role"] == "user"] == ["go", hint]
    assert prepare_request(body, fold(None, hint), cards)["messages"] == once["messages"]  # the same words, so placed once
    assert fold("nudge", None) == "nudge" and fold(None, None) is None
    for status, name, text in (("completed", "run_shell_command", "notes.txt"), ("failed", "read_file", "gone.md")):
        quiet, _ = _session(tmp_path)
        _update(quiet, text, status=status, name=name)
        assert not getattr(quiet, "shell_hint", None)

def test_a_script_in_the_project_that_is_not_executable(tmp_path):
    from lumacode.outputs import shell_hint
    (tmp_path / "run.sh").write_text("echo hi")
    (tmp_path / "run.sh").chmod(0o644)
    for text in ("bash: ./run.sh: Permission denied", "zsh: permission denied: ./run.sh"):
        h = shell_hint(text, str(tmp_path), "./run.sh")
        assert "isn't executable" in h and "macOS" not in h


def test_a_read_only_file_in_the_project_is_not_macos(tmp_path):
    from lumacode.outputs import shell_hint
    (tmp_path / "out.txt").write_text("x")
    (tmp_path / "out.txt").chmod(0o444)
    h = shell_hint("bash: out.txt: Permission denied", str(tmp_path), "echo x > out.txt")
    assert "inside the project" in h and "isn't executable" not in h
