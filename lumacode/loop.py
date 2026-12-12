"""Loop engine: give it a goal and some time, and it plans, builds, then improves (docs/DESIGN.md section 5).

    decide   Is there already a working version of what was asked? No: build it. Yes: improve it.
    plan     One session turns the request into plan.md: every ask, what's in it, and how to tell it's done.
    build    One long session builds the whole plan. The harness then uses the result, a critic lists what's
             broken or missing, and the builder fixes that. Nothing is judged against an empty folder.
    improve  One change at a time, each in a fresh session, kept (git commit) or undone (git reset).

Stop works at any moment, in every phase. State lives in <project>/.luma/loops/<id>/.
"""
from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import re
import signal
import subprocess
import time
import uuid
from pathlib import Path
from typing import Awaitable, Callable, Protocol

import aiohttp

LIVE = ("running", "paused", "stopping")
MAX_TRIES = 2          # attempts at one improvement before it's dropped
BUILD_ROUNDS = 4       # the first build plus up to three rounds of fixing what's broken or missing
RESUME_GAP = 600       # a daemon that's back within 10 minutes carries on; after that the loop waits for the user
MIN_MINUTES, MAX_MINUTES = 5, 24 * 60
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_IDENT = ["-c", "user.name=LumaCode", "-c", "user.email=luma@localhost"]
_SKIP_DIRS = {"node_modules", "attachments", "build", "dist", "__pycache__", "venv"}
_CODE = {".html", ".css", ".js", ".ts", ".jsx", ".tsx", ".py", ".swift", ".go", ".rs", ".java", ".c", ".cpp", ".h",
         ".rb", ".sh", ".sql", ".vue", ".svelte", ".json", ".toml", ".md"}


class Stopped(Exception):
    """The user pressed Stop."""


class OutOfTime(Exception):
    """The loop's time is up."""


class Budget(Exception):
    """One step used up its own allowance; the loop goes on."""


