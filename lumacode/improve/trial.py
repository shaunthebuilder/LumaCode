"""Trying out a changed copy of LumaCode: its tests, real tasks on a private LumaCode, and pictures of its interface.

Everything here runs code the model has just written, so it runs inside a fence: it can write only to the copy, temp
folders and its own data, and can't read logins, keys or the owner's chats. `code` is the folder of the copy."""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import re
import secrets
import shutil
import signal
import statistics
import subprocess
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from .. import config

PORT, GW_PORT = 7798, 7801  # the trial LumaCode's; its two web proxies take the next two
SHARDS = 6                  # test files side by side: 100 s for all of them, against 390 s one after the other
RUNNING: set[int] = set()   # process groups started here, so that all of it can be ended at once

# Chrome, LibreOffice and Swift must work in here, which the chats' own sandbox doesn't allow, so it's a narrower one.
FENCE = """(version 1)
(allow default)
(deny file-write* (subpath "{home}"))
(allow file-write* (subpath "/private/tmp") (subpath "/private/var/folders") {own}
  (subpath "{home}/Library/Caches") (subpath "{home}/Library/Application Support/LibreOffice") (subpath "{home}/Library/Logs")
  (subpath "{home}/Library/Saved Application State") (subpath "{home}/Library/Developer") (subpath "{home}/.cache"))
(deny file-read* {closed})
(deny file-write* {closed})
(allow file-read* (subpath "{home}/.claude/skills"))
"""


# ---- the fence ----------------------------------------------------------------
def closed_paths() -> list[str]:
    import tomllib
    pol = tomllib.loads((config.HARNESS / "policy.toml").read_text())["paths"]["credential"]
    private = ["~/Library/Mail", "~/Library/Messages", "~/Library/Cookies", "~/Library/Application Support/Google/Chrome", "~/.zsh_history"]
    live = Path.home() / "Library" / "Application Support" / "LumaCode"
    return [os.path.realpath(os.path.expanduser(p)) for p in [*pol, *private]] + [
        str(live / n) for n in ("sessions", "api.token", "approvals.jsonl", "audit.log", "browser")]


def fence(writable) -> Path:
    q = lambda p: '(subpath "%s")' % str(p).replace("\\", "\\\\").replace('"', '\\"')
    text = FENCE.format(home=os.path.realpath(Path.home()), own=" ".join(q(os.path.realpath(p)) for p in writable),
                        closed=" ".join(q(p) for p in closed_paths()))
    fd, name = tempfile.mkstemp(prefix="luma-fence-", suffix=".sb")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    return Path(name)


def environment(code, **more) -> dict:
    keep = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET|PASSWORD|^LUMA|^QWEN|^GIT_", k)}
    return {**keep, "PYTHONPATH": str(code), "PYTHONDONTWRITEBYTECODE": "1", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_TERMINAL_PROMPT": "0", "GIT_AUTHOR_NAME": "Trial", "GIT_AUTHOR_EMAIL": "trial@example.com", "GIT_COMMITTER_NAME": "Trial",
            "GIT_COMMITTER_EMAIL": "trial@example.com", "LUMA_FENCED": "1",  # its own tests skip what needs a second fence
            **{k: str(v) for k, v in more.items()}}


def _end(pgid: int, sig: int = signal.SIGTERM) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, sig)


def stop() -> None:
    """End everything started here. The owner is back and wants the Mac to themselves."""
    groups = list(RUNNING)
    for g in groups:
        _end(g)
    if groups:
        t = threading.Timer(3, lambda: [_end(g, signal.SIGKILL) for g in groups])
        t.daemon = True
        t.start()


async def run(argv, cwd, writable, env=None, timeout: float = 900) -> tuple[int, str]:
    """A command inside the fence, with what it printed. -15: stop() ended it. -9: it took too long."""
    sb = fence(writable)
    try:
        with tempfile.TemporaryFile() as out:
            p = await asyncio.create_subprocess_exec("/usr/bin/sandbox-exec", "-f", str(sb), *map(str, argv), cwd=str(cwd),
                                                     env=env or environment(cwd), stdin=asyncio.subprocess.DEVNULL, stdout=out,
                                                     stderr=asyncio.subprocess.STDOUT, start_new_session=True)
            RUNNING.add(p.pid)
            late = False
            try:
                await asyncio.wait_for(p.wait(), timeout)
            except asyncio.TimeoutError:
                late = True
            finally:
                _end(p.pid, signal.SIGKILL)  # whatever it left running too
                RUNNING.discard(p.pid)
            await p.wait()
            size = out.seek(0, os.SEEK_END)
            out.seek(max(0, size - 200_000))
            text = out.read().decode(errors="replace")
        return (-9, text + "\n[timed out]") if late else (p.returncode, text)
    finally:
        sb.unlink(missing_ok=True)


