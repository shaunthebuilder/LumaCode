"""The work: LumaCode, at night or at any time, picks something to improve in itself, builds it in a copy, proves it's better, and keeps it or not.

The model reads, plans and builds. Everything that decides is code: what to work on, whether the owner has to be asked,
whether it passed, and whether it's better. An attempt is saved after each step, so it survives the owner coming back,
the end of the night and a restart."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import statistics
import subprocess
import time
from pathlib import Path

from .. import checks, config, models
from . import guard, live, signals, trial, when, words
from .guard import git
from .store import EFFORTS, MODES, TRIES, Book, areas, clip

log = logging.getLogger("lumacode.improve")

ROUNDS = 3             # times the checks may send a change back
ATTEMPT_MAX = 100      # minutes of work on one idea
START_LEFT = 35        # minutes the night must have left to begin another idea
TURN = 40              # minutes a single turn of the model may take
PAIRS = 8              # comparisons of real work before and after, at most
WIN, LOSE = 4, -1      # the lead at which a change is kept, or given up
FASTER = 0.92          # what time or reading has to fall to
BIG_LOOK = 0.33        # share of a picture that may change before it counts as a redesign
KEEP_CHATS = 14 * 86400
PARTLY = re.compile(r"^\W*(partly|partially|in part|only part|half)\b|\bbut\b", re.I)  # "Partly: X exists, but Y doesn't" is not "already done"
STEPS = {"look": ("Reading the code", 1), "build": ("Building", 2), "check": ("Running the tests", 3), "prove": ("Comparing before and after", 4), "keep": ("Deciding", 5)}


class Drop(Exception):
    """This idea ends here, and why."""


class Again(Exception):
    """It failed this time; the idea may be tried once more."""


class Ask(Exception):
    """The owner has to decide before it goes on."""

    def __init__(self, text: str, why: str, yes: str):
        super().__init__(text)
        self.text, self.why, self.yes = text, why, yes


class Improver:
    def __init__(self, daemon, root: Path | None = None, repo: Path | None = None):
        self.d, self.book, self.repo = daemon, Book(root), Path(repo or config.HARNESS)
        self.awake, self.job, self.landing = when.Awake(), None, None
        self.forced = time.time() + 60 * float(os.environ.get("LUMA_SELF_TRY") or 0)  # a supervised trial by day, for a test copy of LumaCode
        self.why = "off"
        self.lock, self.power = asyncio.Lock(), False  # switch() and run() both call tick()
        self.chat = None         # the chat that's working now
        self.began = 0.0         # when the piece of work it's on now began, for the page

    # ---- when it works ------------------------------------------------------------------
    async def run(self) -> None:
        """Look every few seconds whether it may work; start, halt and end the night accordingly."""
        if self.on or self.forced > time.time() or self.book.file.exists():
            await asyncio.to_thread(self.book.set_up)
        await self.arrive()
        self.advising = asyncio.create_task(self.advise_waiting())
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("self-improvement")
            await asyncio.sleep(3 if self.working else 5 if self.awake.p else 15)  # so that unplugging is noticed within 5 seconds

    @property
    def mode(self) -> str:
        return self.book.d["mode"]

    @property
    def on(self) -> bool:
        return self.mode != "off"

    @property
    def anytime(self) -> bool:
        return self.mode == "anytime"

    @property
    def working(self) -> bool:
        return bool(self.job and not self.job.done())

    def others(self) -> bool:
        return any(s.busy and not s.meta.get("self") for s in list(self.d.sessions.values()))

    def left(self) -> float:
        """Minutes it may still work."""
        return max(1440 if self.anytime else when.minutes_left() if self.on else 0, (self.forced - time.time()) / 60)

    async def tick(self) -> None:
        async with self.lock:
            self.power = await asyncio.to_thread(when.plugged_in)
            done = (self.book.d.get("tonight") or {}).get("finished")  # nothing left to do, so the Mac may sleep
            self.awake.keep(self.power and not done and (self.anytime or (self.mode == "nights" and when.soon())))
            if self.forced > time.time():
                self.why = "" if self.power and not self.others() else "Waiting for power, or for your own task to finish."
            elif not self.on:
                self.why = "off"
            else:
                self.why = await asyncio.to_thread(when.held_back, self.working, self.others(), self.mode)
            if self.why and self.working:
                await self.halt()
            if not self.working:
                self.roll()
            if not self.why and not self.working and self.left() > 0 and not (self.book.d.get("tonight") or {}).get("finished"):
                self.job = asyncio.create_task(self.night())
            if self.left() <= 0 and not self.working and self.book.d.get("tonight"):
                self.end_night()
            # the service's own caffeinate, started for the improvement chats, was only re-checked when a chat started or ended, which is while the work
            # still counts as running, so it was never let go and the Mac stayed awake all day after a night
            self.d.keep_awake()

    def roll(self) -> None:
        """Any time runs across days: a new day gets a report and a record of its own."""
        if self.anytime and (t := self.book.d.get("tonight")) and when.day(t["started"]) != when.day(time.time()):
            self.end_night()

    def record(self) -> dict:
        """The open record of this stretch of work, made if there is none."""
        if not self.book.d.get("tonight"):
            self.book.d["tonight"] = {"started": time.time(), "tried": 0, "landed": 0, "asked": 0, "dropped": 0, "lines": []}
        return self.book.d["tonight"]

    async def halt(self) -> None:
        """Step aside: end what runs, keep what's done, and give the memory back."""
        log.info("self-improvement steps aside: %s", self.why)
        trial.stop()
        self.job.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await self.job
        self.d.schedule_standby(5)

    async def close(self) -> None:
        """LumaCode is closing. The attempt is on disk, and the next start carries on with it."""
        trial.stop()
        if self.working:
            self.job.cancel()
            await asyncio.wait({self.job}, timeout=5)
        self.awake.keep(False)

    async def night(self) -> None:
        trouble, self.book.d["reading"], done = 0, None, "time"
        while self.left() > 0:
            self.roll()
            t, t0, area, self.began = self.record(), time.monotonic(), None, time.time()
            try:
                await self.prepare()
                await self.close_chats()
                a = self.book.d["attempt"]
                if not a:
                    if await self.approved():
                        continue
                    if self.left() < START_LEFT:
                        break
                    kind, what = self.book.choose() or ("think", self.book.to_think())
                    if what is None:
                        done = "empty"
                        break
                    if kind != "idea":
                        area = what
                        await (self.study(what) if kind == "study" and areas()[what]["study"] else self.think(what))
                        continue
                    a = self.begin(what)
                    t["tried"] += 1
                area = a["area"]
                await self.attempt(a)
                trouble = 0
            except asyncio.CancelledError:
                raise
            except Again as e:  # from reading the web; an attempt settles its own
                self.told(f"Read about {areas()[area]['name'].lower()}, without a usable answer. {e}")
            except Exception as e:  # a fault in LumaCode's own machinery, not in the idea
                trouble += 1
                log.exception("self-improvement: an attempt failed")
                up = await models.answers(models.find(None))  # if not, the idea isn't to blame, and it's kept as it is
                t["lines"].append(f"Trouble: {clip(e, 200)}" if up else "The model server didn't answer.")
                if up and (a := self.book.d["attempt"]):
                    self.finish(a, "open", f"It stopped with an error: {clip(e, 160)}")
                if trouble >= 3:
                    t["lines"].append("It stopped after three errors in a row.")
                    done = "trouble"
                    break
                await asyncio.sleep(20 if up else 180)
            finally:
                if area:
                    m = (time.monotonic() - t0) / 60
                    if a := self.book.d["attempt"]:
                        a["minutes"] += m
                    self.book.took(area, m)
        self.record()["finished"] = done
        self.book.save()
        await self.close_chats()
        self.d.schedule_standby(5)

    async def close_chats(self) -> None:
        """End the helper processes (250 MB each) of its chats that are done."""
        a = self.book.d["attempt"] or {}
        for s in list(self.d.sessions.values()):
            if s.meta.get("self") and s.id != a.get("chat") and not s.busy and getattr(s, "acp", None):
                await s.end_acp("finished")

    def end_night(self) -> None:
        """Write the report. It's the first thing the owner sees in the morning."""
        t, self.book.d["tonight"] = self.book.d["tonight"], None
        self.forced = 0.0
        if not t["lines"]:  # a short stretch that finished nothing isn't worth a report
            self.book.save()
            return
        n = lambda k, one, many: f"{t[k]} {one if t[k] == 1 else many}"
        bits = [n("landed", "change went live", "changes went live") if t["landed"] else "Nothing went live", n("asked", "question for you", "questions for you") if t["asked"] else "",
                f"{t['dropped']} tried and not kept" if t["dropped"] else ""]
        line = ", ".join(b for b in bits if b) + "."
        row = {"started": t["started"], "ended": time.time(), "line": line, **{k: t[k] for k in ("tried", "landed", "asked", "dropped")}}
        self.book.d["nights"] = [row] + self.book.d["nights"][:59]
        self.book.save()
        self.book.journal(f"## {time.strftime('%A %d %B %Y', time.localtime(t['started']))}, from {when.spoken(time.strftime('%H:%M', time.localtime(t['started'])))}\n\n{line}\n\n" + "\n".join(f"- {x}" for x in t["lines"]))
        self.tidy_up()

    def tidy_up(self) -> None:
        """Old chats and trial runs of its own go after two weeks."""
        busy = {c.get("chat") for c in self.book.d["changes"] if c["state"] == "waiting"}
        for s in list(self.d.sessions.values()):
            if s.meta.get("self") and not s.busy and s.id not in busy and time.time() - (s.dir / "meta.json").stat().st_mtime > KEEP_CHATS:
                self.d.sessions.pop(s.id, None)
                shutil.rmtree(s.dir, ignore_errors=True)
        for p in (self.book.dir / "trials").glob("*"):
            if time.time() - p.stat().st_mtime > KEEP_CHATS:
                shutil.rmtree(p, ignore_errors=True)

    def told(self, line: str, count: str = "") -> None:
        if t := self.book.d.get("tonight"):
            t["lines"].append(clip(line, 400))
            if count:
                t[count] += 1
        self.book.save()

    # ---- what the owner sees and decides ------------------------------------------------------
    def state(self) -> dict:
        """The switch and one sentence about what it's doing, for the page and the sidebar."""
        now, starts, fin = self.now(), when.spoken(when.hours()[0]), (self.book.d.get("tonight") or {}).get("finished")
        if self.working and now:
            state, line = "working", f"{now['stage']}: {now['title']}"
        elif self.working:
            state, line = "working", "Choosing what to do next."
        elif not self.on:
            state, line = "off", "Off. It does nothing, and the Mac sleeps as usual."
        elif not self.anytime and not when.minutes_left():
            state, line = "waiting", f"Starts at {starts}, if the Mac is plugged in and you're away."
        elif fin and not self.anytime:
            state, line = "waiting", f"Done for tonight. It starts again at {starts}."
        elif fin:
            state, line = "waiting", "Out of ideas for now. Add one below, or it looks again tomorrow." if fin == "empty" else \
                "Stopped after three errors in a row. It tries again tomorrow, or when you switch it off and on."
        else:
            state, line = "paused", self.why if self.why not in ("", "off") else "Starting."
            if self.anytime and self.why.startswith("Starts once you've been away"):
                state = "waiting"
        return {"on": self.on, "mode": self.mode, "awake": bool(self.awake.p), "state": state, "line": line}

    def now(self) -> dict | None:
        a, r = self.book.d.get("attempt"), self.book.d.get("reading")
        if not self.working or not (a or r):
            return None
        if r:
            return {"title": r["title"], "area": r["area"], "stage": "Reading the web" if r.get("chat") else "Looking for ideas", "step": 1, "steps": 1,
                    "since": r["since"], "chat": r.get("chat")}
        stage, step = STEPS[a["stage"]]
        return {"title": a["title"], "area": a["area"], "stage": stage, "step": step, "steps": len(STEPS), "since": a["since"], "chat": a["chat"]}

    async def switch(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError("That isn't a mode.")
        if mode != "off":
            await asyncio.to_thread(self.book.set_up)
        if mode != self.mode and (t := self.book.d.get("tonight")):
            t.pop("finished", None)
        self.book.d["mode"] = mode
        self.book.save()
        await self.tick()

    def set_effort(self, v: str) -> None:
        if v not in EFFORTS:
            raise ValueError("That isn't an effort.")
        self.book.d["effort"] = v
        self.book.save()

    async def answer(self, q: dict, yes: bool, note: str) -> None:
        """The owner's answer to a question."""
        b, idea, c = self.book, self.book.find("ideas", q["idea"]), self.book.find("changes", q["change"] or "")
        b.d["questions"] = [x for x in b.d["questions"] if x["id"] != q["id"]]
        if not yes:
            if c:
                c["state"] = "declined"
            b.close(idea, "declined", note or "No reason given.")
        elif c:
            idea["approved"] = "made"
            b.save()
            if not self.working and not self.others():  # at once if nothing has to be tested again, else tonight
                self.landing = asyncio.create_task(self.land_now(c, idea))
        elif q.get("retry"):
            idea.update(status="open", next=True, tries=0)
            b.save()
        else:
            idea.update(status="open", next=True, tries=0, approved=f"Yes. {note}".strip())
            b.save()

    async def land_now(self, c: dict, idea: dict) -> None:
        try:
            if c.get("setting") or await asyncio.to_thread(live.ready, self.repo) == c["base"]:
                self.book.close(idea, "live", c["proof"] or "It passed.")
                await self.go_live(c)
        except live.CantNow as e:  # its turn comes at night, in approved()
            log.info("self-improvement: not live yet: %s", e)
        except Exception:
            log.exception("self-improvement: going live")

    async def undo(self, c: dict) -> None:
        """Take a live change out again. Raises live.CantNow."""
        if c["state"] != "live":
            raise live.CantNow("It isn't live any more.")
        restarts = not c.get("setting") and live.needs_restart(c["files"])
        if restarts and self.others():
            raise live.CantNow("This needs a restart, and a chat is working. Try again when it's finished.")
        if c.get("setting"):
            await asyncio.to_thread(live.set_sampling, c["setting"]["id"], c.get("old_setting") or {})
        else:
            sha = await asyncio.to_thread(live.take_back, self.repo, c["sha"])
        c["state"] = "undone"
        if idea := self.book.find("ideas", c["idea"]):
            self.book.close(idea, "undone", "The owner undid it.")
        self.book.save()
        if restarts:
            self.landing = asyncio.create_task(self.restart(sha, c["id"], "undo"))

    # ---- the copy -------------------------------------------------------------------------
    async def prepare(self) -> None:
        """A clean copy of the LumaCode in use, and beside it the same version untouched, to compare with."""
        await asyncio.to_thread(self._prepare)

    def _prepare(self) -> None:
        b = self.book
        if not (b.work / ".git").exists():
            shutil.rmtree(b.work, ignore_errors=True)
            subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(self.repo), str(b.work)], check=True, capture_output=True)
            (b.work / ".git" / "info" / "exclude").write_text(".venv\nvendor/node_modules\n.luma/\neval/battery/runs/\n")
            git(b.work, "config", "user.name", "LumaCode")
            git(b.work, "config", "user.email", git(self.repo, "log", "-1", "--format=%ae").strip())
        git(b.work, "fetch", "-q", "--prune", "origin")
        if not (b.base / ".git").exists():
            git(b.work, "worktree", "prune")
            git(b.work, "worktree", "add", "-q", "--detach", str(b.base), "origin/main")
        for d in (b.work, b.base):
            for rel in (".venv", "vendor/node_modules"):
                if not (d / rel).exists():
                    (d / rel).parent.mkdir(exist_ok=True)
                    (d / rel).symlink_to(os.path.realpath(config.HARNESS / rel))
        head = git(b.work, "rev-parse", "origin/main").strip()
        a = b.d["attempt"]
        if a and a["base"] != head:  # the owner changed LumaCode meanwhile, so it goes on top of that
            try:
                self.commit(a, b.find("ideas", a["idea"]))
                git(b.work, "rebase", "-q", head)
                git(b.work, "reset", "-q", head)  # uncommitted again, so the model can see its own changes
                a.update(base=head, stage="check" if a["stage"] in ("prove", "keep") else a["stage"])
                shutil.rmtree(b.dir / "trials" / f"try-{a['idea']}", ignore_errors=True)  # made on the older version
            except RuntimeError:
                subprocess.run(["git", "-C", str(b.work), "rebase", "--abort"], capture_output=True)
                b.d["attempt"] = a = None
            b.save()
        if not a:
            git(b.work, "checkout", "-q", "-f", "-B", "idle", "origin/main")
            git(b.work, "clean", "-fdq")
        if git(b.base, "rev-parse", "HEAD").strip() != head:
            git(b.base, "checkout", "-q", "-f", "--detach", head)
        self.head = head

    def begin(self, idea: dict) -> dict:
        git(self.book.work, "checkout", "-q", "-f", "-B", f"self/{idea['id']}", "origin/main")
        shutil.rmtree(self.book.dir / "trials" / f"try-{idea['id']}", ignore_errors=True)  # an earlier try's results
        a = {"idea": idea["id"], "title": idea["title"], "area": idea["area"], "stage": "check" if idea.get("setting") else "look", "base": self.head,
             "since": time.time(), "minutes": 0.0, "round": 0, "chat": None, "plan": {"proof": "setting"} if idea.get("setting") else None}
        self.book.d["attempt"] = a
        self.book.save()
        return a

    def stage(self, a: dict, name: str) -> None:
        a["stage"] = name
        self.book.save()

    # ---- one attempt ------------------------------------------------------------------------
    async def attempt(self, a: dict) -> None:
        idea = self.book.find("ideas", a["idea"])
        try:
            while True:
                if a["minutes"] > ATTEMPT_MAX:
                    raise Drop("It took too long, so it's probably too big for one step.")
                step = {"look": self.look, "build": self.build, "check": self.check, "prove": self.prove, "keep": self.keep}[a["stage"]]
                if await step(a, idea):
                    return
        except Ask as q:
            await self.ask(a, idea, q)
        except Drop as e:
            await self.give_up(a, idea, str(e))
        except Again as e:
            if idea.get("source") == "you" and idea["tries"] + 1 >= TRIES:
                await self.give_up(a, idea, str(e))
            else:
                self.finish(a, "open", str(e))

    async def give_up(self, a: dict, idea: dict, why: str) -> None:
        """An idea ends here. The owner's own idea doesn't: it goes back to them with the reason, and they say whether to try again."""
        if idea.get("source") != "you":
            self.finish(a, "dropped", why)
            return
        await self.ask(a, idea, Ask(f"Your idea didn't get through this time: {clip(why, 300)} Try it again?", idea.get("why") or "You asked for it.",
                                    "It's tried again the next time it works."), retry=True)

    def finish(self, a: dict, status: str, note: str) -> None:
        idea = self.book.find("ideas", a["idea"])
        self.book.d["attempt"] = None
        self.book.close(idea, status, note)
        if status in ("open", "dropped"):
            self.told(f"{'Dropped' if idea['status'] == 'dropped' else 'Not yet'}: {idea['title']}. {note}", "dropped")

    async def ask(self, a: dict, idea: dict, q: Ask, change: dict | None = None, retry: bool = False) -> None:
        """Put it to the owner, with a recommendation, and go on with something else."""
        import uuid
        advice, halted = None, None
        try:
            advice = await self.advise(q, change)
        except asyncio.CancelledError as e:  # halted meanwhile: the question is still recorded
            halted = e
        row = {"id": uuid.uuid4().hex[:6], "idea": idea["id"], "title": idea["title"], "area": idea["area"], "text": clip(q.text, 500), "why": clip(q.why, 500),
               "yes": clip(q.yes, 300), "no": "It's dropped, and not suggested again.", "made": bool(change), "change": change["id"] if change else None,
               "shots": (change or {}).get("shots", []), "files": (change or {}).get("files", []), "lines": (change or {}).get("lines", 0),
               "chat": a.get("chat"), "created": time.time(), **({"advice": advice} if advice else {}), **({"retry": True} if retry else {})}
        self.book.d["questions"].append(row)
        self.book.d["attempt"] = None
        self.book.close(idea, "waiting", "Asked: " + q.text)
        self.told(f"Asked you: {idea['title']}. {q.text}", "asked")
        if halted:
            raise halted

    async def advise(self, q: Ask, change: dict | None) -> dict | None:
        """What LumaCode recommends the owner answers, in plain words; None if the model gave nothing usable."""
        try:
            asks = (change or {}).get("asks") or []
            facts = ["It's built and passed every check." if change else "It isn't built yet; it would be built and tested next."]
            if change:
                facts += ["Undo takes it out again.", f"It changes {change['lines']} lines in {len(change['files'])} files."]
            facts += [f"{r[0].upper()}{r[1:]}." for r in asks]
            what = "The change: " + (change.get("about") or "") + " " + (change.get("what") or "")[:1200] if change else q.why
            taste, text, cut = self.book.taste(), "", False
            if change and change.get("ref") and change.get("base"):
                try:
                    text = git(self.book.work, "diff", change["base"], change["ref"])
                except Exception:
                    facts.append("LumaCode couldn't read the change itself.")
                if len(text) > 20000:
                    text, cut = text[:20000] + "\n[the rest of the change is cut]", True
            prompt = words.ADVISE.format(text=q.text, why=q.why, yes=q.yes, facts=" ".join(facts), change=what, diff="The change itself, as a diff:\n" + text if text else "",
                                         taste="What this person chose before:\n" + lines(taste) if taste else "")
            for tried in range(2):  # one more go when the first reply is unusable
                try:
                    r = checks.parse_json(await self.judge(prompt))
                    said, why, risk = re.match(r"(yes|no)\b", str(r.get("answer", "")).strip().lower()), r.get("why"), r.get("risk")
                    if said and isinstance(why, str) and why.strip() and isinstance(risk, str) and risk.strip():
                        break
                    raise ValueError(f"unusable advice: {str(r)[:200]}")
                except ValueError:
                    if tried:
                        raise
            sure = r.get("sure") if r.get("sure") in ("sure", "fairly sure", "unsure") else "unsure"
            if sure == "sure" and (cut or any(w in x for x in asks for w in ("removes", "takes checks out", "logins", "send things off", "runs text as a program"))):
                sure = "fairly sure"
            return {"answer": said[1], "sure": sure, "why": clip(why, 300), "risk": clip(risk, 300), "facts": facts}
        except Exception as e:
            log.warning("no advice for %r: %s", q.text[:60], e)
            return None

    async def advise_waiting(self) -> None:
        """Advice for the questions asked before there was any."""
        try:
            for row in [x for x in self.book.d["questions"] if not x.get("advice")]:
                if advice := await self.advise(Ask(row["text"], row["why"], row["yes"]), self.book.find("changes", row["change"] or "")):
                    row["advice"] = advice
                    self.book.save()
        except Exception:
            log.exception("advice for waiting questions")

    def problem(self, a: dict, text: str) -> None:
        """Send the change back to be fixed, if it has tries left."""
        a["round"] += 1
        if a["round"] > ROUNDS:
            raise Again(f"It didn't pass after {ROUNDS} corrections: {clip(text, 200)}")
        a["problems"] = text
        self.stage(a, "build")

    # -- 1. read and plan
    async def look(self, a: dict, idea: dict) -> None:
        area, b = areas()[idea["area"]], self.book
        s = await self.new_chat(a, idea["title"], b.work)
        allowed = area["proof"] + (["test"] if idea.get("source") == "you" and "test" not in area["proof"] else [])
        proofs = {k: words.PROOFS[k].format(tasks=", ".join(area["tasks"])) for k in allowed}
        use = await asyncio.to_thread(signals.real_use)
        said = await self.say(s, words.LOOK.format(
            title=idea["title"], why=idea["why"] or "not given", what=idea["what"] or idea["title"], area=area["name"], goal=area["goal"], hint=area["hint"],
            files=signals.file_map(b.work, area["files"]), signals=signals.told(idea["area"], b.work, use) or "Nothing for this area.",
            history=lines(b.history(idea["area"]) + idea["notes"]), lessons=lines(x[2:] for x in b.lessons(idea["area"]).splitlines() if x.startswith("- "))[:2500],
            charter=charter(b.root), proofs="\n".join(proofs.values()), proof_names=", ".join(proofs)))
        plan = await self.json_from(s, said)
        if git(b.work, "status", "--porcelain").strip():  # it was only to look
            git(b.work, "checkout", "-q", "-f", ".")
            git(b.work, "clean", "-fdq")
        there, gap = str(plan.get("already_there") or "").strip(), str(plan.get("gap") or "").strip()
        if there and not gap and PARTLY.search(there):
            raise Again(f"Part of it is already there, but the plan didn't say what's missing: {clip(there, 160)}")
        if there and not gap:
            raise Drop(f"It's already there: {clip(there, 200)}")
        if there:
            a["partly"] = f"part of it was already there ({clip(there, 120)}); this does the rest: {clip(gap, 160)}"  # check() replaces notes, so it has its own key
        files = [str(f).removeprefix(str(b.work)).lstrip("/") for f in plan.get("files") or []][:8]
        if not plan.get("change") or not files:
            raise Again("It couldn't make a concrete plan for it.")
        plan["files"], plan["proof"] = files, plan.get("proof") if plan.get("proof") in allowed else area["proof"][0]
        a["plan"] = plan
        if not idea.get("approved"):
            mine = [f for f in files if f.startswith(guard.PROTECTED)]
            if plan.get("ask_owner") or mine:
                yes = "It's built and tested the next time it works."
                raise Ask(str(plan.get("ask_owner") or f"This would change LumaCode's own safety rules or tests ({', '.join(mine)}). May it?"),
                          f"{idea['why']} Plan: {plan['change']}", yes[:-1] + ", then comes back to you before it goes live." if mine else str(plan.get("if_yes") or yes))
        self.stage(a, "build")

    # -- 2. make the change
    async def build(self, a: dict, idea: dict) -> None:
        s, p = await self.old_chat(a), a["plan"]
        if a.get("problems"):
            text = words.FIX.format(round=a["round"], rounds=ROUNDS, problems=a["problems"])
        elif a.get("told"):
            text = words.CARRY_ON
        else:
            text = words.BUILD.format(change=p["change"], files=", ".join(p["files"]), proof=p["proof"], test=p.get("test") or "none named",
                                      answer=f"The owner was asked and says: {idea['approved']}\n" if idea.get("approved") else "",
                                      test_rule=words.TEST_RULE if p["proof"] == "test" else words.NO_TEST_RULE)
        a["told"] = True
        self.book.save()
        reply = await self.say(s, text)
        a.setdefault("said", clip(reply, 400))  # a fix round's reply doesn't describe the change
        if said := [x.strip() for x in re.findall(r"for you:[ \t]*([^\n]*)", reply.replace("*", ""), re.I) if x.strip()]:
            a["about"] = clip(said[-1], 240)
        a.pop("problems", None)
        self.stage(a, "check")

    # -- 3. does it hold
    def commit(self, a: dict, idea: dict) -> None:
        """Everything it changed as one commit on top of the version in use."""
        w = self.book.work
        git(w, "reset", "-q", "--soft", a["base"])
        git(w, "add", "-A")
        if git(w, "status", "--porcelain").strip():
            title, why = idea["title"][0].lower() + idea["title"][1:], idea["why"]
            if idea["source"] == "you" or any(p.lower() in f"{title} {why}".lower() for p in guard.personal()):
                # the repository may be public, and what the owner typed is theirs
                title, why = f"something the owner asked for ({areas()[idea['area']]['name'].lower()})", "The idea itself is only in the project on this Mac."
            git(w, "commit", "-q", "--no-verify", "-m", f"self: {title}\n\n{why}\n\nMade and tested by LumaCode itself.\nSelf-Improvement: {idea['id']}")

    async def failing_before(self) -> set[str]:
        """Tests that fail in an untouched copy too: some can't run in one."""
        p = self.book.dir / f"tests-{self.head[:12]}.json"
        if not p.exists():
            r = await trial.tests(self.book.base)
            if r["broken"]:
                raise RuntimeError(f"the tests don't run in an untouched copy: {r['broken'][:300]}")
            for old in self.book.dir.glob("tests-*.json"):
                old.unlink()
            p.write_text(json.dumps(r["failed"]))
        return set(json.loads(p.read_text()))

    async def check(self, a: dict, idea: dict) -> None:
        """The quick checks first, then every test."""
        if idea.get("setting"):
            return self.stage(a, "prove")
        w = self.book.work
        self.commit(a, idea)
        g = await asyncio.to_thread(guard.look, w, a["base"])
        a["files"], a["lines"], a["asks"], a["notes"] = g["files"], g["lines"], g["ask"], g["notes"]
        bad = [*g["fix"], *await asyncio.to_thread(guard.syntax, w, g["files"])]
        if bad:
            return self.problem(a, lines(bad))
        known = await self.failing_before()
        for files in (trial.affected(w, g["files"]), None):
            if files == []:
                continue
            r = await trial.tests(w, files)
            new = [x for x in r["failed"] if x not in known]
            if new and files is None:  # a busy Mac makes a slow test fail now and then
                again = await trial.tests(w, sorted({"tests/" + x.split("::")[0].split(".")[1] + ".py" for x in new if x.startswith("tests.")}))
                new, r["tails"] = [x for x in new if x in again["failed"]], {**r["tails"], **again["tails"]}
            if r["broken"] or new:
                return self.problem(a, (f"The tests can't run: {r['broken'][-900:]}" if r["broken"] else
                                        "\n\n".join(f"{x} fails:\n{r['tails'].get(x, '')[-900:]}" for x in new[:3])))
        self.stage(a, "prove")

    # -- 4. is it better
    async def prove(self, a: dict, idea: dict) -> None:
        proof = a["plan"]["proof"]
        if any(f.startswith("ui/") for f in a.get("files", [])) or proof == "look":
            await self.photograph(a)
        elif live.needs_restart(a.get("files", [])):
            import tempfile
            with tempfile.TemporaryDirectory(prefix="luma-boot-") as t:
                try:
                    async with trial.started(self.book.work, Path(t) / "data"):
                        pass
                except RuntimeError as e:
                    return self.problem(a, f"LumaCode doesn't start with this change: {str(e)[-900:]}")
        wrong = await {"test": self.by_test, "look": self.by_look, "work": self.by_work, "speed": self.by_measure, "tokens": self.by_measure,
                       "setting": self.by_measure, "tidy": self.by_facts}[proof](a, idea)
        if wrong:
            return self.problem(a, wrong)
        self.stage(a, "keep")

    async def by_test(self, a, idea) -> str:
        files = [f for f in a["files"] if f.startswith("tests/test_")]
        won = await trial.flips(self.book.base, self.book.work, files)
        if not won:
            return "No test fails on the old code and passes on yours, so nothing shows that the change does anything. Add one that tests the behaviour."
        a["proof"] = f"{len(won)} new {'check fails' if len(won) == 1 else 'checks fail'} on the old version and {'passes' if len(won) == 1 else 'pass'} on this one; every other test still passes."
        return ""

    async def by_facts(self, a, idea) -> str:
        old, new = await asyncio.gather(*(asyncio.to_thread(signals.code_facts, d) for d in (self.book.base, self.book.work)))
        names = {"longest": "Longest function (lines)", "lines_in_long_functions": "Lines beyond 60 in long functions", "lines": "Lines of code",
                 "public_without_docstring": "Public functions without a docstring"}
        better = [k for k in names if new[k] < old[k] - (9 if k == "lines" else 0)]
        worse = [k for k in ("longest", "lines_in_long_functions", "public_without_docstring") if new[k] > old[k]] + (["lines"] if new["lines"] > old["lines"] + 25 else [])
        if worse or not better:
            return ("The code doesn't measure better. Before and after: " + "; ".join(f"{names[k]} {old[k]} and {new[k]}" for k in names)
                    + ". Make one of these clearly better and none worse.")
        a["measures"] = [{"name": names[k], "before": f"{old[k]:,}", "after": f"{new[k]:,}"} for k in names if new[k] != old[k]]
        a["proof"] = "Every test still passes, and the code measures better."
        return ""

    async def photograph(self, a: dict) -> None:
        """The app's screens without and with the change."""
        out = self.book.dir / "trials" / a["base"][:12]
        listed = out / "screens.json"
        if not listed.exists():
            before = await trial.pictures(self.book.base, out, "before")
            listed.write_text(json.dumps(before))
        before = json.loads(listed.read_text())
        after = await trial.pictures(self.book.work, self.book.dir / "trials" / f"try-{a['idea']}", "after")
        rows = []
        for x, y in zip(before, after):
            share = await asyncio.to_thread(changed_share, x["path"], y["path"])
            if share > 0.002:
                rows.append({"label": x["label"], "before": x["path"], "after": y["path"], "share": share})
        rows.sort(key=lambda r: -r["share"])
        a["screens"], a["shots"] = rows, []
        for r in rows[:2]:
            for side in ("before", "after"):
                name = f"{a['idea']}-{len(a['shots'])}-{side}.png"
                shutil.copy(r[side], self.book.shots / name)
                a["shots"].append({"name": name, "label": f"{r['label']}, {side}"})
        if rows and rows[0]["share"] > BIG_LOOK:
            a["asks"] = a.get("asks", []) + [f"it changes a large part of the screen ({rows[0]['label']}: {rows[0]['share']:.0%})"]

    async def by_look(self, a, idea) -> str:
        if not a.get("screens"):
            return "None of the app's main screens looks different with your change. Make it show there, or check that the code is reached."
        score, why = 0, ""
        for r in a["screens"][:3]:
            n, why = await self.which(f"The screen '{r['label']}' of LumaCode, an app for giving tasks to a model on your own Mac. Only this was meant to change: {idea['title']}",
                                      r["before"], r["after"])
            score += n
            if n < 0:
                raise Drop(f"The new look was judged worse: {why}")
        if score < 1:
            raise Drop("The new look wasn't clearly better than the old one.")
        a["proof"] = f"The new screens were judged better than the old ones, whichever was shown first. {why}"
        return ""

    async def by_work(self, a, idea) -> str:
        """The same tasks with and without the change, pair after pair, until one side is clearly ahead."""
        tasks, score, n, lost, reasons = areas()[a["area"]]["tasks"], 0, 0, 0, []
        kinds = wanted(a["files"], tasks)
        while n < PAIRS and LOSE < score < WIN:
            task = kinds[n % len(kinds)]
            old = await self.one_run(a, task, n // len(kinds), "before")
            new = await self.one_run(a, task, n // len(kinds), "after")
            lost += passed(old) - passed(new)
            d, why = await self.which(old["task_text"], await picture(old), await picture(new), old.get("text"), new.get("text"))
            score, n = score + d, n + 1
            reasons += [why] if d > 0 else []
            log.info("self-improvement: %s pair %s: %+d, score %s", task, n, d, score)
            if lost >= 2:
                raise Drop(f"The results fail more checks with the change ({task}).")
        if score < WIN - (n == PAIRS):
            raise Drop(f"The results weren't clearly better: ahead by {score} after {n} comparisons.")
        a["proof"] = f"Real tasks came out better with it: ahead by {score} after {n} comparisons, with no check lost. {reasons[-1] if reasons else ''}"
        return ""

    async def by_measure(self, a, idea) -> str:
        """Time, reading or settings: three runs each way, in turns, because the Mac isn't equally fast all night."""
        tasks, setting = areas()[a["area"]]["tasks"], idea.get("setting")
        rounds: dict[str, list[dict]] = {"before": [], "after": []}
        pairs = []
        for i in range(3):
            got = {}
            for side in (("before", "after") if i % 2 == 0 else ("after", "before")):
                got[side] = [await self.one_run(a, t, i, side, fresh=True, setting=setting) for t in tasks]
                rounds[side].append(trial.measures(got[side]))
            pairs += list(zip(got["before"], got["after"]))
            if i == 1 and not better_by(rounds, a["plan"]["proof"], 0.98):
                break  # after two rounds it isn't even slightly ahead
        mean = lambda side, k: statistics.mean(r[k] for r in rounds[side])
        show = {"wall_s": ("Time for the tasks", "{:.0f} s"), "first_word_s": ("First word", "{:.1f} s"), "read_tokens": ("Text read afresh", "{:,.0f} tokens"),
                "out_tokens": ("Text written", "{:,.0f} tokens"), "checks_passed": ("Checks passed", "{:.1f}")}
        a["measures"] = [{"name": n, "before": f.format(mean("before", k)), "after": f.format(mean("after", k))} for k, (n, f) in show.items()]
        if mean("after", "checks_passed") < mean("before", "checks_passed") - 0.01:
            raise Drop("It fails checks that passed before.")
        if not better_by(rounds, a["plan"]["proof"], FASTER):
            raise Drop("The gain was too small to tell from chance: " + "; ".join(f"{m['name']} {m['before']} before, {m['after']} after" for m in a["measures"][:3]))
        worse = 0
        for old, new in pairs[:4]:
            d, _ = await self.which(old["task_text"], await picture(old), await picture(new), old.get("text"), new.get("text"))
            worse += d
        if worse < -1:
            raise Drop("It's faster, but the results were judged worse.")
        a["proof"] = f"Measured {len(rounds['after'])} times each way on {', '.join(tasks)}, with no check lost and the results no worse."
        return ""

    async def one_run(self, a: dict, task: str, n: int, side: str, fresh: bool = False, setting: dict | None = None) -> dict:
        """One real task on the old or the new version. Runs of the old one are kept, because other ideas can be compared with them too."""
        code = self.book.base if side == "before" or setting else self.book.work
        home = self.book.dir / "trials" / (a["base"][:12] if side == "before" and not fresh else f"try-{a['idea']}") / f"{task}-{n}-{side}{'-' + str(a['round']) if side == 'after' else ''}"
        if (home / "result.json").exists():
            return json.loads((home / "result.json").read_text())
        tag = f"self-{side}"
        r = (await trial.battery(code, [task], tag, setting if side == "after" else None))[0]
        shutil.rmtree(home, ignore_errors=True)
        home.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(r["folder"], home)
        shutil.rmtree(Path(r["folder"]).parent, ignore_errors=True)
        import tomllib
        listed = tomllib.loads((code / "eval" / "battery" / "tasks.toml").read_text())["task"]
        drafts = [e["text"] for e in map(json.loads, (home / "events.jsonl").read_text().splitlines()) if e.get("type") == "draft"]
        r.update(folder=str(home), task_text=next(t["prompt"] for t in listed if t["id"] == task), text=result_text(home / "work", r, drafts))
        (home / "result.json").write_text(json.dumps(r))
        return r

    async def which(self, job: str, a: str | None, b: str | None, text_a: str | None = None, text_b: str | None = None) -> tuple[int, str]:
        """Is b better than a? Asked twice with the order swapped; only an answer that stays the same counts. 1, 0 or -1."""
        taste = self.book.taste()
        votes, why = [], ""
        for first, second, t1, t2, good in ((a, b, text_a, text_b, "second"), (b, a, text_b, text_a, "first")):
            pictures = [p for p in (first, second) if p]
            parts = "They are the two pictures, in that order.\n" if len(pictures) == 2 else f"FIRST\n{clip_text(t1)}\n\nSECOND\n{clip_text(t2)}\n"
            try:
                j = checks.parse_json(await self.judge(words.WHICH.format(job=job, parts=parts, taste=("What this person chose before:\n" + lines(taste)) if taste else ""),
                                                       pictures if len(pictures) == 2 else ()))
            except ValueError:
                return 0, ""
            votes.append({good: 1, "same": 0}.get(str(j.get("better")).lower(), -1))
            why = clip(j.get("why"), 200) if votes[-1] else why
        return (votes[0], why) if votes[0] == votes[1] else (0, "")

    # -- 5. keep it, or ask
    async def keep(self, a: dict, idea: dict) -> bool:
        b, s = self.book, idea.get("setting")
        asks = list(dict.fromkeys(a.get("asks", [])))
        proof = ((a.get("proof") or "") + "".join(f" {n[0].upper()}{n[1:]}." for n in [*a.get("notes", []), *([a["partly"]] if a.get("partly") else [])])).strip()
        c = {"id": a["idea"], "idea": a["idea"], "title": idea["title"], "area": idea["area"], "what": a.get("said") or idea["what"], "proof": proof, "asks": asks,
             "about": a.get("about") or idea["why"], "measures": a.get("measures", []), "shots": a.get("shots", []), "files": a.get("files", []), "lines": a.get("lines", 0), "chat": a.get("chat"),
             "base": a["base"], "state": "waiting", "landed": 0, **({"setting": s} if s else {"ref": f"refs/heads/ready/{a['idea']}"})}
        if not s:
            git(b.work, "branch", "-f", f"ready/{a['idea']}", f"self/{a['idea']}")
        b.d["changes"] = [x for x in b.d["changes"] if x["id"] != c["id"]] + [c]
        if asks and idea.get("approved") != "made":
            await self.ask(a, idea, Ask("It's built and passed every check. It needs your yes, because " + "; ".join(asks[:3]) + ".",
                                  f"{idea['why']} {c['proof']}", "It goes live within a few minutes, or tonight if LumaCode has changed since and it has to be tested again. Undo takes it out."), c)
            return True
        b.d["attempt"] = None
        b.close(idea, "live", c["proof"] or "It passed.")
        await self.go_live(c)
        return True

    # ---- going live ---------------------------------------------------------------------------
    async def go_live(self, c: dict) -> None:
        """Put a finished change into the LumaCode in use. If it can't be done now, it's tried again the next night."""
        s = c.get("setting")
        restarts = not s and live.needs_restart(c["files"])
        try:
            if restarts and self.others():
                raise live.CantNow("A chat was working, and this needs a restart.")
            if s:
                known = next((m.get("sampling") or {} for m in models.listed() if m["id"] == s["id"]), {})
                c["old_setting"] = await asyncio.to_thread(live.set_sampling, s["id"], {**known, **s["sampling"]})
            else:
                c["sha"] = await asyncio.to_thread(live.merge, self.repo, self.book.work, c["ref"], c["base"])
        except live.CantNow as e:
            c["blocked"] = str(e)
            self.book.close(self.book.find("ideas", c["idea"]), "waiting", str(e))
            self.told(f"Ready, but not live yet: {c['title']}. {e}")
            return
        c.update(state="live", landed=time.time())
        c.pop("blocked", None)
        self.told(f"Live: {c['title']}. {c['proof']}", "landed")
        if restarts:
            await self.restart(c["sha"], c["id"], "live")

    async def restart(self, sha: str, change: str, why: str) -> None:
        """revive.py ends this process; what comes after this line happens in the next one, in arrive()."""
        self.book.save()
        await asyncio.to_thread(live.restart, self.repo, sha, change, why)
        await asyncio.sleep(120)
        raise RuntimeError("LumaCode wasn't restarted")

    async def arrive(self) -> None:
        """After a restart of its own: see how it went."""
        for _ in range(300):
            r = live.landing()
            if not r or r["state"] != "starting":
                break
            await asyncio.sleep(1)
        if not r:
            return
        c = self.book.find("changes", r["change"])
        if c and r["state"] == "returned":
            c["state"] = "returned" if r["why"] == "live" else "live"
            self.told(f"Taken back: {c['title']}. LumaCode didn't start with it: {clip(r.get('error'), 200)}")
            if r["why"] == "live" and (idea := self.book.find("ideas", c["idea"])):
                self.book.close(idea, "dropped", f"LumaCode didn't start with it: {clip(r.get('error'), 160)}")
                if t := self.book.d.get("tonight"):
                    t["landed"] = max(0, t["landed"] - 1)
        live.LANDING.unlink(missing_ok=True)
        self.book.save()

    async def approved(self) -> bool:
        """Finished changes that wait only for the right moment: the owner said yes, or the folder wasn't clean."""
        for c in self.book.d["changes"]:
            idea = self.book.find("ideas", c["idea"])
            if c["state"] != "waiting" or not idea or not (c.get("blocked") or idea.get("approved") == "made") or self.others():
                continue
            if not c.get("setting") and c["base"] != self.head:  # LumaCode moved on: put the change on top of it and test again
                try:
                    git(self.book.work, "checkout", "-q", "-f", "-B", f"self/{c['idea']}", c["ref"])
                    git(self.book.work, "rebase", "-q", self.head)
                except RuntimeError:
                    subprocess.run(["git", "-C", str(self.book.work), "rebase", "--abort"], capture_output=True)
                    c["state"] = "undone"
                    idea.update(tries=0, approved="yes")
                    self.book.close(idea, "open", "LumaCode changed underneath it, so it has to be built again.")
                    idea["next"] = True
                    return True
                r, known = await trial.tests(self.book.work), await self.failing_before()
                if r["broken"] or set(r["failed"]) - known:
                    c["state"] = "undone"
                    idea.update(tries=0, approved="yes")
                    self.book.close(idea, "open", "It no longer passes on top of the newer version, so it has to be built again.")
                    idea["next"] = True
                    return True
                git(self.book.work, "branch", "-f", f"ready/{c['idea']}", "HEAD")
                c["base"] = self.head
            c.pop("blocked", None)
            self.book.close(idea, "live", c["proof"] or "It passed.")
            await self.go_live(c)
            return True
        return False

    # ---- finding ideas --------------------------------------------------------------------------
    async def study(self, name: str) -> None:
        """Read the web on one of the area's questions. Lessons from pages it never opened are thrown out."""
        b, area = self.book, areas()[name]
        asked = b.d.setdefault("asked_web", {})
        question, asked[name] = area["study"][asked.get(name, 0) % len(area["study"])], asked.get(name, 0) + 1
        b.d["studied"][name] = time.time()
        b.save()
        known, desk = models.listed(), b.root / "reading"
        desk.mkdir(exist_ok=True)
        tune = "setting" in area["proof"]
        a = {"area": name, "title": f"Reading: {question[:60]}"}
        b.d["reading"] = {"title": question, "area": name, "since": time.time()}
        try:
            s = await self.new_chat(a, a["title"], desk)
            b.d["reading"]["chat"] = s.id
            said = await self.say(s, words.STUDY.format(
                question=question, area=area["name"], goal=area["goal"],
                hint=area["hint"] + (words.MODELS_NOTE.format(models=lines(f"{m['id']}: {m.get('sampling') or 'the server decides'}" for m in known)) if tune else ""),
                known=lines(x[2:200] for x in b.lessons(name).splitlines() if x.startswith("- "))[:2000], history=lines(titles(b, name)),
                setting=words.SETTING if tune else ""))
            j = await self.json_from(s, said)
        finally:
            b.d["reading"] = None
        seen = opened(s.events)
        rows = [r for r in j.get("lessons") or [] if isinstance(r, dict) and bare(r.get("source")) in seen]
        n = b.learn(name, rows)
        new = []
        for x in (j.get("ideas") or [])[:3]:
            if not isinstance(x, dict) or bare(x.get("link")) not in seen:
                continue
            setting = live.clean_setting(x.get("setting"), known) if tune else None
            if tune and not setting:
                continue
            new.append(b.add_idea(x.get("title", ""), name, x.get("why", ""), x.get("what", ""), "web", [x["link"]], x.get("gain", 3), x.get("sure", 3), x.get("effort", 2), setting=setting))
        self.told(f"Read about {area['name'].lower()}: {n} lessons, {sum(bool(x) for x in new)} ideas. {question}")

    async def think(self, name: str) -> None:
        """Ideas from the numbers and the code, without the web."""
        b, area = self.book, areas()[name]
        b.d["studied"][name] = time.time()
        b.d["reading"] = {"title": f"Looking for ideas: {area['name']}", "area": name, "since": time.time()}
        use = await asyncio.to_thread(signals.real_use)
        try:
            j = checks.parse_json(await self.judge(words.THINK.format(
                area=area["name"], goal=area["goal"], hint=area["hint"], signals=signals.told(name, b.work, use) or "Nothing for this area.",
                files=signals.file_map(b.work, area["files"]), history=lines(titles(b, name)), taste=lines(b.taste()),
                proofs="; ".join(words.PROOFS[p].format(tasks=", ".join(area["tasks"])) for p in area["proof"] if p in words.PROOFS))))
        except ValueError:
            j = {}
        finally:
            b.d["reading"] = None
        new = [b.add_idea(x.get("title", ""), name, x.get("why", ""), x.get("what", ""), "signals", (), x.get("gain", 3), x.get("sure", 3), x.get("effort", 2))
               for x in (j.get("ideas") or [])[:4] if isinstance(x, dict)] if "setting" not in area["proof"] else []
        self.told(f"Looked for ideas: {area['name'].lower()}, {sum(bool(x) for x in new)} new.")

    # ---- the model ------------------------------------------------------------------------------
    async def new_chat(self, a: dict, title: str, folder: Path):
        s = self.d.create(str(folder), title)
        s.meta["self"] = True
        s.save()
        a["chat"], self.chat = s.id, s
        self.book.save()
        return s

    async def old_chat(self, a: dict):
        self.chat = self.d.sessions.get(a["chat"])
        if not self.chat:
            raise Again("Its chat is gone.")
        return self.chat

    async def judge(self, prompt: str, images=()) -> str:
        """checks.ask, thinking as long as the chosen effort allows."""
        if self.book.d["effort"] == "xhigh":
            return await checks.ask(prompt, images, effort="xhigh", max_tokens=16000, timeout=900)
        return await checks.ask(prompt, images)

    async def say(self, s, text: str) -> str:
        """One message and the model's whole reply."""
        if self.book.d["effort"] == "xhigh":
            s.meta["reasoning_effort"] = "xhigh"
        else:
            s.meta.pop("reasoning_effort", None)
        await s.submit(text)
        w = s.worker
        try:
            await asyncio.wait_for(asyncio.shield(w), TURN * 60)
        except asyncio.TimeoutError:
            await s.stop()
            await asyncio.wait({w}, timeout=30)
            raise Again(f"The model worked on one step for over {TURN} minutes.") from None
        except asyncio.CancelledError:
            await s.stop()
            raise
        if s.meta.get("error"):
            raise RuntimeError(s.meta["error"])
        return getattr(s, "reply", "") or ""

    async def json_from(self, s, said: str) -> dict:
        for last in (False, True):
            with contextlib.suppress(ValueError):
                return checks.parse_json(said[max(0, said.rfind("```json")):] if "```json" in said else said)
            if not last:
                said = await self.say(s, words.JSON_ONLY)
        raise Again("The model didn't answer in a form that could be used.")


# ---- small helpers -------------------------------------------------------------------------------
def lines(rows) -> str:
    return "\n".join(f"- {r}" for r in rows) or "- nothing yet"


def titles(b: Book, area: str) -> list[str]:
    return [x["title"] for x in b.open_ideas(area)] + b.history(area, 20)


def charter(root: Path) -> str:
    """The parts of the charter a plan needs; the owner may have rewritten it."""
    try:
        return (root / "CHARTER.md").read_text().split("\n", 1)[1].strip()[:3500]
    except (OSError, IndexError):
        return ""


def clip_text(t: str | None, n: int = 6000) -> str:
    return (t or "(nothing was made)")[:n]


def bare(url) -> str:
    """An address without what differs between two ways of writing it."""
    return re.sub(r"^https?://(www\.)?|[#?].*$|/+$", "", str(url or "").strip().lower())


def opened(events: Path) -> set[str]:
    """The pages a chat really opened."""
    out = set()
    for line in events.read_text().splitlines():
        try:
            u = json.loads(line).get("update") or {}
        except ValueError:
            continue
        if isinstance(u.get("rawInput"), dict) and (url := u["rawInput"].get("url")) and u.get("status") != "failed":
            out.add(bare(url))
    return out - {""}


def passed(r: dict) -> int:
    return sum(bool(c["ok"]) for c in r.get("checks") or [])


def wanted(files: list[str], tasks: list[str]) -> list[str]:
    """Of an area's tasks, those a change can reach: a changed deck guide shows in decks, not in emails."""
    hits = {"deck": "deck-proposal", "slides": "deck-proposal", "doc": "doc-memo", "email": "email-reply", "drafts": "email-reply", "study": "study-page",
            "webapp": "web-app", "appcheck": "web-app", "research": "research-brief"}
    found = {t for f in files for w, t in hits.items() if re.search(rf"(?:^|/){w}(?:[./]|$)", f)}
    everywhere = any(f.startswith("prompts/") or f in ("lumacode/mcp_http.py", "lumacode/crafts.py", "lumacode/office/theme.py") for f in files)
    return tasks if everywhere or not found & set(tasks) else [t for t in tasks if t in found]


def better_by(rounds: dict, proof: str, share: float) -> bool:
    """Whether the runs with the change beat those without, by enough and beyond the usual spread."""
    k = "read_tokens" if proof == "tokens" else "wall_s"
    old, new = [r[k] for r in rounds["before"]], [r[k] for r in rounds["after"]]
    if proof == "setting" and statistics.mean(r["checks_passed"] for r in rounds["after"]) > statistics.mean(r["checks_passed"] for r in rounds["before"]) + 0.5:
        return statistics.mean(new) <= statistics.mean(old) * 1.1
    return statistics.mean(new) <= statistics.mean(old) * share and (share > 0.95 or max(new) < statistics.mean(old))


def changed_share(a: str, b: str) -> float:
    """How much of a picture is different."""
    from PIL import Image, ImageChops
    x, y = Image.open(a).convert("L"), Image.open(b).convert("L")
    if x.size != y.size:
        return 1.0
    dots = ImageChops.difference(x, y).point(lambda v: 255 if v > 12 else 0)
    return dots.histogram()[255] / (x.width * x.height)


def result_text(work: Path, r: dict, drafts: list[str]) -> str:
    """What a task made, when that's text."""
    if drafts:
        return drafts[-1]
    for n in r.get("outputs") or []:
        if n.endswith((".md", ".txt")) and (work / n).is_file():
            return (work / n).read_text(errors="replace")
    return r.get("reply") or ""


async def picture(r: dict) -> str | None:
    """What a task made, as one picture: its slides or pages, or the page opened in a browser."""
    folder = Path(r["folder"])
    if (folder / "sheet.png").exists():
        return str(folder / "sheet.png")
    page = next((folder / "work" / n for n in r.get("outputs") or [] if n.endswith(".html")), None)
    if not page or not page.is_file():
        return None
    shot = folder / "page.png"
    if not shot.exists():
        try:
            await asyncio.to_thread(trial.used, page, shot)
        except Exception as e:
            log.info("no picture of %s: %s", page, e)
            return None
    return str(shot)