def json_safe(o):
    """Strip raw control characters (keep tab/newline) and non-finite floats so any strict JSON parser accepts it."""
    if isinstance(o, str):
        return _CTRL.sub("", o)
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {str(k): json_safe(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [json_safe(v) for v in o]
    if o is None or isinstance(o, (bool, int)):
        return o
    return str(o)


def dumps_strict(o) -> str:
    return json.dumps(json_safe(o), ensure_ascii=True, allow_nan=False)


# ---- git --------------------------------------------------------------------
def git(root: str, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=120, errors="replace")
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def git_prepare(root: str) -> str:
    """Make root a git repo with a clean tree (excluding .luma/); return HEAD."""
    if not (Path(root) / ".git").exists():
        git(root, "init", "-q")
    exc = Path(root) / ".git" / "info" / "exclude"
    exc.parent.mkdir(parents=True, exist_ok=True)
    if ".luma/" not in (exc.read_text() if exc.exists() else ""):
        with open(exc, "a") as f:
            f.write("\n.luma/\n")
    if not git(root, "rev-parse", "--verify", "HEAD", check=False):
        git_commit(root, "luma: initial snapshot")
    elif git(root, "status", "--porcelain"):
        git_commit(root, "luma: your changes before the loop")
    return git(root, "rev-parse", "HEAD")


def git_commit(root: str, msg: str) -> str:
    git(root, "add", "-A")
    git(root, *_IDENT, "commit", "-q", "--allow-empty", "-m", msg)
    return git(root, "rev-parse", "HEAD")


def git_revert(root: str, commit: str) -> None:
    git(root, "reset", "-q", "--hard", commit)
    git(root, "clean", "-fdq", "-e", ".luma")


def git_changes(root: str, cap: int = 14000) -> str:
    """Everything that differs from HEAD, new files included (a plain `git diff` leaves those out)."""
    git(root, "add", "-A")
    stat = git(root, "diff", "--cached", "--stat", "HEAD", check=False)
    if not stat:
        return ""
    text = stat[-1500:] + "\n\n" + git(root, "diff", "--cached", "-U2", "HEAD", check=False)
    return text if len(text) <= cap else text[:cap] + "\n[diff cut here]"


# ---- reading the project ----------------------------------------------------
def project_files(root: str) -> list[Path]:
    """The project's own source files, newest first."""
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if not d.startswith(".") and d not in _SKIP_DIRS]
        out += [Path(dp) / f for f in fns if not f.startswith(".") and Path(f).suffix.lower() in _CODE]
        if len(out) > 2000:
            break
    return sorted(out, key=lambda p: -p.stat().st_mtime)


def main_html(root: str, named: str | None = None) -> Path | None:
    if named and (Path(root) / named).is_file() and named.lower().endswith((".html", ".htm")):
        return Path(root) / named
    pages = [p for p in project_files(root) if p.suffix.lower() == ".html"]
    return next((p for p in pages if p.name == "index.html"), pages[0] if pages else None)


def source_text(root: str, main: Path | None, cap: int = 100_000) -> str:
    """The code a critic reads: the main page first, then the rest, newest first, up to cap characters."""
    files = project_files(root)
    if main and main in files:
        files.remove(main)
        files.insert(0, main)
    out, left = [], cap
    for p in files:
        if left <= 0:
            break
        try:
            # the starter kit is the harness's own tested code; a critic only needs to know it's there
            t = re.sub(r"/\* =+ KIT:.*?=+ END OF KIT =+ \*/", "/* the game kit (K.*) is here, tested and not up for review */",
                       p.read_text(errors="replace"), flags=re.S)[:left]
        except OSError:
            continue
        left -= len(t)
        out.append(f"=== {p.relative_to(root)} ===\n{t}")
    return "\n\n".join(out)


def section(md: str, name: str) -> str:
    """Body of the first heading that starts with name."""
    m = re.search(rf"^#+\s*{re.escape(name)}[^\n]*\n(.*?)(?=^#+\s|\Z)", md or "", re.M | re.S | re.I)
    return m.group(1).strip() if m else ""


def bullets(text: str, limit: int = 15) -> list[str]:
    """List items (-, * or 1.) with bold marks and checkboxes removed."""
    out = [re.sub(r"\*\*|__|^\[[ x]\]\s*", "", m.group(1)).strip()
           for m in re.finditer(r"^\s{0,3}(?:[-*]|\d+[.)])\s+(.+)$", text or "", re.M)]
    return [x for x in out if x][:limit]


def short_title(goal: str) -> str:
    words = re.sub(r"\s+", " ", goal).strip().split(" ")
    return " ".join(words[:7]).rstrip(".,:;") + ("…" if len(words) > 7 else "")


def parse_json(text: str) -> dict:
    """The JSON object in a model reply, with or without a code fence or words around it."""
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j <= i:
        raise ValueError(f"no JSON in reply: {text[:80]}")
    r = json.loads(text[i:j + 1], strict=False)
    if not isinstance(r, dict):
        raise ValueError("reply is not an object")
    return r


async def low_battery() -> bool:
    """On battery with 20% or less left. Starting a loop on battery is the user's call; draining the Mac isn't."""
    try:
        p = await asyncio.create_subprocess_exec("pmset", "-g", "batt", stdout=asyncio.subprocess.PIPE)
        out = (await p.communicate())[0].decode()
        m = re.search(r"(\d+)%", out)
        return "Battery Power" in out and bool(m) and int(m.group(1)) <= 20
    except Exception:
        return False


# ---- the model as critic ----------------------------------------------------
async def ask(prompt: str, images: list[str] = (), max_tokens: int = 6000, model: str | None = None) -> str:
    """One direct question to the local model, with pictures."""
    from .gateway import UPSTREAM
    from .vision import MODEL
    content = [{"type": "text", "text": prompt}]
    for p in images:
        kind = "png" if p.endswith(".png") else "jpeg"
        data = base64.b64encode(await asyncio.to_thread(Path(p).read_bytes)).decode()
        content.append({"type": "image_url", "image_url": {"url": f"data:image/{kind};base64,{data}"}})
    body = {"model": model or MODEL, "stream": False, "max_tokens": max_tokens, "reasoning_effort": "low",
            "messages": [{"role": "user", "content": content}]}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as s:
        async with s.post(UPSTREAM.rstrip("/") + "/chat/completions", json=body) as r:
            data = await r.json(content_type=None)
    return (data["choices"][0]["message"].get("content") or "").strip()


CRITIC = """You asked for this and are now trying what you got.

YOUR REQUEST
{goal}

WHAT "DONE" MEANS (from the plan)
{done}

WHAT HAPPENED WHEN IT WAS USED
{used}

{tried}THE CODE
{code}

{pictures}Say what stands between this and something you'd proudly show a friend. Biggest effect first:
1. "broken": it fails, or a feature is in the code but can't work or never turns up.
2. "missing": you asked for it, or "done" includes it, and it isn't there or is too thin to notice.
3. "better": the change that would most lift how it looks, sounds, feels or works.
Each item is one complete change a person using it would notice, never a code chore. Back each with what you saw in the pictures, the test or the code; if you can't, leave it out. An empty list is a fine answer when it's all there and good.
Answer with JSON only, at most 6 items:
{{"items": [{{"kind": "broken", "text": "what to do, under 30 words", "evidence": "what shows it, under 20 words"}}]}}"""

COMPARE = """A project was changed. Decide whether to keep the change.

THE PROJECT: {goal}
THE CHANGE THAT WAS ASKED FOR: {item}
WHAT THE BUILDER SAYS: {said}
TEST BEFORE: {before}
TEST AFTER: {after}

THE CODE CHANGE
{diff}

{pictures}Answer two questions.
1. "done": does the code change really do what was asked, so that a person using it would get it?
2. "worse": did something that worked or looked right get worse? Only count damage you can point to. Many good changes don't show in a picture, and that isn't damage.
Answer with JSON only: {{"done": true, "worse": null, "why": "one plain sentence"}}. If something got worse, put what it was in "worse"."""


async def critic(goal: str, done: str, used: str, code: str, sheet: str | None, tried: list[str],
                 model: str | None = None) -> list[dict]:
    """What's broken, missing or worth improving, biggest effect first."""
    text = CRITIC.format(goal=goal, done=done or "(no checklist)", used=used, code=code,
                         tried=("ALREADY DONE OR TRIED (don't repeat)\n" + "\n".join(f"- {t}" for t in tried[-25:]) + "\n\n") if tried else "",
                         pictures="The picture shows it in use, in order of time.\n" if sheet else "")
    items = parse_json(await ask(text, [sheet] if sheet else [], model=model)).get("items") or []
    out = []
    for x in items[:6]:
        if isinstance(x, dict) and str(x.get("text") or "").strip():
            kind = str(x.get("kind") or "better").lower()
            out.append({"kind": kind if kind in ("broken", "missing", "better") else "better",
                        "text": str(x["text"]).strip()[:300], "why": str(x.get("evidence") or "").strip()[:200]})
    return out


async def compare(goal: str, item: str, said: str, before: dict, after: dict, diff: str,
                  model: str | None = None) -> dict:
    """{done, worse, why} for one change. before and after are verify() results."""
    sheets = [v["sheet"] for v in (before, after) if v.get("sheet")]
    text = COMPARE.format(goal=goal[:1500], item=item, said=said[:500], before=used_text(before), after=used_text(after),
                          diff=diff, pictures="The first picture is before the change, the second is after. They were taken at random moments "
                          "of use, so ignore what happens to be on screen.\n" if len(sheets) == 2 else "")
    r = parse_json(await ask(text, sheets if len(sheets) == 2 else [], 3000, model))
    worse = r.get("worse")
    worse = str(worse).strip() if worse and str(worse).strip().lower() not in ("null", "none", "no", "false", "nothing") else ""
    return {"done": bool(r.get("done")), "worse": worse[:200], "why": str(r.get("why") or "").strip()[:240]}


async def splash_choice(url: str, model: str, question: str, state: dict, options: dict[str, str]) -> dict[str, float]:
    """Zero-decode pick between options through Splash /v1/judgments: {option: probability}."""
    body = {"model": model, "id": f"loop-{uuid.uuid4().hex[:8]}", "question": question, "state": state,
            "options": [{"id": k, "description": v} for k, v in options.items()]}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as s:
        async with s.post(url, json=body) as r:
            data = await r.json(content_type=None)
    if "probabilities" not in data:
        raise RuntimeError(json.dumps(data)[:300])
    return {k: float(p) for k, p in zip(data["option_ids"], data["probabilities"])}


def used_text(v: dict) -> str:
    """verify() in words, for prompts."""
    f = v.get("facts") or {}
    bits = [v.get("how") or "", *(v.get("problems") or ["No problems found."])]
    if f.get("canvas_page"):
        bits.append(f"Canvas fills {round((f.get('canvas_share') or 0) * 100)}% of the window; {f.get('fps')} frames a second.")
    return " ".join(b for b in bits if b)


# ---- prompts for the working sessions ---------------------------------------
PLAN_NEW = """[Harness] Plan only, nothing is built in this step. The user asked for:

<request>
{goal}
</request>

You'll build this from nothing in the next step, in one go. Think it through first, then write {rel}/plan.md. The request sets the ambition: words like "superb", "many" or "addictive" are requirements, so turn each into things a person can see, hear or count. Plan the version that would make the user say "wow", not the smallest one that fits the words.

Use exactly these sections:
# <its name, 1 to 4 words>
## What was asked
Every ask in the request on its own line, the implied ones too, each with what it means here.
## The screen
One decision for what it runs on and how it uses the space. Unless the request says otherwise: a desktop window filled edge to edge, that refits when it's resized, with touch also working.
## How it goes
What a person does and sees in the first 10 seconds, the first minute, and after five minutes.
## What's in it
The full inventory, named, with numbers: each feature, kind, level, screen, setting or content item, and what makes each one different from the others.
## Look, sound and feel
Colours as hex values, shapes, background, motion, effects, type, sounds.
## How it's built
Files, the main objects and data tables, and the order things happen in.
## Build order
4 to 8 steps that together cover everything above; it runs after each one.
## Done means
8 to 12 checks, each something a person can see or count while using it. Cover every ask.

Finish with one line: DONE: planned."""

PLAN_CHECK = """[Harness] Check the plan against the request before anyone builds from it. Read the request again, word by word. For each ask, find where the plan covers it with named things and numbers. Fix what's missing, vague ("various effects") or timid, and make sure nothing in it works against something else. Save the better {rel}/plan.md. Finish with one line: DONE: checked."""

PLAN_EXISTING = """[Harness] Plan only, change nothing in the project in this step. It already has a version of this. The user asked for:

<request>
{goal}
</request>

Read the project. Here is what happened when the harness used it: {used}

Then write {rel}/plan.md with exactly these sections:
# <its name, 1 to 4 words>
## What was asked
Every ask in the request on its own line, the implied ones too, each with how far the project meets it today.
## What to change
5 to 10 items, one per line starting "- ", biggest effect first. Each is one complete change a person using it would notice, with enough detail to build it, never a code chore.
## Done means
6 to 12 checks, each something a person can see or count while using it.

Finish with one line: DONE: planned."""

BUILD = """[Harness] Build the first full version. The user asked for:

<request>
{goal}
</request>

The plan is in {rel}/plan.md. Read it, then build everything in it, in its build order. This is the real thing, not a prototype: everything in "What's in it" goes in now, because later steps only polish.
{found}- Write a long file in parts: a working skeleton first, then one section per edit.
- Use it yourself after each big step ({howto}) and fix what it reports before going on.
- When all of it is in, go through "Done means" line by line and fix what fails.
You have about {minutes} minutes. Finish with one line: DONE: <what it does now>."""

FIX = """[Harness] The first version isn't finished. The user asked for:

<request>
{goal}
</request>

The plan is in {rel}/plan.md. The harness used what you built. This is what's wrong, worst first:
{gaps}

Fix all of it, the cause and not the symptom. Keep everything that already works. Check with {howto}. Finish with one line: DONE: <what changed>."""

IMPROVE = """[Harness] Make one improvement to this project. What the user wants from it:

<request>
{goal}
</request>

THE CHANGE: {item}
{why}{tried}
Do this one change completely, so a person using it notices it. Read the code it touches first, keep everything that already works, and don't start other changes. "Done means" in {rel}/plan.md says what the whole thing should be.
Check with {howto}. Finish with one line: DONE: <what changed, in plain words> or BLOCKED: <why>."""

REPAIR = """[Harness] The harness used it after your change and found this:
{gaps}
Fix it without dropping the change. Finish with one line: DONE: <what changed>."""


class Runner(Protocol):
    async def run(self, job: dict, progress: Callable[[int, str | None], None]) -> dict:
        """Run one session turn. job: {prompt, goal, step, kind, dir, model, effort, resume}. resume carries on in the
        previous job's session. Call progress(calls_so_far, what_it_is_doing) on every session event.
        Return {reply, session}. Cancelling it must stop the session."""

    async def close(self) -> None: ...


class Loop:
    def __init__(self, dir: str, runner: Runner, *, id: str | None = None, goal: str = "", minutes: float = 60,
                 kind: str = "build", check: str | None = None, main: str | None = None, mode: str = "auto",
                 model: str | None = None, effort: str | None = None,
                 choose: Callable[[str, dict, dict], Awaitable[dict]] | None = None,
                 power: Callable[[], Awaitable[bool]] = low_battery,
                 verify_fn: Callable[[str], dict] | None = None,
                 critic_fn: Callable[..., Awaitable[list]] | None = critic,
                 compare_fn: Callable[..., Awaitable[dict]] | None = compare,
                 idle_seconds: float = 420, power_interval: float = 60, tick: float = 1.0, play_seconds: float = 20):
        self.root = os.path.realpath(dir)
        self.runner, self.choose, self.power = runner, choose, power
        self.verify_fn, self.critic_fn, self.compare_fn = verify_fn, critic_fn, compare_fn
        self.idle_seconds, self.power_interval, self.tick, self.play_seconds = idle_seconds, power_interval, tick, play_seconds
        self.id = id or time.strftime("%m%d-%H%M") + "-" + uuid.uuid4().hex[:4]
        self.folder = Path(self.root) / ".luma" / "loops" / self.id
        self.rel = f".luma/loops/{self.id}"
        self._stopping = False
        self._task: asyncio.Task | None = None
        self.live: list[dict] = []  # what the current step is doing, for the board; not saved
        sp = self.folder / "state.json"
        if sp.exists():
            self.state = json.loads(sp.read_text())
        else:
            self.folder.mkdir(parents=True, exist_ok=True)
            t = time.time()
            self.state = {"id": self.id, "dir": self.root, "goal": goal, "title": short_title(goal), "minutes": minutes,
                          "kind": kind, "check": check, "main": main, "model": model, "effort": effort,
                          "mode": mode, "mode_why": "", "phase": "decide", "status": "running", "now": None,
                          "iteration": 0, "round": 0, "best": None, "backlog": [],
                          "counts": {"kept": 0, "reverted": 0, "failed": 0}, "started": t, "deadline": t + minutes * 60,
                          "beat": t, "last": None}
            self.save()

    # -- persistence
    def save(self) -> None:
        tmp = self.folder / "state.json.tmp"
        tmp.write_text(json.dumps(json_safe(self.state), indent=1))
        tmp.replace(self.folder / "state.json")

    def journal(self, rec: dict) -> None:
        with open(self.folder / "journal.jsonl", "a") as f:
            f.write(json.dumps(json_safe(rec)) + "\n")

    def records(self) -> list[dict]:
        jp, out = self.folder / "journal.jsonl", []
        for x in (jp.read_text().splitlines() if jp.exists() else []):
            try:
                out.append(json.loads(x))
            except ValueError:
                pass
        return out

    def plan(self) -> str:
        p = self.folder / "plan.md"
        # models sometimes write their closing line into the file as well
        return re.sub(r"\n+\s*DONE:[^\n]*\s*$", "\n", p.read_text(errors="replace")) if p.exists() else ""

    @property
    def active(self) -> bool:
        return self.state["status"] in LIVE

    # -- control
    def stop(self) -> None:
        """Stop now: whatever is running is cancelled, not waited for."""
        if not self.active:
            return
        self._stopping = True
        self.state["status"] = "stopping"
        self.save()
        if self._task and not self._task.done():
            self._task.cancel()

    def prolong(self, minutes: float | None = None) -> None:
        """Get a loop that isn't running ready to run again: with the time it had left, or with `minutes` more."""
        s, t = self.state, time.time()
        left = s.pop("left", 0) or 0
        add = minutes * 60 if minutes else (left if left > 60 else s.get("minutes", 60) * 60)
        s.update(status="running", deadline=t + add, beat=t, ended=None, error=None)
        s.pop("why_done", None)
        if s.get("phase") == "build" and not project_files(self.root):
            s["round"] = 0
        self._stopping = False
        self.save()

    def _say(self, calls: int, what: str | None) -> None:
        if what and (not self.live or self.live[-1]["text"] != what):
            self.live = (self.live + [{"t": time.time(), "text": what}])[-8:]

    async def guard(self, coro, limit: float | None = None, watch: Callable[[], str | None] | None = None):
        """Await one piece of work. Stop, the time limit or watch() cancels it at once, whatever it is."""
        if self._stopping:
            coro.close() if asyncio.iscoroutine(coro) else None
            raise Stopped
        task = self._task = asyncio.ensure_future(coro)
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=self.tick)
                t = time.time()
                if t - self.state["beat"] > 15:
                    self.state["beat"] = t
                    self.save()
                if self._stopping:
                    raise Stopped
                if not task.done():
                    if limit and t >= limit:
                        raise OutOfTime
                    if watch and (why := watch()):
                        raise Budget(why)
            return task.result()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.wait({task}, timeout=12)
            if task.done() and not task.cancelled():
                task.exception()  # mark as seen

    async def session(self, prompt: str, *, seconds: float, calls: int, limit: float, resume: bool = False) -> dict:
        """One working session (or one more turn of the last one). Returns {reply, calls, seconds, session, failed?}."""
        st = {"calls": 0, "last": time.monotonic()}
        t0 = time.monotonic()

        def progress(n: int, what: str | None = None, session: str | None = None) -> None:
            st["calls"], st["last"] = n, time.monotonic()
            self._say(n, what)
            if session and self.state.get("now"):
                self.state["now"]["session"] = self.state["session"] = session

        def watch() -> str | None:
            t = time.monotonic()
            if st["calls"] > calls:
                return f"used its {calls} steps without finishing"
            if t - t0 > seconds:
                return f"used its {max(1, round(seconds / 60))} minutes without finishing"
            if t - st["last"] > self.idle_seconds:
                return f"went silent for {round(self.idle_seconds / 60)} minutes"
            return None
        s = self.state
        job = {"prompt": prompt, "goal": s["goal"], "step": (s.get("now") or {}).get("title", ""), "kind": s["kind"],
               "dir": self.root, "model": s.get("model"), "effort": s.get("effort"), "resume": resume, "loop": self.id}
        try:
            res = dict(await self.guard(self.runner.run(job, progress), limit, watch))
        except (Stopped, OutOfTime):
            raise
        except Budget as e:
            res = {"reply": "", "failed": str(e)}
        except Exception as e:
            res = {"reply": "", "failed": f"the session broke: {str(e)[:200]}"}
        res.setdefault("calls", st["calls"])
        res["seconds"] = round(time.monotonic() - t0, 1)
        if res.get("session") and s.get("now"):
            s["now"]["session"] = s["session"] = res["session"]
        return res

    def begin(self, phase: str, title: str, done: str = "") -> None:
        """Start a step. title is what it's doing now; done is what the list says once it's over."""
        self.live = []
        self.state["now"] = {"phase": phase, "title": title, "done": done or title, "started": time.time()}
        self.save()

    def end(self, outcome: str, reason: str = "", **extra) -> None:
        """Close the current step: one line in the journal, which is what the board shows."""
        now = self.state.get("now") or {}
        self.journal({"n": len(self.records()) + 1, "phase": now.get("phase"), "item": now.get("done"), "outcome": outcome,
                      "reason": reason, "seconds": round(time.time() - now.get("started", time.time())),
                      "session": now.get("session"), "at": time.time(), **extra})
        self.state["now"] = None
        self.save()

    # -- looking at the result
    def howto(self) -> str:
        if self.state.get("check"):
            return f"`{self.state['check']}`"
        page = main_html(self.root, self.state.get("main"))
        from . import crafts
        if "game" in crafts.detect(self.state["goal"]):
            return 'app_check with "play": 20'
        if page or "webapp" in crafts.detect(self.state["goal"]):
            return "app_check with the clicks of the main flow"
        return "the project's tests or build, or by running it"

    async def _command(self, cmd: str) -> dict:
        p = await asyncio.create_subprocess_shell(cmd, cwd=self.root, stdout=asyncio.subprocess.PIPE,
                                                  stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        try:
            out, _ = await asyncio.wait_for(p.communicate(), 300)
            return {"ok": p.returncode == 0, "tail": out.decode(errors="replace")[-600:].strip()}
        except asyncio.TimeoutError:
            return {"ok": False, "tail": "still running after 5 minutes"}
        finally:
            if p.returncode is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass

    async def verify(self, tag: str) -> dict:
        """Use the project: run the user's check, and open and play the main page if there is one.
        ok is False only when it's really broken. Returns {ok, how, problems, facts, sheet}."""
        if self.verify_fn:
            v = await asyncio.to_thread(self.verify_fn, self.root)
            return {"problems": [], "facts": {}, "sheet": None, "how": "", **v}
        out = {"ok": True, "how": "", "problems": [], "facts": {}, "sheet": None}
        if self.state.get("check"):
            r = await self._command(self.state["check"])
            out["how"] = f"`{self.state['check']}` {'passes' if r['ok'] else 'fails'}."
            if not r["ok"]:
                out["ok"] = False
                out["problems"].append(f"`{self.state['check']}` fails: {r['tail']}")
        page = main_html(self.root, self.state.get("main"))
        if page:
            from . import appcheck
            try:
                r = await asyncio.to_thread(appcheck.play, str(page), self.root, self.play_seconds, self.folder / "shots", tag)
                out["ok"] = out["ok"] and r["ok"]
                out["problems"] += r["problems"]
                out["facts"], out["sheet"] = r["facts"], r["sheet"]
                out["how"] += f" Opened and used {page.name} for {r['facts']['seconds']} s."
            except Exception as e:
                out["ok"] = False
                out["problems"].append(f"{page.name} can't be opened: {str(e).splitlines()[0][:200] if str(e) else type(e).__name__}")
        return out

    def seen(self, v: dict) -> None:
        """Remember the latest accepted state for the board."""
        page = main_html(self.root, self.state.get("main"))
        self.state["last"] = {"ok": v["ok"], "problems": v["problems"], "facts": v["facts"],
                              "shot": Path(v["sheet"]).name if v.get("sheet") else None,
                              "sheet": v.get("sheet"), "page": str(page.relative_to(self.root)) if page else None}
        self.save()

    async def review(self, v: dict, limit: float) -> list[dict]:
        """Ask the critic what's broken, missing or worth improving. No critic, no findings."""
        if not self.critic_fn:
            return []
        self._say(0, "Reviewing it against the request")
        s = self.state
        tried = [b["text"] for b in s["backlog"] if b["status"] != "open"]
        code = await asyncio.to_thread(source_text, self.root, main_html(self.root, s.get("main")))
        for attempt in range(2):
            try:
                return await self.guard(self.critic_fn(s["goal"], section(self.plan(), "Done means"), used_text(v), code,
                                                       v.get("sheet"), tried, s.get("model")), limit)
            except (Stopped, OutOfTime):
                raise
            except Exception as e:
                s["note"] = f"review failed: {str(e)[:150]}"
        return []

    # -- phases
    async def decide(self) -> None:
        """Build from nothing, or improve what's there?"""
        s = self.state
        if s["mode"] not in ("build", "improve"):
            self.begin("decide", "Looking at the folder", "Looked at the folder")
            files = await asyncio.to_thread(project_files, self.root)
            code = [p for p in files if p.suffix.lower() not in (".md", ".json")]
            if not code:
                s["mode"], s["mode_why"] = "build", "The folder has no project yet, so it builds one."
            else:
                page = main_html(self.root, s.get("main"))
                p = None
                if self.choose:
                    look = (page or code[0]).read_text(errors="replace")[:1500]
                    try:
                        r = await self.guard(self.choose(
                            "Does this folder already hold a working version of what the request asks for?",
                            {"request": s["goal"][:2000], "files": [str(f.relative_to(self.root)) for f in files[:40]],
                             "start_of_main_file": look},
                            {"improve": "Yes: a version of it is here, so the work is to improve or extend it.",
                             "build": "No: it's something else or barely started, so it has to be built first."}))
                        p = r.get("improve")
                    except (Stopped, OutOfTime):
                        raise
                    except Exception:
                        p = None
                s["mode"] = "improve" if p is None or p >= 0.5 else "build"
                name = (page or code[0]).relative_to(self.root)
                s["mode_why"] = (f"{name} is already here, so it improves that." if s["mode"] == "improve"
                                 else "What's in the folder isn't what you asked for, so it builds that first.")
            self.end("done", s["mode_why"])
        s["phase"] = "plan"
        self.save()

    async def make_plan(self, limit: float) -> None:
        s = self.state
        new = s["mode"] == "build"
        self.begin("plan", *(("Planning it", "Planned it") if new else ("Studying what's there and planning", "Studied it and planned the changes")))
        secs = max(240, min(900, s["minutes"] * 60 * 0.3))
        used = ""
        if not new:
            v = await self.guard(self.verify("before"), limit)
            self.seen(v)
            used = used_text(v)
        ask_ = (PLAN_NEW if new else PLAN_EXISTING).format(goal=s["goal"] + self.attached(), rel=self.rel, used=used)
        res = await self.session(ask_, seconds=secs, calls=40, limit=limit)
        if new and self.plan() and not res.get("failed"):
            res = await self.session(PLAN_CHECK.format(rel=self.rel), seconds=secs, calls=20, limit=limit, resume=True)
        if not self.plan().strip():  # carry on without one rather than stall: the request itself is the plan
            (self.folder / "plan.md").write_text(f"# {s['title']}\n\n## What was asked\n{s['goal']}\n")
        plan = self.plan()
        git_revert(self.root, s["best"])  # planning must not change the project
        m = re.match(r"\s*#\s+(.+)", plan)
        if m and 2 < len(m.group(1).strip()) <= 60:
            s["title"] = re.sub(r"[*_`]", "", m.group(1)).strip()
        if not new:
            self.add_items([{"text": t, "kind": "better"} for t in bullets(section(plan, "What to change"), 10)])
        s["phase"] = "build" if new else "improve"
        checks = len(bullets(section(plan, "Done means")))
        self.end("done", f"{checks} checks for what done means." if checks else (res.get("failed") or "Plan written."))

    async def build(self, limit: float) -> None:
        """Build the whole plan, then fix what's broken or missing. Work is never thrown away here: if a round
        leaves it broken, the last version that worked comes back at the end."""
        s = self.state
        gaps: list[dict] = s.get("gaps") or []
        rest: list[dict] = []
        while s["round"] < BUILD_ROUNDS:
            n = s["round"] + 1
            left = limit - time.time()
            self.begin("build", *(("Building the first version", "Built the first version") if n == 1 else ("Finishing the first version", "Finished the first version")))
            fields = dict(goal=s["goal"] + self.attached(), rel=self.rel, howto=self.howto(), minutes=max(3, round(min(left, 3000) / 60)))
            if n == 1 or not project_files(self.root):
                found = "- Files from an interrupted attempt are in the folder; read them and carry on from there.\n" if project_files(self.root) else ""
                prompt = BUILD.format(found=found, **fields)
            else:
                prompt = FIX.format(gaps="\n".join(f"{i}. {g['text']}" + (f" ({g['why']})" if g.get("why") else "") for i, g in enumerate(gaps, 1)), **fields)
            res = await self.session(prompt, seconds=min(3000, left), calls=200, limit=limit)
            s["best"] = git_commit(self.root, f"luma: first version, round {n}")
            s["round"] = n
            if not project_files(self.root):
                gaps = [{"text": "No files were written. Build it now."}]
                self.end("failed", res.get("failed") or "It wrote no files.")
                continue
            self._say(0, "Using it to see what works")
            v = await self.guard(self.verify(f"build{n}"), limit)
            found = await self.review(v, limit)
            hard = [{"text": p} for p in v["problems"]]
            gaps = hard + [g for g in found if g["kind"] in ("broken", "missing")]
            if v["ok"]:
                s["works"] = s["best"]
            if v["ok"] or not s.get("works"):
                self.seen(v)
            s["gaps"] = gaps
            rest = [g for g in found if g["kind"] == "better"]
            self.end("done" if v["ok"] else "broken",
                     said(res) if not gaps else f"{said(res)} Still to fix: {gaps[0]['text']}" + (f" (and {len(gaps) - 1} more)" if len(gaps) > 1 else ""),
                     shot=Path(v["sheet"]).name if v.get("sheet") else None)
            late = time.time() >= s["deadline"]
            if not gaps or (v["ok"] and (late or not hard and n >= 3)):
                break
        if not project_files(self.root):
            raise RuntimeError("The model wrote no files in 4 tries, so there was nothing to improve.")
        if s.get("works") and s["works"] != s["best"]:
            git_revert(self.root, s["works"])
            s["best"] = git_commit(self.root, "luma: back to the last version that works")
        self.add_items(gaps + rest)
        s["gaps"], s["phase"] = [], "improve"
        self.save()

    def add_items(self, items: list[dict]) -> int:
        bl = self.state["backlog"]
        have = {b["text"].lower() for b in bl}
        new = [x for x in items if x["text"].lower() not in have]
        for x in new:
            bl.append({"id": len(bl) + 1, "text": x["text"], "why": x.get("why", ""), "kind": x.get("kind", "better"),
                       "tries": 0, "status": "open", "reasons": []})
        self.save()
        return len(new)

    def pick(self) -> dict | None:
        rank = {"broken": 0, "missing": 1, "better": 2}
        todo = [b for b in self.state["backlog"] if b["status"] == "open"]
        return min(todo, key=lambda b: (rank.get(b.get("kind"), 2), b["id"])) if todo else None

    async def improve(self) -> None:
        s = self.state
        dry = 0
        slot = max(90, min(240, s["minutes"] * 60 * 0.12))  # too little time left to finish anything: stop cleanly
        while s["deadline"] - time.time() > slot:
            await self.wait_power()
            item = self.pick()
            if item:
                dry = 0
                await self.iteration(item)
                continue
            self.begin("review", "Looking for what to improve next")
            v = await self.guard(self.verify("review"), s["deadline"])
            n = self.add_items([{"text": p, "kind": "broken"} for p in v["problems"]] + await self.review(v, s["deadline"]))
            self.seen(v)
            s["now"] = None
            dry = 0 if n else dry + 1
            if dry >= 2:
                s["why_done"] = "Two reviews in a row found nothing left worth changing."
                break

    async def iteration(self, item: dict) -> None:
        """One improvement: do it, use the result, keep it or undo it."""
        s = self.state
        s["iteration"] += 1
        n, limit = s["iteration"], s["deadline"]
        self.begin("improve", item["text"])
        item["status"] = "active"
        before = s.get("last") or await self.guard(self.verify("before"), limit)
        before = {"how": "", **before}
        tried = "".join(f"An earlier attempt was undone: {r}\n" for r in item["reasons"])
        why = f"Why: {item['why']}\n" if item.get("why") else ""
        try:
            res = await self.session(IMPROVE.format(goal=s["goal"], item=item["text"], why=why, tried=tried, rel=self.rel, howto=self.howto()),
                                     seconds=1200, calls=60, limit=limit)
            reason, v = res.get("failed"), None
            blocked = re.search(r"^\s*BLOCKED:\s*(.+)$", res.get("reply") or "", re.M)
            diff = await asyncio.to_thread(git_changes, self.root)
            if not reason and blocked:
                reason = blocked.group(1)[:200]
            if not reason and not diff:
                reason = "it changed nothing"
            if not reason:
                self._say(0, "Using it to see what works")
                v = await self.guard(self.verify(f"step{n}"), limit)
                bad = regressions(before, v)
                if bad:
                    r2 = await self.session(REPAIR.format(gaps="\n".join(f"- {b}" for b in bad)), seconds=600, calls=30, limit=limit, resume=True)
                    if not r2.get("failed"):
                        res["reply"] = (res.get("reply") or "") + "\n" + (r2.get("reply") or "")
                    diff = await asyncio.to_thread(git_changes, self.root)
                    v = await self.guard(self.verify(f"step{n}"), limit)
                    bad = regressions(before, v)
                if bad:
                    reason = bad[0]
            kept = False
            note = said(res)
            if not reason:
                kept, why_not = True, ""
                if self.compare_fn:
                    self._say(0, "Deciding whether to keep it")
                    try:
                        c = await self.guard(self.compare_fn(s["goal"], item["text"], note, before, v, diff, s.get("model")), limit)
                        kept = c["done"] and not c["worse"]
                        why_not = c["worse"] or c["why"]
                    except (Stopped, OutOfTime):
                        raise
                    except Exception:
                        pass  # it passed every check; a critic that can't answer isn't a reason to throw it away
                reason = why_not
        except (Stopped, OutOfTime) as e:
            git_revert(self.root, s["best"])
            item["status"] = "open"
            self.end("stopped", "Stopped partway; this step was undone." if isinstance(e, Stopped) else "Time ran out partway; this step was undone.")
            raise
        if kept:
            s["best"] = git_commit(self.root, f"luma: {item['text'][:100]}")
            item.update(status="done", commit=s["best"][:10])
            s["counts"]["kept"] += 1
            self.seen(v)
            self.end("kept", note, shot=s["last"]["shot"], commit=s["best"][:10])
            return
        git_revert(self.root, s["best"])
        item["tries"] += 1
        item["reasons"].append(reason[:200])
        item["status"] = "dropped" if item["tries"] >= MAX_TRIES else "open"
        s["counts"]["reverted" if v else "failed"] += 1
        self.end("undone" if v else "failed", reason, again=item["status"] == "open")

    async def wait_power(self) -> None:
        s, t0 = self.state, None
        while await self.power():
            if t0 is None:
                t0, s["status"] = time.time(), "paused"
                s["note"] = "Battery at 20% or less. It carries on when the Mac is charging."
                self.save()
            await self.guard(asyncio.sleep(self.power_interval))
        if t0 is not None:
            s["deadline"] += time.time() - t0  # waiting doesn't use up the time you gave it
            s["status"], s["note"] = "running", None
            self.save()

    def attached(self) -> str:
        a = self.state.get("attached")
        return f"\n\n{a}" if a else ""

    async def run(self) -> dict:
        s = self.state
        caff = None
        try:
            caff = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
        try:
            if s["best"] and s["phase"] == "improve" and git(self.root, "status", "--porcelain"):
                # Back after an interruption: half a step may be lying around. Put it aside, don't delete it.
                git(self.root, *_IDENT, "stash", "push", "-q", "-u", "-m", f"luma: unfinished step of loop {self.id}", check=False)
            for b in s["backlog"]:
                if b["status"] == "active":
                    b["status"] = "open"
            if not s["best"]:
                s["best"] = await asyncio.to_thread(git_prepare, self.root)
            self.save()
            # The first version always gets finished, even if that takes longer than the time given.
            soft = s["deadline"] + max(300, min(1200, s["minutes"] * 60 * 0.5))
            await self.wait_power()
            if s["phase"] == "decide":
                await self.decide()
            if s["phase"] == "plan":
                await self.make_plan(soft if s["mode"] == "build" else s["deadline"])
            if s["phase"] == "build":
                await self.build(soft)
            if s["phase"] == "improve":
                await self.improve()
            s["status"] = "done"
        except Stopped:
            s["status"] = "stopped"
        except OutOfTime:
            s["status"] = "done"
        except asyncio.CancelledError:  # the daemon is going away; the loop didn't choose to end
            s["status"], s["left"] = "interrupted", max(0, s["deadline"] - time.time())
            raise
        except Exception as e:
            s["status"], s["error"] = "failed", str(e)[:300]
        finally:
            self._wrap_up()
            if caff:
                caff.terminate()
            try:
                await asyncio.wait_for(self.runner.close(), 12)
            except (Exception, asyncio.CancelledError):
                pass
        return s

    def _wrap_up(self) -> None:
        s = self.state
        if s["status"] == "interrupted":
            s["beat"] = time.time()
            self.save()
            return
        if s.get("now"):  # cut off outside an improvement: what was planned or built so far stays
            kept = s["phase"] == "build" and bool(project_files(self.root))
            if kept:
                try:
                    s["best"] = git_commit(self.root, "luma: first version, unfinished")
                except Exception:
                    pass
            how = {"stopped": "Stopped partway.", "done": "Time ran out partway.", "failed": s.get("error") or "It broke."}[s["status"]]
            self.end("stopped", how + (" What was built so far is in the folder." if kept else ""))
        s["ended"], s["left"] = time.time(), max(0, s["deadline"] - time.time()) if s["status"] == "stopped" else 0
        for b in s["backlog"]:
            if b["status"] == "active":
                b["status"] = "open"
        self.save()
        self.report()

    def headline(self) -> str:
        """One or two plain sentences: what came out of it."""
        s, recs = self.state, self.records()
        built = any(r["phase"] == "build" and r["outcome"] in ("done", "broken") for r in recs)
        kept = s["counts"]["kept"]
        bits = []
        if built:
            bits.append("Built the first version" + (f", then made {kept} improvement{'s' if kept != 1 else ''}." if kept else "."))
        elif kept:
            bits.append(f"Made {kept} improvement{'s' if kept != 1 else ''}.")
        else:
            bits.append("Nothing was changed." if s["status"] != "failed" else "It couldn't finish.")
        undone = s["counts"]["reverted"] + s["counts"]["failed"]
        if undone:
            bits.append(f"{undone} attempt{'s' if undone != 1 else ''} didn't work and {'were' if undone != 1 else 'was'} undone.")
        last = s.get("last") or {}
        if last.get("problems"):
            bits.append("Still wrong: " + last["problems"][0])
        if s.get("why_done"):
            bits.append(s["why_done"])
        if s.get("error"):
            bits.append(s["error"])
        return " ".join(bits)

    def report(self) -> None:
        s, recs = self.state, self.records()
        mins = round(((s.get("ended") or time.time()) - s["started"]) / 60)
        L = [f"# {s['title']}", "", self.headline(), "", f"{mins} min, given {round(s['minutes'])}. Folder: {self.root}", ""]
        kept = [r for r in recs if r["outcome"] == "kept"]
        undone = [r for r in recs if r["outcome"] in ("undone", "failed")]
        todo = [b["text"] for b in s["backlog"] if b["status"] == "open"]
        if kept:
            L += ["## Improved", *[f"- {r['item']}" for r in kept], ""]
        if undone:
            L += ["## Tried and undone", *[f"- {r['item']}: {r['reason']}" for r in undone], ""]
        if todo:
            L += ["## Next, if it runs again", *[f"- {t}" for t in todo], ""]
        (self.folder / "report.md").write_text("\n".join(L))

    def summary(self) -> dict:
        s = self.state
        return {k: s.get(k) for k in ("id", "dir", "goal", "title", "minutes", "mode", "phase", "kind", "status", "iteration", "counts",
                                      "started", "deadline", "ended", "left", "best")}

    def detail(self) -> dict:
        s = self.state
        out = {**s, "journal": self.records()[-60:], "live": self.live, "plan": self.plan()}
        if not self.active:
            out["headline"] = self.headline() if "phase" in s else ""
            rp = self.folder / "report.md"
            out["report"] = rp.read_text() if rp.exists() else ""
        return json_safe(out)


def said(res: dict) -> str:
    """The builder's own DONE line, or what went wrong."""
    m = re.findall(r"^\s*DONE:\s*(.+)$", res.get("reply") or "", re.M)
    if m:
        t = re.sub(r"(/[\w.~ -]+)+/(?=[\w-]+\.\w+)", "", m[-1].strip())  # file names, not full paths
        return t[0].upper() + t[1:300]
    return (res.get("failed") or "it ended without saying what it did").capitalize() + "."


def regressions(before: dict, after: dict) -> list[str]:
    """What the change broke, measured: never a matter of taste."""
    old = set(before.get("problems") or [])
    out = [p for p in after["problems"] if p not in old] if not after["ok"] else []
    a, b = before.get("facts") or {}, after.get("facts") or {}
    if (a.get("canvas_share") or 0) - (b.get("canvas_share") or 0) > 0.1 and a.get("canvas_share") and b:
        out.append(f"The canvas went from {round(a['canvas_share'] * 100)}% of the window to {round((b.get('canvas_share') or 0) * 100)}%.")
    if (a.get("fps") or 0) >= 45 and b.get("fps") and b["fps"] < 35:
        out.append(f"It slowed from {a['fps']} to {b['fps']} frames a second.")
    return out


class SessionRunner:
    """Runs a loop's steps on the daemon's own sessions: a fresh one per step, or one more turn of the last."""

    def __init__(self, daemon):
        self.d = daemon
        self.s = None

    async def run(self, job: dict, progress: Callable[[int, str | None], None]) -> dict:
        if not (job.get("resume") and self.s and self.s.acp and self.s.acp.alive):
            await self.close()
            s = self.s = self.d.create(job["dir"], "loop", job["kind"])
            # The goal, not the harness's wording around it, picks the craft guide and fills the focus card.
            s.meta.update(goal=job["goal"], loop=job.get("loop"), unattended=True)
            if job.get("model"):
                s.meta["model"] = job["model"]
            if job.get("effort"):
                s.meta["reasoning_effort"] = job["effort"]
        s = self.s
        s.meta["step"] = job.get("step") or ""
        s.save()
        chunks: list[str] = []

        def listen(kind: str, data: dict) -> None:
            u, what = data.get("update") or {}, None
            k = u.get("sessionUpdate")
            if k == "agent_message_chunk":
                c = u.get("content") or {}
                if c.get("type") == "text":
                    chunks.append(c.get("text", ""))
            elif k in ("tool_call", "tool_call_update") and u.get("status") not in ("completed", "failed"):
                if k == "tool_call":
                    chunks.append("\n")
                what = doing({**u, **s.tools.get(u.get("toolCallId"), {})})
            progress(getattr(s, "calls_this_turn", 0), what)

        progress(0, None, s.id)
        s.listeners.append(listen)
        s.busy = True
        try:
            await s._run_prompt(job["prompt"])
        except asyncio.CancelledError:
            if s.acp and s.acp_sid:
                try:
                    await s.acp.notify("session/cancel", {"sessionId": s.acp_sid})
                except Exception:
                    pass
            await self.close()
            raise
        finally:
            s.busy = False
            s.listeners.remove(listen)
        return {"reply": "".join(chunks), "calls": getattr(s, "calls_this_turn", 0), "session": s.id}

    async def close(self) -> None:
        s, self.s = self.s, None
        if s:
            try:
                await s.end_acp("loop step done")
            except Exception:
                pass
            s.meta["status"] = "ended"
            s.save()


def doing(u: dict) -> str:
    """A tool call as a short phrase for the board: "Editing index.html"."""
    raw = u.get("rawInput") or {}
    title = u.get("title") or ""
    path = raw.get("file_path") or raw.get("absolute_path") or raw.get("path") or next(
        (x.get("path") for x in u.get("locations") or [] if x.get("path")), "")
    name = Path(str(path)).name
    low = title.lower()
    if "app_check" in low:
        return f"Playing {name or 'it'}" if raw.get("play") else f"Testing {name or 'it'}"
    if "visual_review" in low:
        return f"Looking at {name or 'it'}"
    if "update_plan" in low:
        return "Updating its step list"
    verb = {"read": "Reading", "edit": "Editing", "search": "Searching", "execute": "Running", "fetch": "Reading"}.get(u.get("kind"))
    if verb == "Running":
        return "Running " + re.sub(r"\s+", " ", str(raw.get("command") or title))[:80]
    if verb and name:
        return f"{'Writing' if 'content' in raw and verb == 'Editing' else verb} {name}"
    if verb:  # its details arrive a moment later
        return {"Reading": "Reading a file", "Editing": "Writing", "Searching": "Searching the project"}.get(verb, verb)
    return re.sub(r"\s+", " ", title)[:80]
