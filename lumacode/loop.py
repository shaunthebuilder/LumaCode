"""Loop engine: multi-hour unattended improvement runs (docs/DESIGN.md section 5).

Each iteration is a fresh session working on ONE backlog item under a budget, then verify,
judge against the current best, and keep (git commit) or revert (git reset). Items failing
3 times are parked. State lives in <project>/.luma/loops/<id>/.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Awaitable, Callable, Protocol

import aiohttp

MAX_TRIES = 3
KEEP_P = 0.6
DEADLINE_GRACE = 60
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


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


async def vision_compare(a_png: str, b_png: str, rubric: str, goal: str) -> dict:
    """Ask the local vision model which screenshot (A = current best, B = candidate) is better. Temperature 0."""
    from .vision import MODEL, encode, TIMEOUT_S
    from .gateway import UPSTREAM
    imgs = await asyncio.to_thread(lambda: [encode(Path(a_png)), encode(Path(b_png))])
    text = (f"Two screenshots of the same project. Goal: {goal}\nRubric:\n{rubric[:2000]}\n"
            "Image A is the current best, image B is the candidate. Which is better against the rubric? "
            "Answer on the first line with only A or B, then one line with the reason.")
    body = {"model": MODEL, "stream": False, "temperature": 0, "max_tokens": 300, "reasoning_effort": "low",
            "messages": [{"role": "user", "content": [{"type": "text", "text": text}]
                          + [{"type": "image_url", "image_url": {"url": u}} for u in imgs]}]}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as s:
        async with s.post(UPSTREAM.rstrip("/") + "/chat/completions", json=body) as r:
            data = await r.json(content_type=None)
    reply = (data["choices"][0]["message"].get("content") or "").strip()
    m = re.match(r"\W*([AB])\b", reply)
    if not m:
        raise ValueError(f"no A/B answer: {reply[:80]}")
    rest = reply[m.end():].strip(" .:-\n")
    return {"choice": m.group(1), "reason": rest.split("\n")[0][:200]}


class Runner(Protocol):
    async def run(self, prompt: str, kind: str, dir: str, progress: Callable[[int], None]) -> dict:
        """Run one fresh session turn. Call progress(calls_so_far) on every session event.
        Return {reply, calls, seconds, session}. Cancellation must stop the session."""


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def git(root: str, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=120)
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
    ident = ["-c", "user.name=LumaCode", "-c", "user.email=luma@localhost"]
    if not git(root, "rev-parse", "--verify", "HEAD", check=False):
        git(root, "add", "-A")
        git(root, *ident, "commit", "-q", "--allow-empty", "-m", "luma: initial snapshot")
    if git(root, "status", "--porcelain"):
        git(root, "add", "-A")
        git(root, *ident, "commit", "-q", "-m", "luma: pre-loop snapshot")
    return git(root, "rev-parse", "HEAD")


def git_commit(root: str, msg: str) -> str:
    git(root, "add", "-A")
    git(root, "-c", "user.name=LumaCode", "-c", "user.email=luma@localhost", "commit", "-q", "--allow-empty", "-m", msg)
    return git(root, "rev-parse", "HEAD")


def git_revert(root: str, commit: str) -> None:
    git(root, "reset", "-q", "--hard", commit)
    git(root, "clean", "-fdq", "-e", ".luma")


def parse_backlog(text: str) -> list[str]:
    return [m.group(1).strip() for m in re.finditer(r"^\s*-\s+(.+)$", text, re.M) if m.group(1).strip()][:15]


async def on_battery() -> bool:
    try:
        p = await asyncio.create_subprocess_exec("pmset", "-g", "batt", stdout=asyncio.subprocess.PIPE)
        out, _ = await p.communicate()
        return "Battery Power" in out.decode()
    except Exception:
        return False


async def splash_judge(url: str, model: str, state: dict) -> float:
    body = {"model": model, "id": f"loop-{uuid.uuid4().hex[:8]}",
            "question": ("You judge an unattended improvement loop. Given the rubric, the change summary, the diff stat "
                         "and verification results, is the candidate clearly better than the current best?"),
            "state": state,
            "options": [{"id": "better", "description": "Better: the change improves the project against the rubric."},
                        {"id": "not_better", "description": "Not better: no improvement, a regression, or unclear."}]}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as s:
        async with s.post(url, json=body) as r:
            data = await r.json(content_type=None)
    if "probabilities" not in data:
        raise RuntimeError(json.dumps(data)[:300])
    return float(dict(zip(data["option_ids"], data["probabilities"])).get("better", 0.0))


def main_html(root: str, named: str | None) -> Path | None:
    if named and (Path(root) / named).is_file():
        return Path(root) / named
    best = None
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if not d.startswith(".") and d != "node_modules"]
        for f in fns:
            if f.endswith(".html"):
                p = Path(dp) / f
                if best is None or p.stat().st_mtime > best.stat().st_mtime:
                    best = p
    return best


class Loop:
    def __init__(self, dir: str, runner: Runner, *, id: str | None = None, goal: str = "", hours: float = 1.0,
                 kind: str = "build", check: str | None = None, main: str | None = None,
                 on_event: Callable[[dict], Awaitable[None] | None] | None = None,
                 judge: Callable[[dict], Awaitable[float]] | None = None,
                 power: Callable[[], Awaitable[bool]] = on_battery, verify_fn: Callable[[str], dict] | None = None,
                 max_calls: int = 40, iter_seconds: float = 1200, idle_seconds: float = 300,
                 power_interval: float = 60, tick: float = 1.0,
                 vision: Callable[[str, str, str, str], Awaitable[dict]] | None = vision_compare,
                 shot_fn: Callable[[str], str | None] | None = None):
        self.vision, self.shot_fn = vision, shot_fn
        self.root = os.path.realpath(dir)
        self.runner, self.on_event, self.judge, self.power = runner, on_event, judge, power
        self.verify_fn = verify_fn
        self.max_calls, self.iter_seconds, self.idle_seconds = max_calls, iter_seconds, idle_seconds
        self.power_interval, self.tick = power_interval, tick
        self.id = id or time.strftime("%m%d-%H%M") + "-" + uuid.uuid4().hex[:4]
        self.folder = Path(self.root) / ".luma" / "loops" / self.id
        self._stop = False
        if (self.folder / "state.json").exists():
            self.state = json.loads((self.folder / "state.json").read_text())
        else:
            self.folder.mkdir(parents=True, exist_ok=True)
            t = time.time()
            self.state = {"id": self.id, "dir": self.root, "goal": goal, "hours": hours, "kind": kind, "check": check,
                          "main": main, "status": "setup", "iteration": 0, "best": None, "backlog": [],
                          "counts": {"kept": 0, "reverted": 0, "failed": 0, "parked": 0},
                          "started": t, "deadline": t + hours * 3600, "last_verify": None, "screenshot": None}
            (self.folder / "program.md").write_text(
                f"# Loop {self.id}\n\nGoal: {goal}\nHours: {hours}\nKind: {kind}\nCheck: {check or '(none)'}\n"
                f"Main: {main or '(auto)'}\nRubric: rubric.md\n")
            self.save()

    # -- persistence
    def save(self) -> None:
        tmp = self.folder / "state.json.tmp"
        tmp.write_text(json.dumps(self.state, indent=1))
        tmp.replace(self.folder / "state.json")

    def journal(self, rec: dict) -> None:
        with open(self.folder / "journal.jsonl", "a") as f:
            f.write(json.dumps(rec) + "\n")

    def stop(self) -> None:
        self._stop = True

    async def emit(self, item: str = "", outcome: str = "") -> None:
        if not self.on_event:
            return
        c = self.state["counts"]
        r = self.on_event({"type": "loop", "loop": self.id, "status": self.state["status"],
                           "iteration": self.state["iteration"], "item": item, "outcome": outcome,
                           "kept": c["kept"], "reverted": c["reverted"] + c["failed"], "parked": c["parked"]})
        if asyncio.iscoroutine(r):
            await r

    # -- session with budget and watchdog
    async def session(self, prompt: str) -> dict:
        st = {"calls": 0, "last": time.monotonic()}

        def progress(calls: int) -> None:
            st["calls"], st["last"] = calls, time.monotonic()

        t0 = time.monotonic()
        task = asyncio.create_task(self.runner.run(prompt, self.state["kind"], self.root, progress))
        why = None
        while not task.done():
            await asyncio.wait({task}, timeout=self.tick)
            if task.done():
                break
            t = time.monotonic()
            if st["calls"] > self.max_calls:
                why = f"budget: over {self.max_calls} tool calls"
            elif t - t0 > self.iter_seconds:
                why = f"budget: over {round(self.iter_seconds)} s"
            elif t - st["last"] > self.idle_seconds:
                why = f"watchdog: no session event for {round(self.idle_seconds)} s"
            elif self._stop:
                why = "stop requested"
            elif time.time() >= self.state["deadline"]:
                why = "stopped at deadline"
            if why:
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass
                return {"reply": "", "calls": st["calls"], "seconds": round(t - t0, 1), "cancelled": why}
        try:
            res = task.result()
        except Exception as e:
            return {"reply": "", "calls": st["calls"], "seconds": round(time.monotonic() - t0, 1), "error": str(e)[:300]}
        res.setdefault("calls", st["calls"])
        res.setdefault("seconds", round(time.monotonic() - t0, 1))
        return res

    # -- steps
    async def setup(self) -> None:
        rel = f".luma/loops/{self.id}"
        prompt = (f"[Harness] Loop {self.id} setup. Goal: {self.state['goal']}.\nRead the project, then write two files:\n"
                  f"1. {rel}/rubric.md: 5-10 testable criteria for the goal.\n"
                  f"2. {rel}/backlog.md: 8-15 small, ordered improvement items, one per line starting \"- \".\n"
                  "Do not change any other file. Finish with one line: DONE: setup.")
        await self.session(prompt)
        bl = self.folder / "backlog.md"
        items = parse_backlog(bl.read_text()) if bl.exists() else []
        if not items:
            items = ["improve the weakest criterion"]
        self.state["backlog"] = [{"id": i + 1, "text": t, "tries": 0, "status": "open", "reasons": []}
                                 for i, t in enumerate(items)]
        if self.state["best"]:
            git_revert(self.root, self.state["best"])  # setup must not change project files
        self.state["status"] = "running"
        self.save()

    def rubric(self) -> str:
        p = self.folder / "rubric.md"
        return p.read_text().strip()[:3000] if p.exists() else "(none)"

    def verify(self) -> dict:
        if self.verify_fn:
            return self.verify_fn(self.root)
        chk = self.state.get("check")
        if chk:
            try:
                r = subprocess.run(chk, shell=True, cwd=self.root, capture_output=True, text=True,
                                   timeout=max(5, min(300, self.state["deadline"] + DEADLINE_GRACE - time.time())))
                return {"ok": r.returncode == 0, "how": f"check `{chk}` exit {r.returncode}",
                        "tail": (r.stdout + r.stderr)[-500:]}
            except subprocess.TimeoutExpired:
                return {"ok": False, "how": f"check `{chk}` timed out"}
        page = main_html(self.root, self.state.get("main"))
        if not page:
            return {"ok": True, "how": "nothing to verify"}
        try:
            from .appcheck import check as app_check
            r = app_check(str(page), self.root)
        except Exception as e:
            return {"ok": False, "how": f"app_check {page.name} crashed: {str(e)[:200]}"}
        ok = not r.get("console_errors") and not r.get("page_errors")
        return {"ok": ok, "how": f"app_check {page.name}", "console_errors": r.get("console_errors", [])[:5],
                "page_errors": r.get("page_errors", [])[:5], "screenshot": r.get("screenshot")}

    async def judge_p(self, item: str, done: str, v: dict) -> tuple[float | None, str]:
        if not self.judge:
            return None, "min: judge unavailable"
        state = {"goal": self.state["goal"], "rubric": self.rubric(), "item": item, "done_line": done[:500],
                 "diff_stat": git(self.root, "diff", "--stat", "HEAD", check=False)[-1500:] or "(no change)",
                 "verify": json.dumps({k: v.get(k) for k in ("ok", "how", "console_errors", "page_errors")})[:1000]}
        try:
            return round(await self.judge(state), 4), ""
        except Exception as e:
            return None, f"min: judge unavailable ({str(e)[:80]})"

    def screenshot(self, tag: str) -> str | None:
        """Screenshot of the main page in its current state, copied into the loop folder; None if not visual."""
        try:
            if self.shot_fn:
                src = self.shot_fn(self.root)
            else:
                page = main_html(self.root, self.state.get("main"))
                if not page:
                    return None
                from .appcheck import check as app_check
                src = app_check(str(page), self.root).get("screenshot")
        except Exception:
            return None
        if not src or not Path(src).is_file():
            return None
        dst = self.folder / "shots" / f"{tag}.png"
        dst.parent.mkdir(exist_ok=True)
        shutil.copyfile(src, dst)
        return str(dst)

    def visual(self) -> bool:
        return bool(self.shot_fn or main_html(self.root, self.state.get("main")) or self.state.get("screenshot"))

    async def eyes(self, before: str | None, v: dict, n: int) -> tuple[dict | None, str]:
        """Vision verdict comparing best (A) with candidate (B); (None, note) if unavailable."""
        if not before or not self.vision:
            return None, "no before screenshot" if self.vision else "vision off"
        after = None
        if v.get("screenshot") and Path(v["screenshot"]).is_file():
            after = str(self.folder / "shots" / f"{n}-after.png")
            shutil.copyfile(v["screenshot"], after)
        else:
            after = await asyncio.to_thread(self.screenshot, f"{n}-after")
        if not after:
            return None, "no after screenshot"
        try:
            r = await self.vision(before, after, self.rubric(), self.state["goal"])
            return {"choice": r["choice"], "reason": r.get("reason", "")}, ""
        except Exception as e:
            return None, f"vision unavailable ({str(e)[:80]})"

    async def wait_power(self) -> None:
        paused = False
        while not self._stop and await self.power():
            if not paused:
                paused = True
                self.state["status"] = "paused"
                self.save()
                await self.emit(outcome="paused on battery")
            await asyncio.sleep(self.power_interval)
        if paused:
            self.state["status"] = "running"
            self.save()
            await self.emit(outcome="resumed on AC")

    def pick(self) -> dict | None:
        return next((b for b in self.state["backlog"] if b["status"] == "open" and b["tries"] < MAX_TRIES), None)

    async def iteration(self, item: dict) -> None:
        self.state["iteration"] += 1
        n = self.state["iteration"]
        self.state["best"] = git_prepare(self.root) if not self.state["best"] else self.state["best"]
        if git(self.root, "status", "--porcelain"):
            self.state["best"] = git_commit(self.root, "luma: pre-loop snapshot")
        best = self.state["best"]
        self.save()
        before = await asyncio.to_thread(self.screenshot, f"{n}-best") if self.visual() else None
        tried = "; ".join(item.get("reasons", [])) or "none"
        prompt = (f"[Harness] Loop {self.id}, iteration {n}. Goal: {self.state['goal']}. Rubric:\n{self.rubric()}\n"
                  f"Work on ONE item only: {item['text']}.\nAlready tried and reverted for this item: {tried}.\n"
                  f"Budget: {self.max_calls} tool calls or {round(self.iter_seconds / 60)} minutes. Verify your change "
                  "(app_check for web pages, the project's tests or build otherwise). Finish with one line: "
                  "DONE: <what changed> or BLOCKED: <why>.")
        res = await self.session(prompt)
        reply = (res.get("reply") or "").strip()
        m = re.search(r"^\s*DONE:\s*(.+)$", reply, re.M)
        rec = {"n": n, "item": item["text"], "session": res.get("session"), "calls": res.get("calls"),
               "seconds": res.get("seconds"), "verify": None, "judge_p": None}
        kept = False
        if res.get("cancelled") == "stopped at deadline":
            git_revert(self.root, best)
            rec.update({"outcome": "stopped at deadline", "reason": "stopped at deadline mid-iteration; work reverted"})
            self.journal(rec)
            self.save()
            await self.emit(item["text"], "stopped at deadline")
            return
        if res.get("cancelled") or res.get("error") or not reply or re.search(r"^\s*BLOCKED:", reply, re.M) or not m:
            outcome = "failed"
            b = re.search(r"BLOCKED:\s*(.*)", reply)
            reason = (res.get("cancelled") or res.get("error") or ("no reply" if not reply else None)
                      or (b.group(0)[:200] if b else "no DONE line"))
        else:
            v = await asyncio.to_thread(self.verify)
            rec["verify"] = {k: v.get(k) for k in ("ok", "how")}
            self.state["last_verify"] = rec["verify"]
            if v.get("screenshot"):
                self.state["screenshot"] = v["screenshot"]
            if not v.get("ok"):
                outcome, reason = "reverted", f"verify failed: {v.get('how')} {(v.get('page_errors') or v.get('console_errors') or [''])[0]}"[:200]
            else:
                p, note = await self.judge_p(item["text"], m.group(1), v)
                rec["judge_p"] = p
                vis, vnote = await self.eyes(before, v, n) if before else (None, "text only")
                rec["vision"] = vis or {"unavailable": vnote}
                if vis:
                    kept = vis["choice"] == "B"
                    why = f"vision {vis['choice']}: {vis['reason']}; judge p={p}"
                else:
                    kept = p is None or p >= KEEP_P
                    why = (note or f"judge p={p}") + ("" if vnote == "text only" else f"; {vnote}")
                if kept:
                    outcome, reason = "kept", f"{why}; {m.group(1)[:150]}"
                else:
                    outcome, reason = "reverted", why if vis else f"judge p={p} < {KEEP_P}"
        if kept:
            self.state["best"] = git_commit(self.root, f"luma loop {self.id} #{n}: {item['text'][:80]}")
            item["status"], item["commit"] = "done", self.state["best"][:10]
            self.state["counts"]["kept"] += 1
        else:
            git_revert(self.root, best)
            item["tries"] += 1
            item.setdefault("reasons", []).append(reason[:160])
            was = "failed" if outcome == "failed" else "reverted"
            self.state["counts"][was] += 1
            if item["tries"] >= MAX_TRIES:
                item["status"] = "parked"
                self.state["counts"]["parked"] += 1
                outcome = "parked"
        rec.update({"outcome": outcome, "reason": reason, "was": "kept" if kept else was})
        self.journal(rec)
        self.save()
        await self.emit(item["text"], outcome)

    async def run(self) -> dict:
        caff = None
        try:
            caff = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
        try:
            if not self.state["best"]:
                self.state["best"] = git_prepare(self.root)
                self.save()
            if self.state["status"] == "setup":
                await self.wait_power()
                await self.setup()
            elif self.state["status"] == "paused":
                self.state["status"] = "running"
            await self.emit(outcome="started")
            while not self._stop and time.time() < self.state["deadline"]:
                await self.wait_power()
                if self._stop or time.time() >= self.state["deadline"]:
                    break
                item = self.pick()
                if not item:
                    break
                try:
                    await asyncio.wait_for(self.iteration(item),
                                           max(1, self.state["deadline"] + DEADLINE_GRACE - time.time()))
                except asyncio.TimeoutError:
                    git_revert(self.root, self.state["best"])
                    self.journal({"n": self.state["iteration"], "item": item["text"], "outcome": "stopped at deadline",
                                  "reason": "stopped at deadline (hard stop at +60 s); work reverted"})
                    break
            self.state["status"] = "stopped" if self._stop else "done"
        except asyncio.CancelledError:
            self.state["status"] = "stopped"
            raise
        except Exception as e:
            self.state["status"] = "failed"
            self.state["error"] = str(e)[:300]
        finally:
            self.state["ended"] = time.time()
            self.save()
            self.report()
            if caff:
                caff.terminate()
            try:
                await self.emit(outcome=self.state["status"])
            except Exception:
                pass
        return self.state

    def report(self) -> None:
        s = self.state
        mins = round(((s.get("ended") or time.time()) - s["started"]) / 60, 1)
        kept = [b for b in s["backlog"] if b["status"] == "done"]
        parked = [b for b in s["backlog"] if b["status"] == "parked"]
        jp = self.folder / "journal.jsonl"
        recs = []
        for x in (jp.read_text().splitlines() if jp.exists() else []):
            try:
                recs.append(json.loads(x))
            except ValueError:
                pass

        def lines(kinds):
            return [f"- #{r.get('n')} {r.get('item')}: {r.get('reason')}" for r in recs
                    if (r.get("was") or r.get("outcome")) in kinds]
        c = s["counts"]
        L = [f"# Loop {self.id} report", "", f"Goal: {s['goal']}", f"Status: {s['status']}",
             f"Duration: {mins} min (budget {s['hours']} h)",
             f"Iterations: {s['iteration']} (kept {c['kept']}, reverted {c['reverted']}, failed {c['failed']}, "
             f"parked {c['parked']})", ""]
        if s.get("error"):
            L += [f"Error: {s['error']}", ""]
        L += ["## Kept"] + ([f"- {b['text']} ({b.get('commit')})" for b in kept] or ["- none"]) + [""]
        L += ["## Reverted"] + (lines(("reverted",)) or ["- none"]) + [""]
        L += ["## Failed"] + (lines(("failed", "stopped at deadline")) or ["- none"]) + [""]
        L += ["## Parked"] + ([f"- {b['text']}: {'; '.join(b.get('reasons', []))}" for b in parked] or ["- none"]) + [""]
        L += [f"Last verify: {s.get('last_verify')}"]
        if s.get("screenshot"):
            L += [f"Screenshot: {s['screenshot']}"]
        (self.folder / "report.md").write_text("\n".join(L) + "\n")

    def summary(self) -> dict:
        s = self.state
        return {k: s.get(k) for k in ("id", "dir", "goal", "hours", "kind", "status", "iteration", "counts",
                                      "started", "deadline", "best")}

    def detail(self) -> dict:
        jp = self.folder / "journal.jsonl"
        lines = jp.read_text().splitlines()[-20:] if jp.exists() else []
        out = {**self.state, "journal": [json.loads(x) for x in lines if x.strip()]}
        rp = self.folder / "report.md"
        if self.state["status"] in ("done", "stopped", "failed") and rp.exists():
            out["report"] = rp.read_text()
        return json_safe(out)


class SessionRunner:
    """Real runner on the daemon's Session machinery: fresh session per call, ended afterwards."""

    def __init__(self, daemon):
        self.d = daemon

    async def run(self, prompt: str, kind: str, dir: str, progress: Callable[[int], None]) -> dict:
        s = self.d.create(dir, "loop", kind)
        chunks: list[str] = []

        def listen(kind_: str, data: dict) -> None:
            u = data.get("update") or {}
            if u.get("sessionUpdate") == "agent_message_chunk":
                c = u.get("content") or {}
                if c.get("type") == "text":
                    chunks.append(c.get("text", ""))
            if kind_ == "turn_end":
                chunks.append("\n")
            progress(getattr(s, "calls_this_turn", 0))

        s.listeners.append(listen)
        t0 = time.monotonic()
        s.busy = True
        try:
            await s._run_prompt(prompt)
        except asyncio.CancelledError:
            if s.acp and s.acp_sid:
                try:
                    await s.acp.notify("session/cancel", {"sessionId": s.acp_sid})
                except Exception:
                    pass
            raise
        finally:
            s.busy = False
            try:
                await s.end_acp("loop iteration done")
            except Exception:
                pass
        return {"reply": "".join(chunks), "calls": getattr(s, "calls_this_turn", 0),
                "seconds": round(time.monotonic() - t0, 1), "session": s.id}
