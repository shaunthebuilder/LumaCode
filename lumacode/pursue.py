"""Goal and loop in the ordinary chat (docs/PLAN-loop-in-chat.md).

A message can carry a goal (a finish line), a loop (a clock), or both. After each of the model's turns the harness
uses the result, a separate call compares it with a checklist made from the user's own messages, and whatever is
unmet goes back to the model as the next turn of the same chat. The harness decides when it's done, never the model.

State lives in the session's meta["run"], so it survives a restart. Copies of versions that work go in a private git
history in the session's folder; the project's own git is never touched.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import subprocess
import time
import uuid
from pathlib import Path

from . import checks as looking, drafts
from .checks import ask, parse_json

log = logging.getLogger("lumacode.pursue")

MIN_MINUTES, MAX_MINUTES = 5, 24 * 60
GOAL_CAP = 120          # minutes a goal without a clock may take
WRAP = 180              # seconds before the end from which the model is told to finish up
GRACE = 180             # seconds past the end a turn may take to land before it's cut off
STALE = 3               # passes in a row without progress before it stops, or moves on to other things
CLAIMS = 2              # times the builder may say "already there" before its word settles it
CRASHES, CRASH_WAIT = 3, 20  # turns in a row that may fail before the run gives up, and the pause before each retry
RESUME_GAP = 600        # a service that's back within 10 minutes carries on; after that the user presses Resume
MAX_FILES, MAX_BYTES = 3000, 200 * 1024 * 1024  # a bigger folder gets no safe copies
_DOCS = (".pptx", ".docx", ".xlsx", ".pdf")
PICTURES = 12           # slides or pages the judge is shown
_SKIP = ["node_modules/", ".venv/", "venv/", "__pycache__/", ".build/", "build/", "dist/", "DerivedData/", "attachments/",
         ".luma/", ".git/", ".DS_Store"]


class Stopped(Exception):
    """The user pressed Stop."""


# ---- what the user asked for -------------------------------------------------
def asks(sess) -> list[str]:
    """The user's messages in this chat that ask for something, in order."""
    from .gateway import go_ahead
    out: list[str] = []
    if not sess.events.exists():
        return out
    with open(sess.events) as f:
        for line in f:
            if '"type": "user"' in line[:80]:
                try:
                    t = str(json.loads(line).get("text") or "").strip()
                except ValueError:
                    continue
                if t and not go_ahead(t) and (not out or out[-1] != t):
                    out.append(t)
    return out


def asks_text(items: list[str], cap: int = 6000) -> str:
    """Numbered, the newest whole; older ones are shortened first."""
    out, left = [], cap
    for i, t in reversed(list(enumerate(items, 1))):
        t = t if len(t) <= left else t[:max(200, left)].rstrip() + " ..."
        left = max(0, left - len(t))
        out.append(f"{i}. {t}")
    return "\n".join(reversed(out))


def _turns(sess) -> list[dict]:
    """The chat so far, one entry per message from the user: what they said, what the model said back, its files."""
    turns: list[dict] = []
    if not sess.events.exists():
        return turns
    with open(sess.events, errors="replace") as f:
        for line in f:  # a long chat has tens of thousands of lines, so only the ones that matter are parsed
            head = line[:200]
            kind = next((k for k in ('"type": "user"', '"agent_message_chunk"', '"sessionUpdate": "tool_call"', '"type": "files"', '"type": "mend"')
                         if k in head), None)
            if not kind:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "user":
                names = [os.path.basename(str(a)) for a in ev.get("attachments") or []]
                turns.append({"asked": str(ev.get("text") or "").strip(), "with": names, "said": [""], "files": []})
            elif not turns:
                continue
            elif ev.get("type") == "files":
                turns[-1]["files"] += [str(x.get("path") or x.get("name") or "") if isinstance(x, dict) else str(x) for x in ev.get("files") or []]
            elif ev.get("type") == "mend":  # a check corrected the answer where it stood
                if ev.get("text") and (at := [i for i, p in enumerate(turns[-1]["said"]) if p.strip()]):
                    turns[-1]["said"][at[-1]] = str(ev["text"])
            elif (u := ev.get("update") or {}).get("sessionUpdate") == "agent_message_chunk":
                turns[-1]["said"][-1] += str((u.get("content") or {}).get("text") or "")
            elif turns[-1]["said"][-1].strip():  # a tool call: what follows is a new paragraph
                turns[-1]["said"].append("")
    for t in turns:
        t["said"] = "\n\n".join(p.strip() for p in t["said"] if p.strip())
    return turns


def _middle_out(t: str, cap: int) -> str:
    return t if len(t) <= cap else f"{t[:cap * 2 // 3].rstrip()}\n[... {len(t) - cap} characters left out ...]\n{t[-(cap // 3):].lstrip()}"