# ---- tests ----------------------------------------------------------------------
def test_files(code) -> list[str]:
    return sorted(f"tests/{p.name}" for p in (Path(code) / "tests").glob("test_*.py"))


async def _shard(code, files: list[str], tmp: Path, timeout: float) -> tuple[dict, str]:
    """{test id: None when it passed, else what went wrong}, and why nothing ran if nothing did."""
    home = tmp / "home"
    home.mkdir(parents=True)
    report = tmp / "report.xml"
    rc, text = await run([config.PYTHON, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider", f"--junitxml={report}", *files],
                         code, [code, tmp], environment(code, LUMACODE_HOME=home), timeout)
    try:
        cases = ET.parse(report).getroot().iter("testcase")
    except (OSError, ET.ParseError):
        return {}, "stopped" if rc == -15 else text[-1500:] or f"pytest ended with {rc}"
    out = {}
    for c in cases:
        bad = next((x for x in c if x.tag in ("failure", "error")), None)
        if any(x.tag == "skipped" for x in c):
            continue
        out[f"{c.get('classname')}::{c.get('name')}"] = None if bad is None else (bad.text or bad.get("message") or "")[-1200:]
    return out, ""


async def results(code, files: list[str], timeout: float = 900) -> tuple[dict, str]:
    """Every test's result. Whole files share a shard, because tests in one file may build on each other."""
    files = [f for f in files if (Path(code) / f).exists()]
    groups = [g for g in (files[i::SHARDS] for i in range(SHARDS)) if g]
    with tempfile.TemporaryDirectory(prefix="luma-tests-") as t:
        done = await asyncio.gather(*(_shard(code, g, Path(t) / str(i), timeout) for i, g in enumerate(groups)))
    return {k: v for r, _ in done for k, v in r.items()}, "\n".join(b for _, b in done if b)


async def tests(code, files=None) -> dict:
    t0 = time.monotonic()
    got, broken = await results(code, list(files) if files is not None else test_files(code))
    failed = sorted(k for k, v in got.items() if v is not None)
    return {"failed": failed, "passed": len(got) - len(failed), "broken": broken, "tails": {k: got[k] for k in failed},
            "seconds": round(time.monotonic() - t0)}


def affected(code, changed) -> list[str]:
    """The test files that touch what changed: a quick answer before the long one."""
    code, hits = Path(code), []
    words = {Path(c).stem for c in changed if c.endswith(".py") and not c.startswith("tests/") and Path(c).stem != "__init__"}
    names = {Path(c).name for c in changed if not c.endswith(".py")}
    ui = any(c.startswith("ui/") for c in changed)
    rx = re.compile(r"\b(?:%s)\b" % "|".join(map(re.escape, words))) if words else None
    for f in test_files(code):
        text = (code / f).read_text(errors="replace")
        score = 100 if f in changed else (len(rx.findall(text)) if rx else 0) + 5 * sum(n in text for n in names) + (3 if ui and "ui" in f else 0)
        if score:
            hits.append((-score, f))
    return sorted(f for _, f in sorted(hits)[:14])


async def flips(base, code, files) -> list[str]:
    """The tests that pass with the change and don't without it: the proof that it does something."""
    files = [f for f in files if (Path(code) / f).exists()]
    if not files:
        return []
    with tempfile.TemporaryDirectory(prefix="luma-base-") as t:
        old = Path(t) / "base"
        subprocess.run(["/bin/cp", "-Rc", str(base), str(old)], check=True)
        shutil.copytree(Path(code) / "tests", old / "tests", dirs_exist_ok=True)
        (now, _), (was, _) = await asyncio.gather(results(code, files), results(old, files))
    return sorted(k for k, v in now.items() if v is None and was.get(k, "missing") is not None)


# ---- a LumaCode of its own --------------------------------------------------------
def trial_home(home: Path, settings: dict | None = None) -> None:
    """The owner's models, skills and profile; never their chats, keys, cloud services or browser."""
    home.mkdir(parents=True, exist_ok=True)
    for n in ("skills", "skills-adapted", "skills.json", "profile.md"):
        if (config.DATA / n).exists():
            subprocess.run(["/bin/cp", "-Rc", str(config.DATA / n), str(home / n)], check=False, capture_output=True)
    try:
        s = json.loads((config.DATA / "settings.json").read_text())
    except (OSError, ValueError):
        s = {}
    s = {k: v for k, v in s.items() if k not in ("cloud", "browser")}
    for m in s.get("models") or []:
        if settings and m.get("id") == settings.get("id"):
            m.update({k: v for k, v in settings.items() if k == "effort"})
            if settings.get("sampling"):
                m["sampling"] = {**(m.get("sampling") or {}), **settings["sampling"]}
    (home / "settings.json").write_text(json.dumps(s, indent=1))


async def _healthy() -> bool:
    import aiohttp
    with contextlib.suppress(aiohttp.ClientError, asyncio.TimeoutError, OSError):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2)) as c, c.get(f"http://127.0.0.1:{PORT}/health") as r:
            return r.status == 200
    return False


