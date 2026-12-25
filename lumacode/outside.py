"""What the sandbox can't do, done by LumaCode itself once you've said yes: push to GitHub, install with Homebrew, put a
file in a folder that isn't this chat's, or move junk to the Trash (the CleanUp skill). Approving one of these used to change nothing: the sandbox still blocked it.

Only whole, simple commands qualify, so what runs is exactly what the card shows. Nothing here runs without your yes."""
from __future__ import annotations

import asyncio
import os
import re
import shlex
import shutil
import sys
import tempfile
import types
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .clones import clone

LIMIT = 400  # the card shows this much of a command
TIMEOUT = 300
OUTPUT = 4000
ODD = re.compile(r"[\n;|&<>`$(){}\\*?\[\]~!#]")  # anything a shell would do more with than split it into words
NAME = re.compile(r"[\w][\w@.+-]*")
PUSH_FLAGS = {"-u", "--set-upstream", "--tags", "--follow-tags", "-q", "--quiet", "-v", "--verbose", "--porcelain"}
# A repo's own settings can name programs that git then runs. The model can write those settings, so with any key that
# isn't one of these, git doesn't run outside the sandbox.
SAFE_KEY = re.compile(r"core\.(repositoryformatversion|filemode|bare|logallrefupdates|ignorecase|precomposeunicode|autocrlf|eol|safecrlf|symlinks)"
                      r"|remote\..+\.(url|fetch|pushurl|gh-resolved)|branch\..+\.(remote|merge|rebase|gh-merge-base|vscode-merge-base|description)"
                      r"|user\.(name|email)|init\.defaultbranch|push\.(default|autosetupremote|followtags)|pull\.(rebase|ff)"
                      r"|submodule\..+\.(url|active)|extensions\.objectformat|commit\.gpgsign", re.I)
FIXED = {"core.hooksPath": "/dev/null", "core.fsmonitor": "false", "core.sshCommand": "ssh", "protocol.ext.allow": "never",
         "protocol.file.allow": "never"}  # and these win over the repo's, should they change after the look
SAFE_URL = re.compile(r"(https://|ssh://|git@)[\w.@:/~+-]+")


@dataclass
class Job:
    action: str  # what the card says
    reason: str
    run: object  # async () -> (worked, what it said)
    detail: dict = field(default_factory=dict)  # for the card: title and items, when a line of text isn't enough
    look: object = None  # async () -> "" or what to tell the model; runs before anybody is asked, and completes the action
    card: bool = False  # always the user's click, also when LumaCode settles permissions by itself
    declined: str = ""  # what the model is told after a no, when "find another way" would be wrong


def _tilde(p: str) -> str:
    home = os.path.expanduser("~")
    return "~" + p[len(home):] if p == home or p.startswith(home + "/") else p


def _split(cmd: str, project: str) -> tuple[list[str], str] | None:
    """(words, folder) of a command that is nothing but words, with at most one "cd FOLDER &&" in front."""
    cwd = project
    if m := re.match(r"\s*cd\s+(\"[^\"]+\"|'[^']+'|[^\s;&|]+)\s*&&\s*", cmd):
        cwd = os.path.realpath(os.path.join(project, os.path.expanduser(shlex.split(m[1])[0])))
        cmd = cmd[m.end():]
    cmd = re.sub(r"\s+2>&1\s*$", "", cmd.strip())
    if len(cmd) > LIMIT:
        return None
    try:
        words = shlex.split(cmd)
    except ValueError:
        return None
    bare = re.sub(r"'[^']*'|\"[^\"$`\\]*\"", "", cmd)  # inside plain quotes these are only letters
    tilde = re.sub(r"(?<=\s)~(?=/)", "", bare)
    return None if ODD.search(tilde) or not words or "=" in words[0] else (words, cwd)


