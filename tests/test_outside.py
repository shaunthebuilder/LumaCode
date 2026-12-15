"""Jobs the sandbox can't do: only whole, simple commands, only after a yes, and done by LumaCode itself."""
import asyncio
import os
import subprocess
from pathlib import Path

import pytest

from lumacode import outside
from lumacode.policy import Ctx, load_policy


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setattr(Ctx, "is_temp", lambda self, p: False)  # pytest's own folders are temp folders
    (tmp_path / "proj").mkdir()
    (tmp_path / "Documents").mkdir()
    (tmp_path / "proj" / "memo.docx").write_text("memo")
    return Ctx(str(tmp_path / "proj"), load_policy())


def shell(cmd, **raw):
    return {"_meta": {"toolName": "run_shell_command"}, "rawInput": {"command": cmd, **raw}}


def git(d, *a):
    subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@b", *a], cwd=d, check=True, capture_output=True)


def test_a_file_goes_to_another_folder(ctx, tmp_path):
    job = outside.plan(ctx, shell(f"cp memo.docx {tmp_path}/Documents/"))
    assert job.action == f"save memo.docx to {os.path.realpath(tmp_path)}/Documents"
    worked, said = asyncio.run(job.run())
    assert worked and (tmp_path / "Documents" / "memo.docx").read_text() == "memo" and len(list((tmp_path / "Documents").iterdir())) == 1
    assert "replaces the one there" in outside.plan(ctx, shell(f"cp memo.docx '{tmp_path}/Documents/memo.docx'")).action
    job = outside.plan(ctx, {"_meta": {"toolName": "write_file"}, "rawInput": {"file_path": f"{tmp_path}/Documents/n.md", "content": "hi"}})
    assert asyncio.run(job.run())[0] and (tmp_path / "Documents" / "n.md").read_text() == "hi"


def test_what_is_not_a_plain_save_stays_in_the_sandbox(ctx, tmp_path):
    out = f"{tmp_path}/Documents"
    (tmp_path / "secret.txt").write_text("s")
    (tmp_path / "proj" / "link").symlink_to(tmp_path / "secret.txt")
    for cmd in (f"cp memo.docx {out}/ && rm -rf ~", f"cp $(cat x) {out}/", f"cp ../secret.txt {out}/", f"cp link {out}/", f"cp -R . {out}/",
                f"cp memo.docx {out}/; ls", f"cp *.docx {out}/", "cp memo.docx copy.docx", f"cp memo.docx {out}/nowhere/x.docx",
                "cp memo.docx ~/.ssh/authorized_keys", "cp memo.docx ~/.zshrc", "cp memo.docx ~/Library/LaunchAgents/a.plist", f"X=1 cp memo.docx {out}/"):
        assert outside.plan(ctx, shell(cmd)) is None, cmd


def test_push_runs_only_where_the_repo_names_no_programs(ctx, tmp_path, monkeypatch):
    p = tmp_path / "proj"
    git(p, "init", "-q", "-b", "main")
    git(p, "remote", "add", "origin", "https://github.com/a/b.git")
    ran = []
    real = outside._exec

    async def fake(argv, cwd, env=None):
        if "config" in argv:
            return await real(argv, cwd, env)
        ran.append((argv[1:], env))
        return True, "pushed"
    monkeypatch.setattr(outside, "_exec", fake)
    assert outside.plan(ctx, shell(f'git -C "{p}" push origin main')).action == "git push origin main"
    assert outside.plan(ctx, shell(f'git -C "{tmp_path}" push origin main')) is None
    job = outside.plan(ctx, shell("git push -u origin main 2>&1"))
    assert asyncio.run(job.run()) == (True, "pushed")
    assert ran[0][0] == ["push", "-u", "origin", "main"] and "/dev/null" in ran[0][1].values()
    for key, value in (("core.sshCommand", "touch /tmp/x"), ("credential.helper", "!sh x"), ("remote.origin.url", "ext::sh -c x"), ("include.path", "x")):
        before = (p / ".git" / "config").read_text()
        git(p, "config", key, value)
        worked, said = asyncio.run(outside.plan(ctx, shell("git push origin main")).run())
        assert not worked and "terminal" in said and len(ran) == 1, key
        (p / ".git" / "config").write_text(before)


def test_which_commands_qualify(ctx):
    for cmd in ("git push --receive-pack=x origin", "git push ext::sh", "git -C /x push", "gh api /user", "gh issue create --body-file ~/.netrc",
                "gh issue create -F /etc/hosts", "brew install ./x.rb", "brew install a/b/c", "brew install x --HEAD", "brew uninstall x",
                "git push origin main | tee log", "git push origin main\nrm x", "git push " + "x" * 500):
        assert outside.plan(ctx, shell(cmd)) is None, cmd
    if outside.shutil.which("brew"):
        assert outside.plan(ctx, shell("brew install --cask firefox")).action == "brew install --cask firefox"


def test_the_model_hears_it_was_done_for_it():
    job = outside.Job("git push origin main", "x", None)
    assert "It worked. It said:\nok" in outside.note(job, True, "ok") and "It failed." in outside.note(job, False, "")


def test_a_push_inside_a_longer_command_is_sent_back_unasked():
    assert "`git push`" in outside.joined(shell("git add -A && git commit -m x && git push origin main"))
    assert "`git push`" in outside.joined(shell('git -C "/a b" commit -m x && git -C "/a b" push'))
    assert "`brew install`" in outside.joined(shell("which jq || brew install jq"))
    assert not outside.joined(shell("echo 'git push is off'")) and not outside.joined(shell("git status"))