@contextlib.asynccontextmanager
async def started(code, home: Path):
    """The copy's own LumaCode, running on its own ports and data. Raises RuntimeError with its last words if it doesn't start."""
    env = environment(code, LUMACODE_HOME=home, LUMA_PORT=PORT, LUMA_GW_PORT=GW_PORT,
                      LUMA_SANDBOX=0)  # a sandbox can't start inside the fence, and the fence is already round everything
    if await _healthy():
        raise RuntimeError(f"something else is using port {PORT}")
    job = asyncio.ensure_future(run([config.PYTHON, "-m", "lumacode.daemon"], code, [code, home], env, 6 * 3600))
    try:
        for _ in range(120):
            if job.done() or await _healthy():
                break
            await asyncio.sleep(0.5)
        if job.done() or not await _healthy():
            raise RuntimeError("it didn't start: " + (job.result()[1][-1500:] if job.done() else "no answer within a minute"))
        yield env
    finally:
        with contextlib.suppress(OSError, ValueError):
            os.kill(int((home / "lumad.pid").read_text()), signal.SIGTERM)  # it closes its chats itself
        done, _ = await asyncio.wait({job}, timeout=8)
        if not done:
            job.cancel()
            await asyncio.wait({job})


async def battery(code, tasks, tag, settings=None) -> list[dict]:
    """Real tasks from eval/battery on the copy, one after the other. Each result also holds its model calls."""
    runs = Path(code) / "eval" / "battery" / "runs" / tag
    with tempfile.TemporaryDirectory(prefix="luma-trial-") as t:
        home = Path(t) / "data"
        trial_home(home, settings)
        async with started(code, home) as env:
            rc, text = await run([config.PYTHON, "eval/battery/run.py", *tasks, "--date", tag], code, [code, home], env, 1500 * len(tasks))
    if rc == -15:
        raise asyncio.CancelledError
    out = []
    for task in tasks:
        try:
            r = json.loads((runs / task / "result.json").read_text())
            r["calls"] = [e for e in map(json.loads, (runs / task / "events.jsonl").read_text().splitlines()) if e.get("type") == "model_call"]
        except (OSError, ValueError) as e:
            raise RuntimeError(f"{task} gave no result: {text[-400:] or e}") from None
        r["folder"] = str(runs / task)
        out.append(r)
    return out


def measures(results) -> dict:
    calls = [c for r in results for c in r.get("calls") or [] if c.get("prompt_tokens")]
    total = lambda k: sum(c.get(k) or 0 for c in calls)
    checks = [c for r in results for c in r.get("checks") or []]
    return {"checks_passed": sum(bool(c["ok"]) for c in checks), "checks": len(checks),
            "wall_s": round(sum((r.get("metrics") or {}).get("wall_s") or 0 for r in results), 1), "calls": len(calls),
            "out_tokens": total("completion_tokens"), "reread_tokens": total("reread_tokens"),
            "read_tokens": total("prompt_tokens") - total("cached_tokens"),  # what the model had to read afresh
            "cached": round(total("cached_tokens") / max(1, total("prompt_tokens")), 3),
            "first_word_s": round(statistics.median([c.get("ttft_s") or 0 for c in calls]), 2) if calls else 0}