async def _exec(argv: list[str], cwd: str, env: dict | None = None) -> tuple[bool, str]:
    keep = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GH_", "LUMA", "QWEN"))}
    p = await asyncio.create_subprocess_exec(*argv, cwd=cwd, env={**keep, "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1", **(env or {})},
                                             stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(p.communicate(), TIMEOUT)
    except asyncio.TimeoutError:
        p.kill()
        return False, f"It was still going after {TIMEOUT // 60} minutes, so it was stopped."
    return p.returncode == 0, out.decode("utf-8", "replace").strip()[-OUTPUT:]


async def _repo_fault(cwd: str) -> str:
    """Why git mustn't run outside the sandbox in this repo, or ""."""
    ok, out = await _exec(["git", "config", "--local", "--no-includes", "--list"], cwd)
    if not ok:
        return "this isn't a git repository"
    for line in out.splitlines():
        key, _, value = line.partition("=")
        if not SAFE_KEY.fullmatch(key):
            return f"the repository's setting {key} could run another program"
        if key.lower().endswith("url") and not SAFE_URL.fullmatch(value):
            return f"the address {value[:80]} isn't an ordinary remote"
    return ""


def _git_job(words: list[str], cwd: str, project: str) -> Job | None:
    from .policy import Ctx
    tool = shutil.which(words[0])
    if not tool or not (cwd == project or cwd.startswith(project + "/")):
        return None
    for w in words[1:]:  # nothing from elsewhere on the disk goes along, such as a key as the body of an issue
        v = w.split("=", 1)[-1]
        p = os.path.realpath(os.path.join(cwd, os.path.expanduser(v.lstrip("@"))))
        if (os.path.isabs(v) or v.startswith(("~", "@", "..")) or os.path.exists(p)) and not Ctx.under(p, project):
            return None

    async def run():
        if fault := await _repo_fault(cwd):
            return False, f"LumaCode didn't run it, because {fault}. The user can run it in a terminal."
        # The repo's hooks are programs too.
        return await _exec([tool, *words[1:]], cwd, {
            "GIT_CONFIG_COUNT": str(len(FIXED)), **{f"GIT_CONFIG_KEY_{i}": k for i, k in enumerate(FIXED)},
            **{f"GIT_CONFIG_VALUE_{i}": v for i, v in enumerate(FIXED.values())}})
    return Job(shlex.join(words), "it leaves this Mac, so it always waits for you", run)


def _save_job(ctx, src: str | None, text: str | None, dst: str) -> Job | None:
    """Put a file of this chat, or text, in a folder outside it."""
    if os.path.isdir(dst) and src:
        dst = os.path.join(dst, os.path.basename(src))
    dst = os.path.join(os.path.realpath(os.path.dirname(dst)), os.path.basename(dst))
    parent = os.path.dirname(dst)
    if os.path.isdir(dst) or os.path.islink(dst) or not os.path.isdir(parent) or ctx.inside(dst) or ctx.is_temp(dst):
        return None
    if ctx.is_cred(dst) or ctx.is_persist(dst) or ctx.is_protected(dst) or parent in ("/", os.path.expanduser("~")) and os.path.basename(dst).startswith("."):
        return None
    if src and (not ctx.inside(src) or ctx.is_cred(src) or not os.path.isfile(src)):
        return None

    async def run():
        fd, tmp = tempfile.mkstemp(dir=parent, prefix=".luma-")
        os.close(fd)
        try:
            if src:
                if os.path.realpath(src) != src or not os.path.isfile(src):  # swapped since you were asked
                    return False, f"{os.path.basename(src)} isn't there any more."
                os.unlink(tmp)
                await asyncio.to_thread(clone, src, tmp)
            else:
                Path(tmp).write_text(text)
                os.chmod(tmp, 0o644)
            os.replace(tmp, dst)
        except OSError as e:
            Path(tmp).unlink(missing_ok=True)
            return False, f"It couldn't be saved: {e.strerror or e}."
        return True, f"Saved to {_tilde(dst)}."
    over = " (replaces the one there)" if os.path.exists(dst) else ""
    return Job(f"save {os.path.basename(src or dst)} to {_tilde(parent)}{over}", "it's outside this chat's folder", run)


CLEANUP = Path(__file__).parent / "builtin_skills" / "CleanUp" / "cleanup.py"
_ITEM = re.compile(r"[a-z0-9][a-z0-9-]{0,45}")


def _cleaner():
    """The CleanUp skill's own script, from LumaCode's folder: a chat can't have changed that copy."""
    mod = sys.modules["lumacode_cleanup"] = types.ModuleType("lumacode_cleanup")  # its dataclass looks itself up there
    exec(compile(CLEANUP.read_text(), str(CLEANUP), "exec"), mod.__dict__)  # an import would leave a .pyc in the skill, which then looks changed
    return mod


def _clean_job(cmd: str, cwd: str) -> Job | None:
    """`python3 .../CleanUp/cleanup.py trash ITEM...` or `undo`. The command only carries names of items; what they stand
    for is looked up here, shown on the card, and checked again when it's moved."""
    if m := re.match(r"\s*cd\s+(\"[^\"]+\"|'[^']+'|(?:[^\s;&|\\]|\\.)+)\s*&&\s*", cmd):
        cwd, cmd = os.path.join(cwd, os.path.expanduser(shlex.split(m[1])[0])), cmd[m.end():]
    try:
        words = shlex.split(re.sub(r"\s+2>&1\s*$", "", cmd.strip()))
    except ValueError:
        return None
    if len(cmd) > 2 * LIMIT or "\n" in cmd.strip() or len(words) < 3 or words[0] not in ("python3", "python") or words[2] not in ("trash", "undo"):
        return None
    script = os.path.realpath(os.path.join(cwd, os.path.expanduser(words[1])))
    if script != os.path.realpath(config.DATA / "skills" / "CleanUp" / "cleanup.py") or not all(_ITEM.fullmatch(w) for w in words[3:]):
        return None
    cl, records = _cleaner(), str(config.DATA / "cleanup")
    again = f"[LumaCode] Nothing was moved, and the user wasn't asked: {{}}. Tell them that, and don't run it again in this reply."
    if words[2] == "undo":
        async def look_back() -> str:
            r = await asyncio.to_thread(cl.last, records)
            if not r:
                return again.format("there is no clean to undo")
            job.action = f"put the last clean ({len(r['moves'])} files and folders) back from the Trash"
            return ""

        async def back():
            r = await asyncio.to_thread(cl.undo, records)
            return bool(r["back"]), "\n".join([f"Put back: {r['back']}.", *r["left"][:20]])
        job = Job("put the last clean back from the Trash", "it changes files outside this chat's folder", back, look=look_back, card=True,
                  declined="[LumaCode] The user said no, so nothing was put back. Say so and stop.")
        return job
    items: list = []
    skipped: list = []

    async def look() -> str:
        take, left = await asyncio.to_thread(cl.look, words[3:])
        if not take:
            return again.format("; ".join(left) or "there is no safe junk to move right now")
        items[:], skipped[:] = take, left
        total = f"move {cl.size(sum(i.bytes for i in take))} to the Trash"
        # The whole list is on the card. This line is for the notification and the log.
        job.action = f"{total}: " + ", ".join(f"{i.label} {cl.size(i.bytes)}" for i in take)
        job.detail = {"title": total[0].upper() + total[1:], "items": [
            {"label": i.label, "size": cl.size(i.bytes), "note": "your own file" if i.group == "yours" else ""} for i in take]}
        return ""

    async def run():
        r = await asyncio.to_thread(cl.move, items, records)
        said = [f"Moved to the Trash: {i.label}, {cl.size(i.bytes)}" for i in r["moved"]]
        said += [f"Left alone: {x}" for x in skipped + r["left"]]
        if r["moved"]:
            said.append(f"Total: {cl.size(r['bytes'])}. The space comes back when the user empties the Trash. Until then `undo` puts it all back.")
        return bool(r["moved"]), "\n".join(said) or "Nothing was moved."
    job = Job("move junk to the Trash", "Nothing is deleted: it stays in the Trash until you empty it, and you can ask to undo this.", run, look=look, card=True,
              declined="[LumaCode] The user said no on the card, so nothing was moved. Don't try again or another way. Say so in one line and stop.")
    return job


def plan(ctx, tool_call: dict) -> Job | None:
    """The job to do outside the sandbox for this tool call, or None when it isn't one of these."""
    raw = tool_call.get("rawInput") if isinstance(tool_call.get("rawInput"), dict) else {}
    name = (tool_call.get("_meta") or {}).get("toolName") or ""
    project = os.path.realpath(ctx.project)
    if name == "write_file" and isinstance(raw.get("content"), str) and isinstance(raw.get("file_path"), str):
        return _save_job(ctx, None, raw["content"], ctx.resolve(raw["file_path"], project))
    cmd = raw.get("command")
    if isinstance(cmd, str) and "cleanup.py" in cmd and (job := _clean_job(cmd, os.path.join(project, raw.get("directory") or ""))):
        return job
    if not isinstance(cmd, str) or not (got := _split(cmd, project)):
        return None
    words, cwd = got
    if raw.get("directory"):
        cwd = os.path.realpath(os.path.join(project, raw["directory"]))
    if words[:2] == ["git", "-C"] and len(words) > 3:  # how Qwen4 writes it; _git_job checks the folder
        words, cwd = ["git", *words[3:]], os.path.realpath(os.path.join(cwd, os.path.expanduser(words[2])))
    prog, args = words[0], words[1:]
    if prog == "git" and args[:1] == ["push"] and all(NAME.fullmatch(a) or re.fullmatch(r"[\w./:-]+", a) and not a.startswith("-") and "::" not in a
                                                      or a in PUSH_FLAGS for a in args[1:]):
        return _git_job(words, cwd, project)
    if prog == "gh" and args and args[0] in ("pr", "issue", "release", "repo", "run", "workflow"):
        return _git_job(words, cwd, project)
    if prog == "brew" and args[:1] == ["install"] and (names := [a for a in args[1:] if a != "--cask"]) and all(NAME.fullmatch(a) for a in names):
        tool = shutil.which("brew")
        return Job(shlex.join(words), "it installs software on this Mac, so it always waits for you",
                   lambda: _exec([tool, *args], os.path.expanduser("~"), {"HOMEBREW_NO_AUTO_UPDATE": "1"})) if tool else None
    if prog == "cp":
        files = [a for a in args if a not in ("-f", "-p", "-v")]
        if len(files) == 2 and not any(f.startswith("-") for f in files):
            return _save_job(ctx, ctx.resolve(files[0], cwd), None, ctx.resolve(files[1], cwd))
    return None


def joined(tool_call: dict) -> str:
    """The note for a push or an install that's part of a longer command: the sandbox would block it even after a yes, so
    you aren't asked. Told here rather than in the prompt, where it would cost every task that never pushes anything."""
    raw = tool_call.get("rawInput") if isinstance(tool_call.get("rawInput"), dict) else {}
    cmd = raw.get("command")
    if isinstance(cmd, str) and (m := re.search(r"/CleanUp/cleanup\.py['\"]?\s+(trash|undo)\b", cmd)):
        return (f"[LumaCode] None of that command ran. Send it as a plain command of its own, with nothing joined to it: "
                f"python3 '{config.DATA / 'skills' / 'CleanUp' / 'cleanup.py'}' {m[1]}{' safe' if m[1] == 'trash' else ''}")
    m = re.search(r"(?:^|[;&|\n]\s*)(git (?:-C (?:\"[^\"]*\"|'[^']*'|\S+) )?push|gh (?:pr|issue|release|repo|run|workflow)|brew install)\b", cmd) if isinstance(cmd, str) else None
    return (f"[LumaCode] None of that command ran. Send `{'git push' if m[1].startswith('git') else m[1]}` as a plain command of its own, with nothing joined to it and no "
            "variables: LumaCode then asks the user and runs it for you. Run the other parts separately.") if m else ""


def note(job: Job, worked: bool, said: str) -> str:
    """What the model is told. Its own call was turned down, because LumaCode did it instead."""
    return (f"[LumaCode] The user approved this, and LumaCode did it for you outside the sandbox: {job.action}. "
            f"{'It worked.' if worked else 'It failed.'}{' It said:' + chr(10) + said if said else ''}\n"
            "Don't run it again" + (". Carry on from here." if worked else " unchanged. Tell the user what went wrong, or fix the cause first."))