def _start(t: str, cap: int) -> str:
    return t if len(t) <= cap else t[:cap].rstrip() + " ..."


def history(sess, current: str = "", cap: int = 40_000, brief_cap: int = 8_000) -> str:
    """The conversation so far, both sides, without the message that is about to be sent. The newest turns are whole, older
    ones are cut to how each side began, and the oldest are only counted."""
    turns = _turns(sess)
    if current.strip():  # it's already saved, perhaps with others queued behind it
        for i in range(len(turns) - 1, -1, -1):
            if turns[i]["said"]:
                break
            if turns[i]["asked"] == current.strip():
                turns = turns[:i]
                break
    out, whole = [], True
    for n, t in reversed(list(enumerate(turns, 1))):
        for brief in (False, True):
            asked, said = (_start(t["asked"], 300), _start(t["said"], 300)) if brief else (_middle_out(t["asked"], 8000), _middle_out(t["said"], 8000))
            block = "User: " + (asked or "(no text)") + (f"\n(Attached: {', '.join(t['with'][:10])})" if t["with"] else "")
            if said:
                block += "\n\nYou: " + said
            if t["files"]:
                block += f"\n(Files: {', '.join(dict.fromkeys(t['files'][:20]))})"
            if brief:
                break
            if whole and len(block) <= cap:
                cap -= len(block)
                break
            whole = False
        if not whole:
            if len(block) > brief_cap:
                out.append(f"({n} earlier message{'s' if n > 1 else ''} left out)")
                break
            brief_cap -= len(block)
        out.append(block)
    return "\n\n".join(reversed(out))


def recap(said: str) -> str:
    """For a fresh Qwen Code process: it has none of the conversation."""
    if not said:
        return ""
    return ("[Harness] This chat carries on after a restart. Here is the conversation so far; a later message wins where two "
            "differ.\n\n" + said + "\n\n[Harness] That's the end of it. If you're asked about something from earlier that isn't "
            "there, say you can't see it any more. Never make up an answer, or present a new one as the old one. The work so "
            "far is in the project folder; read it before you change anything. The message to answer now:\n\n")


# ---- prompts -----------------------------------------------------------------
CHECKLIST = """Turn a request into the checklist you'd use to decide whether it's done.

THE USER'S MESSAGES, in order. Where two differ, the later one wins.
{asks}

Write 3 to 10 checks, fewer for a small request. Each is one thing a person can see, hear or count while using the result, in under 20 words. State the thing itself, not how to verify it. Cover every ask, the implied ones too. Words like "superb", "many" or "addictive" are asks: turn each into something visible or countable. Don't add features nobody asked for, and leave out anything a later message dropped or replaced.
Answer with JSON only: {{"checks": ["..."]}}"""

JUDGE = """You asked for this and are now checking what you got. Be exact: a missing feature would annoy you, and so would being told something is missing when it's there.

WHAT YOU ASKED FOR, in order. Where two messages differ, the later one wins.
{asks}

YOUR CHECKLIST
{checks}

WHAT HAPPENED WHEN IT WAS USED
{used}

WHAT THE BUILDER SAYS
{said}

{extra}THE WORK
{code}

{pictures}Look for each check in the work, the test and the pictures. A check is unmet only if you can point to what's missing or what can't work; "could be nicer" isn't unmet. One marked "met before" stays met unless something shows it broke.
Answer with JSON only:
{{"usable": true,
"unmet": [{{"check": 3, "text": "what to do about it, under 30 words", "evidence": "what shows it, under 20 words"}}],
"broken": [{{"text": "a fault outside the checklist that a person using it would hit", "evidence": "what shows it"}}],
"landed": [1]}}
"usable" is false only when a person can't use it for its main purpose at all: it won't start, it freezes, or its core action does nothing. "landed" lists the numbers from LAST ROUND that a person would now notice. Biggest effect first; at most 6 unmet and 3 broken. Empty lists are fine."""

IDEAS = """You've used the best there is of this kind, and you're deciding whether to recommend this one to a friend.

WHAT WAS ASKED FOR, in order. Where two messages differ, the later one wins.
{asks}

WHAT HAPPENED WHEN IT WAS USED
{used}

{done}THE WORK
{code}

{pictures}First pick the 5 areas that matter most for this kind of thing and score each from 1 to 10 against the best of its kind. For a game that could be look, sound, variety, progression, feel, screens; for a document argument, evidence, structure, wording, layout; for an app the main flow, look, speed, edge cases, help.
Then take the {n} weakest areas and name the one change that would lift each most. Think big: something people notice in the first minute and mention to a friend, worth ten minutes of a good builder's time. Not a finishing touch on a detail that's already there, and not a tweak of a number, colour or label. Say exactly what to build. Nothing the user ruled out.
Answer with JSON only:
{{"areas": [{{"area": "sound", "score": 4}}],
"changes": [{{"area": "sound", "text": "what to build, under 50 words", "evidence": "what shows the area is weak, under 20 words"}}]}}"""