# ---- pictures of the interface ------------------------------------------------------
def demo_home(home: Path) -> None:
    """Three made-up chats, so the interface has something to show."""
    day = time.strftime("%Y-%m-%d")
    say = lambda t: {"type": "update", "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": t}}}
    tool = lambda i, name, title, raw: [{"type": "update", "update": {"sessionUpdate": k, "toolCallId": i, "status": st, "title": title, "kind": "other",
                                         "content": [], "locations": [], "rawInput": raw, "_meta": {"toolName": name}}}
                                        for k, st in (("tool_call", "pending"), ("tool_call_update", "completed"))]
    steps = ["Read the brief", "Write the slides", "Look at every slide"]
    chats = [
        ("1201-demo01", "Harbour festival deck", "Make a six-slide deck that asks the council for the festival budget", [
            {"type": "plan", "source": "update_plan", "entries": [{"content": x, "status": "completed"} for x in steps]},
            *tool("t1", "read_file", "brief.md", {"file_path": "brief.md"}), *tool("t2", "mcp__luma__deck_build", "festival.pptx", {"spec_path": "deck.json"}),
            say("The deck is ready: **festival.pptx**, six slides. It leads with the ask, 40,000 for two weekends, and shows last year's "
                "visitors as a chart.\n\n| Year | Visitors |\n|---|---|\n| 2024 | 8,200 |\n| 2025 | 11,400 |\n\nThe ferry times on slide 5 need a check."),
            {"type": "turn_end", "stopReason": "end_turn", "seconds": 171.2}]),
        ("1201-demo02", "Reply to the choir", "Reply to the choir and accept the Thursday rehearsal", [
            {"type": "draft", "id": "d1", "v": 1, "title": "", "subject": "Thursday rehearsal", "to": "", "cc": "", "format": "email", "notes": [], "words": 31,
             "text": "Hi Maya,\n\nThursday at six works for me. Could you send the song list by Tuesday, so I can practise?\n\nThanks,\nRobin"},
            {"type": "turn_end", "stopReason": "end_turn", "seconds": 19.4}]),
        ("1201-demo03", "Seating planner", "Build a page that plans table seats for 60 guests", [
            *tool("t3", "write_file", "seats.html", {"file_path": "seats.html"}), say("The page is half built: guests can be added, but not moved yet."),
            {"type": "error", "message": "The model server stopped answering"}])]
    for i, (sid, title, text, events) in enumerate(chats):
        d = home / "sessions" / sid
        d.mkdir(parents=True)
        stamp = f"{day}T0{i + 1}:00:00"
        (d / "meta.json").write_text(json.dumps({"id": sid, "title": title,
                                                 "dir": "/Volumes/Work/Harbour festival" if i != 1 else str(d / "work"), **({"chat": True} if i == 1 else {}), "created": stamp, "status": "idle", "turns": 1, "goal": text,
                                                 "last_request": text, "joined": True, **({"error": "The model server stopped answering"} if i == 2 else {})}))
        (d / "events.jsonl").write_text("".join(json.dumps({"ts": stamp, **e}) + "\n" for e in [{"type": "user", "text": text}, *events]))


async def pictures(code, out, tag) -> list[dict]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="luma-shots-") as t:
        home = Path(t).resolve() / "data"
        home.mkdir()
        demo_home(home)
        token = secrets.token_hex(16)
        (home / "api.token").write_text(token)
        async with started(code, home) as env:
            rc, text = await run([config.PYTHON, Path(__file__).with_name("photograph.py"), out, tag], code, [code, home, out], {**env, "SHOT_TOKEN": token}, 180)
    if rc == -15:
        raise asyncio.CancelledError
    if rc:
        raise RuntimeError(f"the interface couldn't be photographed: {text[-600:]}")
    return [json.loads(x) for x in text.splitlines() if x.startswith('{"name"')]


def used(page_file: Path, out: Path) -> None:
    """Photograph a page the way it looks after a minute of use, on a desktop and on a phone: an empty list says nothing
    about its design. Fills the first text field a few times and ticks a few things; a page without either stays as it is."""
    from PIL import Image

    from .. import appcheck
    shots, tall = [], 1800
    with appcheck._open(page_file, page_file.parent, (1280, 900)) as (page, _):
        page.wait_for_timeout(600)
        box = page.locator("input[type=text]:visible, input:not([type]):visible").first
        for words in ("Read 10 pages", "Walk after lunch", "Call a friend", "Ten minutes of piano") if box.count() else ():
            with contextlib.suppress(Exception):
                box.fill(words, timeout=2000)
                page.keyboard.press("Enter")
                page.wait_for_timeout(250)
                if words not in page.inner_text("body"):
                    page.get_by_role("button", name=re.compile(r"\b(add|create|save)\b|^\+$", re.I)).first.click(timeout=2000)
                    page.wait_for_timeout(250)
        if box.count():
            ticks = page.locator("input[type=checkbox]:visible, [role=checkbox]:visible, button[aria-pressed]:visible").or_(
                page.get_by_role("button", name=re.compile(r"\b(tick|today|done|mark|check)", re.I)))
            for i in (0, 2):
                with contextlib.suppress(Exception):
                    ticks.nth(i).click(timeout=1500)
                    page.wait_for_timeout(200)
        page.mouse.move(2, 2)
        for width in (1280, 390):
            page.set_viewport_size({"width": width, "height": 900})
            page.evaluate("() => { document.activeElement?.blur(); scrollTo(0, 0) }")
            page.wait_for_timeout(500)
            high = min(tall, max(900, page.evaluate("document.documentElement.scrollHeight")))
            shots.append(Image.open(io.BytesIO(page.screenshot(full_page=True, clip={"x": 0, "y": 0, "width": width, "height": high}))).convert("RGB"))
    sheet = Image.new("RGB", (sum(s.width for s in shots) + 24, max(s.height for s in shots)), "#888")
    at = 0
    for s in shots:
        sheet.paste(s, (at, 0))
        at += s.width + 24
    sheet.save(out)