INTRO = """

[Harness] The user switched on {mode}: work until it's really done. Each time you end your turn, the harness uses what you made, compares it with this checklist and sends you what's missing.
{checks}
Plan it with update_plan, then do all of it now, use it yourself and fix what you find.{more} The user isn't watching, so don't ask questions and don't offer next steps: when something is open, choose what serves the request best and say so at the end."""

FIX = """[Harness] I used it and compared it with what the user asked for: {met} of {total} checks are met. Still to do, biggest first:
{items}

Fix the cause of each and keep everything that works. Look before you change anything: if one is already there and works, leave it and write a line "ALREADY THERE <number>: <what you saw>". Use it yourself ({howto}) before you end your turn."""

IMPROVE = """[Harness] Everything the user asked for is there, so now make it better where it's weakest. Do these one at a time, each in full, so that a person notices it in the first minute:
{items}

Keep everything that works. If one is already there, leave it and write a line "ALREADY THERE <number>: <what you saw>". Use it yourself ({howto}) before you end your turn."""

SELF = """[Harness] Everything the user asked for is there, so now make it better. Compare it with the best of its kind, pick its three weakest areas, and lift each with one big change that a person notices in the first minute. Not finishing touches. Use it yourself before you end your turn."""

RESCUE = """[Harness] The time is up, but it can't be used yet. Fix only this, and nothing else:
{items}

Find the cause before you change anything. Use it yourself ({howto}) and see it work before you end your turn."""

WRAP_UP = "Time is nearly up: finish the change you're on, make sure it runs, then report."

_CLAIM = re.compile(r"ALREADY THERE\W{0,4}(\d+)\W{1,4}(.*)", re.I)


# ---- the harness's own eyes --------------------------------------------------
async def checklist(items: list[str], model: str | None = None) -> list[str]:
    r = parse_json(await ask(CHECKLIST.format(asks=asks_text(items)), model=model))
    out = [str(c).strip()[:200] for c in r.get("checks") or [] if str(c).strip()]
    if not out:
        raise ValueError("an empty checklist")
    return out[:10]


def work_folder(root: str, since: float) -> str:
    """Where this chat's work is: the folder its changed files share, up to the nearest one that holds a whole
    project. A folder of several games is judged on the one being worked on."""
    from . import memory
    files = [f for f in memory.changed_since(root, since)
             if Path(f).suffix.lower() in looking._CODE and "/attachments/" not in f and "/.luma/" not in f]
    if not files:
        return root
    top, cur = Path(root).resolve(), Path(os.path.commonpath([os.path.dirname(os.path.realpath(f)) for f in files]))
    while cur != top and top in cur.parents:
        if any((cur / n).exists() for n in ("index.html", "package.json", "pyproject.toml", "Package.swift", ".git")) \
                or any(cur.glob("*.html")):
            return str(cur)
        cur = cur.parent
    return root


def newest_doc(root: str, since: float) -> Path | None:
    from . import memory
    return next((Path(f) for f in memory.changed_since(root, since)
                 if f.lower().endswith(_DOCS) and "/attachments/" not in f), None)


async def look(sess, run: dict, tag: str) -> dict:
    """Use the work. Returns checks.use_project's result plus the folder, its code and any pictures."""
    root, since = os.path.realpath(sess.meta["dir"]), run["since"]
    folder = await asyncio.to_thread(work_folder, root, since)
    v = await looking.use_project(folder, run.get("check"), None, sess.dir / "shots", tag)
    v["folder"], v["pictures"] = folder, [v["sheet"]] if v.get("sheet") else []
    doc = await asyncio.to_thread(newest_doc, root, since)
    page = looking.main_html(folder) if v["sheet"] else None
    if doc and page:
        if sess.meta.get("printed", {}).get(str(doc)) != str(page):
            doc = None  # the page is the work
        else:  # the page was written to be printed: judge the PDF, not how it fits a phone
            v["printed"], v["pictures"], v["problems"] = True, [], [x for x in v["problems"] if "phone width" not in x]
            if page.stat().st_mtime > doc.stat().st_mtime + 2:
                v["problems"].append(f"{page.name} changed after {doc.name} was made, so the PDF is out of date: run pdf_build again.")
    if doc:
        from .office import renderer
        try:
            r = await asyncio.to_thread(renderer(doc.suffix)[1], doc, Path(root))
            v["pictures"] = [str(p) for p in (r.get("pngs") or [])[:PICTURES]]
            v["how"] += f" Opened {doc.name}: {len(r.get('pngs') or [])} pages or slides."
        except Exception as e:
            v["ok"] = False
            v["problems"].append(f"{doc.name} can't be opened: {str(e).splitlines()[0][:200] if str(e) else type(e).__name__}")
    v["code"] = await asyncio.to_thread(looking.source_text, folder, looking.main_html(folder))
    return v


async def judge(run: dict, items: list[str], v: dict, said: str, model: str | None = None) -> dict:
    """Compare the work with the checklist: {usable, unmet, broken, landed}, cleaned up."""
    def line(i, c):
        return f"{i}. {c['text']}" + (" (met before)" if c.get("met") else "")
    extra = ""
    if run["sent"]:
        extra += "LAST ROUND the builder was asked to:\n" + "\n".join(f"{i}. {x['text']}" for i, x in enumerate(run["sent"], 1)) + "\n\n"
    claims = [f"- {run['checks'][int(k[1:])]['text']}: {c['said']}" for k, c in run["claims"].items() if k[0] == "c"]
    if claims:
        extra += "THE BUILDER LOOKED AND SAYS THESE ARE ALREADY THERE. Check its evidence against the work:\n" + "\n".join(claims) + "\n\n"
    done = run["improved"] + run["dropped"]
    if done:
        extra += "ALREADY DONE OR SETTLED (don't repeat)\n" + "\n".join(f"- {t}" for t in done[-25:]) + "\n\n"
    text = JUDGE.format(asks=asks_text(items), checks="\n".join(line(i, c) for i, c in enumerate(run["checks"], 1)),
                        used=looking.used_text(v), said=(said or "(nothing)")[-1500 if v["code"] else -8000:], extra=extra,
                        code=v["code"] or "(no source files)",
                        pictures="The pictures show it in use, in order.\n" if v["pictures"] else "")
    r = parse_json(await ask(text, v["pictures"], model=model))

    def rows(name, cap):
        out = []
        for x in r.get(name) or []:
            if isinstance(x, dict) and str(x.get("text") or "").strip():
                out.append({"text": str(x["text"]).strip()[:300], "why": str(x.get("evidence") or "").strip()[:200], "check": x.get("check")})
        return out[:cap]
    n = len(run["checks"])
    unmet = [x for x in rows("unmet", 10) if isinstance(x["check"], int) and 1 <= x["check"] <= n]
    return {"usable": r.get("usable") is not False, "unmet": unmet, "broken": rows("broken", 3),
            "landed": [i for i in r.get("landed") or [] if isinstance(i, int) and 1 <= i <= len(run["sent"])]}


async def ideas(run: dict, items: list[str], v: dict, n: int, model: str | None = None) -> list[dict]:
    """What to improve next, in a call of its own: asked together with the checklist, it kept refining the last change."""
    done = run["improved"] + run["dropped"]
    r = parse_json(await ask(IDEAS.format(
        asks=asks_text(items), used=looking.used_text(v), n=n, code=v["code"] or "(no source files)",
        done="DONE OR TRIED ALREADY. Leave these details alone and look elsewhere:\n" + "\n".join(f"- {t}" for t in done[-25:]) + "\n\n" if done else "",
        pictures="The pictures show it in use, in order.\n" if v["pictures"] else ""), v["pictures"], model=model))
    score = {str(a.get("area")).lower(): a.get("score") for a in r.get("areas") or [] if isinstance(a, dict)}
    out, seen = [], set()
    for x in r.get("changes") or []:
        if isinstance(x, dict) and str(x.get("text") or "").strip() and (area := str(x.get("area") or "").strip().lower()) not in seen:
            seen.add(area)
            out.append({"text": str(x["text"]).strip()[:500], "why": str(x.get("evidence") or "").strip()[:200], "area": area, "score": score.get(area)})
    return out


def fresh_ideas(run: dict, got: list[dict], n: int) -> list[dict]:
    """Drop what was tried, and leave last round's areas alone while there are others."""
    old = run["dropped"] + run["improved"]
    got = [{**x, "check": None, "better": True} for x in got if x["text"] not in old]
    other = [x for x in got if x.get("area") not in run.get("areas", [])]
    return (other or got)[:n]


def fingerprint(folder: str, root: str, since: float) -> str:
    h = hashlib.sha1()
    files = looking.project_files(folder)
    doc = newest_doc(root, since)
    for p in sorted([*files, *([doc] if doc else [])]):
        try:
            h.update(str(p).encode() + b"\0" + p.read_bytes() + b"\0")
        except OSError:
            continue
    return h.hexdigest()


# ---- safe copies ---------------------------------------------------------------
def _git(sess, *args: str, timeout: float = 60) -> str:
    """Git on a private history: the project is only its work tree, so its own .git, index and branches stay as they are."""
    r = subprocess.run(["git", f"--git-dir={sess.dir / 'copies.git'}", f"--work-tree={os.path.realpath(sess.meta['dir'])}",
                        "-c", "user.name=LumaCode", "-c", "user.email=luma@localhost", "-c", "core.hooksPath=/dev/null", *args],
                       capture_output=True, text=True, timeout=timeout, errors="replace", cwd=os.path.realpath(sess.meta["dir"]))
    if r.returncode != 0:
        raise RuntimeError(f"git {args[0]}: {r.stderr.strip()[:200]}")
    return r.stdout.strip()


def _small_enough(root: str) -> bool:
    n = size = 0
    skip = {x.rstrip("/") for x in _SKIP}
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in skip]
        for f in fns:
            try:
                size += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                continue
            n += 1
        if n > MAX_FILES or size > MAX_BYTES:
            return False
    return True


def keep_copy(sess, label: str) -> str | None:
    """Commit the project as it is now; None when it's too big or git won't."""
    repo = sess.dir / "copies.git"
    try:
        if not repo.exists():
            if not _small_enough(os.path.realpath(sess.meta["dir"])):
                return None
            subprocess.run(["git", "init", "-q", "--bare", str(repo)], check=True, capture_output=True, timeout=30)
            _git(sess, "config", "core.bare", "false")
            (repo / "info").mkdir(exist_ok=True)
            (repo / "info" / "exclude").write_text("\n".join(_SKIP) + "\n")
        _git(sess, "add", "-A")
        _git(sess, "commit", "-q", "--allow-empty", "-m", label)
        return _git(sess, "rev-parse", "HEAD")
    except (OSError, RuntimeError, subprocess.SubprocessError) as e:
        log.info("no copy kept for %s: %s", sess.id, e)
        return None


def restore(sess, sha: str) -> bool:
    """Put the project back to a kept copy. What's there now is kept in the history first."""
    if keep_copy(sess, "before going back") is None:
        return False
    try:
        _git(sess, "reset", "-q", "--hard", sha)
        return True
    except (OSError, RuntimeError, subprocess.SubprocessError) as e:
        log.warning("restore failed for %s: %s", sess.id, e)
        return False


# ---- the run -------------------------------------------------------------------
def options(b: dict) -> dict | None:
    """The goal and loop switches of a request body; raises ValueError with words for the user."""
    goal, loop, m = bool(b.get("goal")), bool(b.get("loop")), b.get("minutes")
    if m is not None:
        try:
            m = float(m)
        except (TypeError, ValueError):
            raise ValueError("minutes must be a number") from None
        if not MIN_MINUTES <= m <= MAX_MINUTES:
            raise ValueError(f"give it between {MIN_MINUTES} minutes and {MAX_MINUTES // 60} hours")
    if loop and m is None:
        raise ValueError("a loop needs a time")
    if m is not None and not loop:
        raise ValueError("a time only goes with a loop")
    check = str(b.get("check") or "").strip()[:500]
    return {"goal": goal, "minutes": m, **({"check": check} if check else {})} if goal or loop else None


def live(sess) -> dict | None:
    r = sess.meta.get("run")
    return r if r and r["status"] == "running" else None


def public(run: dict | None) -> dict | None:
    from . import ultra
    if not run:
        return None
    return {k: run.get(k) for k in ("id", "status", "phase", "goal", "minutes", "started", "deadline", "ended", "pass", "why", "left", "extra")} \
        | {"checks": [{"text": c["text"], "met": c.get("met")} for c in run["checks"]], "can_restore": run["status"] == "stopped" and bool(run.get("good"))} \
        | ({"ultra": ultra.public(run["ultra"])} if run.get("ultra") else {})


async def tell(sess, **changes) -> None:
    """Save the run and show it."""
    run = sess.meta["run"]
    run.update(changes, beat=time.time())
    sess.save()
    await sess.emit("run", {"run": public(run)})


async def begin(sess, opts: dict) -> str:
    """Start a run on the message just sent. Returns what to add to that message for the model."""
    old, t = sess.meta.get("run") or {}, time.time()
    try:
        born = time.mktime(time.strptime(sess.meta["created"], "%Y-%m-%dT%H:%M:%S"))
    except (KeyError, ValueError):
        born = t
    m = opts.get("minutes")
    sess.meta["run"] = {"id": uuid.uuid4().hex[:8], "goal": opts["goal"], "minutes": m, "check": opts.get("check"),
                        "status": "running", "phase": "planning", "started": t, "deadline": t + (m or GOAL_CAP) * 60,
                        "since": born, "pass": 1, "checks": [], "asked": 0, "stale": 0, "low": None, "sent": [], "claims": {},
                        "improved": [], "dropped": [], "print": "", "good": None, "last": None, "blind": 0, "why": ""}
    awake(sess, True)
    await tell(sess)
    items = asks(sess)
    try:
        await set_checks(sess, items, old.get("checks") or [])
    except Stopped:
        raise
    except Exception as e:  # it can still work without a list; the next check tries again
        log.info("no checklist yet for %s: %s", sess.id, e)
    run = sess.meta["run"]
    root = os.path.realpath(sess.meta["dir"])
    run["print"] = await asyncio.to_thread(lambda: fingerprint(work_folder(root, born), root, born))
    await tell(sess, phase="working")
    mode = " and ".join(x for x in ("Goal" if opts["goal"] else "", "Loop" if m else "") if x)
    return INTRO.format(mode=mode, checks="\n".join(f"{i}. {c['text']}" for i, c in enumerate(run["checks"], 1)) or "(the user's messages are the checklist)",
                        more=" Once everything is there, you'll get improvements to make." if m and not opts["goal"] else "")


async def set_checks(sess, items: list[str], old: list[dict]) -> None:
    run = sess.meta["run"]
    texts = await aside(sess, sess.d.run_opts.get("checklist", checklist)(items, sess.meta.get("model")))
    was = {c["text"]: c for c in old}
    run["checks"] = [was.get(t) or {"text": t, "met": None} for t in texts]
    run["asked"], run["claims"], run["sent"], run["low"], run["stale"] = len(items), {}, [], None, 0


async def aside(sess, coro):
    """Await something that isn't the model's turn, so that Stop can end it too."""
    t = sess.aside = asyncio.ensure_future(coro)
    try:
        return await t
    except asyncio.CancelledError:
        if getattr(sess, "stop_asked", False):
            raise Stopped from None
        raise
    finally:
        sess.aside = None


def awake(sess, on: bool) -> None:
    """While a run works: keep the Mac from idling to sleep, and watch the clock."""
    p, sess.caff = getattr(sess, "caff", None), None
    if p:
        p.terminate()
    c, sess.clock = getattr(sess, "clock", None), None
    if c:
        c.cancel()
    if on:
        sess.clock = asyncio.create_task(watch_clock(sess))
        try:
            sess.caff = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass


def card_line(sess) -> str:
    """What the reminder on each model call says about the run: nothing, until the time is nearly up."""
    run = live(sess)
    return WRAP_UP if run and time.time() > run["deadline"] - min(WRAP, (run["minutes"] or GOAL_CAP) * 60 * 0.2) else ""


def key(x: dict) -> str:
    return f"c{x['check'] - 1}" if x.get("check") else "t" + re.sub(r"\W+", " ", x["text"].lower()).strip()[:80]


async def next_note(sess) -> str | None:
    """Check the work after a turn. Returns the next message for the model, None when the run is over, or "" when a
    message from the user is waiting and goes first."""
    run, model = sess.meta["run"], sess.meta.get("model")
    opt = sess.d.run_opts
    if await opt.get("power", looking.low_battery)():
        await finish(sess, "interrupted", "The battery is nearly empty. Press Resume once it's charging.")
        return None
    await tell(sess, phase="checking")
    said = "\n\n".join(x for x in (getattr(sess, "reply", "") or "", drafts.said(sess.meta)) if x)
    items = asks(sess)
    blind = ""
    if not run["checks"] or len(items) != run["asked"]:
        try:
            await set_checks(sess, items, run["checks"])
        except Stopped:
            raise
        except Exception as e:
            blind = str(e)[:150]
    # the builder looked and says some of it is there already
    for m in _CLAIM.finditer(said):
        i = int(m.group(1)) - 1
        if 0 <= i < len(run["sent"]):
            k = key(run["sent"][i])
            c = run["claims"].setdefault(k, {"times": 0, "said": ""})
            c["times"], c["said"] = c["times"] + 1, m.group(2).strip()[:300]
            if k[0] == "t" and run["sent"][i]["text"] not in run["dropped"]:
                run["dropped"].append(run["sent"][i]["text"])  # a fault or idea from outside the checklist: one look is enough
    v = await aside(sess, opt.get("look", look)(sess, run, f"pass{run['pass']}"))
    root = os.path.realpath(sess.meta["dir"])
    mark = await asyncio.to_thread(fingerprint, v["folder"], root, run["since"])
    changed, run["print"] = mark != run["print"], mark
    slower = [p for p in looking.regressions(run["last"], v) if p not in v["problems"]] if run["last"] else []
    run["last"] = {k: v.get(k) for k in ("ok", "problems", "facts", "sheet")}
    j = None
    if run["checks"]:
        for _ in range(2):
            try:
                j = await aside(sess, opt.get("judge", judge)(run, items, v, said, model))
                break
            except Stopped:
                raise
            except Exception as e:
                blind = str(e)[:150]
    run["blind"] = 0 if j else run["blind"] + 1
    j = j or {"unmet": [], "broken": [], "landed": []}

    settled = {k for k, c in run["claims"].items() if c["times"] >= CLAIMS}
    if run["blind"] == 0:
        bad = {key(x) for x in j["unmet"]}
        for i, c in enumerate(run["checks"]):
            c["met"] = f"c{i}" not in bad or f"c{i}" in settled
            if c["met"]:
                c.pop("stuck", None)
    unmet = [x for x in j["unmet"] if key(x) not in settled and not run["checks"][x["check"] - 1].get("stuck")]
    broken = [x for x in j["broken"] if x["text"] not in run["dropped"]]
    hard = [{"text": p} for p in [*v["problems"], *slower]]
    for i in j["landed"]:
        x = run["sent"][i - 1]
        if x.get("better") and x["text"] not in run["improved"]:
            run["improved"].append(x["text"])
    # an idea that was tried isn't offered twice, whether or not it landed
    run["dropped"] += [x["text"] for x in run["sent"] if x.get("better") and x["text"] not in run["improved"] + run["dropped"]]

    run["works"] = works = v["ok"] and j.get("usable", True)
    if works and (changed or not run["good"]):
        run["good"] = await asyncio.to_thread(keep_copy, sess, f"pass {run['pass']}") or run["good"]
    todo = [*hard, *unmet, *broken][:6]
    met, total = sum(1 for c in run["checks"] if c.get("met") and not c.get("stuck")), len(run["checks"])
    open_now = len(hard) + len(unmet)
    if todo:
        progress = changed and (run["low"] is None or open_now < run["low"])
        run["low"] = open_now if run["low"] is None else min(run["low"], open_now)
    else:
        progress, run["low"] = changed or run["pass"] == 1, None
    run["stale"] = 0 if progress else run["stale"] + 1

    line = (f"{'Used it' if v['how'] else 'Checked it'}: " if run["blind"] == 0 else "The check didn't work this time: ") + (
        f"{met} of {total} checks met" if run["blind"] == 0 else blind or "no reason given")
    if hard:
        line += f", {len(hard)} fault{'s' if len(hard) > 1 else ''} found"
    await sess.emit("pass", {"n": run["pass"], "text": line + ".", "items": [x["text"] for x in todo],
                             "ok": v["ok"], "met": met, "total": total, "changed": changed})

    if run["blind"] >= 2:
        return await finish(sess, "failed", f"The check failed twice, so it can't tell whether it's done ({blind}).")
    if not todo and run["blind"] == 0:
        left_out = [c["text"] for c in run["checks"] if c.get("stuck")]
        if run["goal"] or not run["minutes"]:
            if not sess.queue.empty() and time.time() < run["deadline"] - 60:  # the user just asked for more
                run["sent"], run["pass"] = [], run["pass"] + 1
                await tell(sess, phase="working")
                return ""
            return await finish(sess, "done", "Everything on the checklist is there." if not left_out else "It did what it could; some checks stayed open.")
    t, faults = time.time(), [*hard, *broken, *unmet][:6]
    if run.get("extra") and (works or t >= run["deadline"] - 60):
        return await finish(sess, "done", "Time is up." if works else f"Time is up, and it still can't be used: {faults[0]['text'] if faults else blind}")
    if t >= run["deadline"] - 60:
        if works or not faults:
            return await finish(sess, "done", "Time is up.")
        # nobody wants a result that can't be used because the clock ran out: some extra time, for that alone
        run["sent"], run["pass"], run["extra"] = faults, run["pass"] + 1, True
        await tell(sess, phase="working", deadline=t + max(300, min(1200, (run["minutes"] or GOAL_CAP) * 30)))
        return RESCUE.format(items=numbered(faults), howto=howto(v["folder"], run, items, v.get("printed", False)))
    if run["stale"] >= STALE:
        if not hard and not unmet and broken and (run["goal"] or not run["minutes"]):
            return await finish(sess, "done", "Everything on the checklist is there. A few smaller faults stayed open after three tries.")
        if hard or not (unmet or broken) or run["goal"] or not run["minutes"]:
            return await finish(sess, "stuck", f"{STALE} passes in a row brought it no further, so it stopped.")
        for x in unmet:  # a loop with time left leaves what it can't crack and works on something else
            run["checks"][x["check"] - 1].update(stuck=True, met=False)
        run["dropped"] += [x["text"] for x in broken]
        run["stale"], run["low"], todo = 0, None, hard
    better = []
    if not todo and run["blind"] == 0:
        n = 3 if run["deadline"] - time.time() > 480 else 1  # near the end there's only time for one
        await tell(sess, phase="choosing")
        try:
            better = fresh_ideas(run, await aside(sess, opt.get("ideas", ideas)(run, items, v, 3, model)), n)
        except Stopped:
            raise
        except Exception as e:
            log.info("no ideas for %s: %s", sess.id, e)
        run["areas"] = [x["area"] for x in better if x.get("area")]
        if better:
            await sess.emit("next", {"items": [x["text"] for x in better], "areas": run["areas"]})
    run["sent"], run["pass"] = todo or better, run["pass"] + 1
    await tell(sess, phase="working")
    if not run["sent"]:  # the check or the search for improvements failed: carry on without a list
        return SELF if run["blind"] == 0 else "[Harness] Use what you built, compare it with each of the user's messages, and fix what's missing or broken."
    return (FIX if todo else IMPROVE).format(
        met=met, total=total, howto=howto(v["folder"], run, items, v.get("printed", False)), items=numbered(run["sent"]))


def numbered(rows: list[dict]) -> str:
    return "\n".join(f"{i}. {x['text']}" + (f" ({x['why']})" if x.get("why") else "") for i, x in enumerate(rows, 1))


def howto(folder: str, run: dict, items: list[str], printed: bool = False) -> str:
    from . import crafts
    if run.get("check"):
        return f"`{run['check']}`"
    kinds = crafts.detect(" ".join(items))
    if printed:
        return "pdf_build, then look at every page"
    if "game" in kinds:
        return 'app_check with "play": 20'
    if looking.main_html(folder) or "webapp" in kinds:
        return "app_check with the clicks of the main flow"
    return "run it, or open the file"


async def finish(sess, status: str, why: str) -> None:
    """End the run: go back to the last version that works if the final one doesn't, and say how it went."""
    run = sess.meta["run"]
    back = False
    if status != "stopped" and not run.get("works", True) and run["good"]:
        back = await asyncio.to_thread(restore, sess, run["good"])
        if back:
            why += " The last change broke it, so it's back at the last version that works."
    awake(sess, False)
    t = time.time()
    run.update(status=status, phase=None, ended=t, why=why, left=max(0, round(run["deadline"] - t)))
    sess.save()
    mins = max(1, round((t - run["started"]) / 60))
    await sess.emit("run_end", {"status": status, "why": why, "minutes": mins, "passes": run["pass"], "restored": back, **({"ultra": True} if run.get("ultra") else {}),
                                "checks": public(run)["checks"], "improved": run["improved"][-12:],
                                "open": [c["text"] for c in run["checks"] if c.get("met") is False]})
    if show := getattr(sess, "show_files", None):
        await show(run["started"])
    await tell(sess)


async def resume(sess, minutes: float | None = None, keep_clock: bool = False) -> None:
    """Carry on a run that ended or was cut off: with the time it had left, or with more."""
    run, t = sess.meta["run"], time.time()
    if minutes:  # more time after the goal was met means: make it better
        run["minutes"], run["goal"], run["started"] = minutes, False, t
        run["deadline"] = t + minutes * 60
    elif not keep_clock:
        left = run.get("left") or 0
        run["deadline"] = t + (left if left >= 300 else 900)
    run.update(status="running", phase="checking", extra=False, stale=0, low=None, blind=0, why="", ended=None, left=None)
    awake(sess, True)
    await tell(sess)


def last_sign(sess, run: dict) -> float:
    """When the run was last seen working: its newest event, not counting the restart's own line."""
    t = run.get("beat") or run["started"]
    lines = sess.events.read_text().splitlines()[-5:] if sess.events.exists() else []
    for line in reversed(lines):
        try:
            e = json.loads(line)
            if e.get("type") != "acp_ended":
                return max(t, time.mktime(time.strptime(e["ts"][:19], "%Y-%m-%dT%H:%M:%S")))
        except (ValueError, KeyError):
            continue
    return t


async def after_restart(sess) -> bool:
    """A run that was going when the service stopped: True when it should carry on by itself."""
    run = live(sess)
    if not run:
        return False
    gap = max(0.0, time.time() - last_sign(sess, run))
    run["deadline"] += gap  # time away isn't time used
    left = run["deadline"] - time.time()
    if gap < RESUME_GAP and left > 60:
        return True
    run.update(status="interrupted", phase=None, left=max(0, round(left)), ended=time.time() - gap,
               why="LumaCode's background service stopped while it was working. Press Resume to carry on.")
    await tell(sess)
    return False


async def watch_clock(sess) -> None:
    """Cut off a turn that runs well past the end. The run then checks the result as usual."""
    while (run := live(sess)):
        left = run["deadline"] + GRACE - time.time()
        if left > 0 or run["phase"] != "working":
            await asyncio.sleep(max(1, min(left, 15)))
            continue
        if sess.acp and sess.acp_sid:
            sess.cut_off = True
            await sess.acp.notify("session/cancel", {"sessionId": sess.acp_sid})
        return
