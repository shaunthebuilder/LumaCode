"""Upkeep: LumaCode's own housekeeping, once a day, with no model involved.

It deletes only one thing by itself: temporary folders of its trial runs that nothing has touched for a day, which a run cut short (a restart, an unplugged Mac) left behind. Everything else is measured and, past a budget, put to the owner in Settings, under Upkeep: the project notes and profile that every chat reads, the skill list's tokens, and skills that aren't used, whose source is gone or that can't load. Removing any of those would change what the model knows or can do, so only the owner decides.

It never touches chats, project folders, models, settings, keys, the audit log, skills or their sources. guard.py protects this file: the self-improvement work may suggest changes to it, never make them."""
from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import tempfile
import time
from pathlib import Path

from . import skills
from .config import DATA, PROFILE, SESSIONS
from .improve import store

log = logging.getLogger(__name__)

PREFIXES = ("luma-trial-", "luma-base-", "luma-tests-", "luma-shots-", "luma-boot-", "luma-fence-")  # trial.py and work.py TemporaryDirectory prefixes
STALE_S = 24 * 3600
MAX_ITEMS, MAX_BYTES = 200, 5 * 1024**3  # a sweep bigger than this is a bug, not a day's leftovers
# Budgets for what every chat reads, against a fixed prompt of about 3,300 tokens: each part is flagged at about half that.
# On 2026-12-17 the largest notes were ~1,100 chars, the profile 1,900, the skill list ~960 tokens.
NOTES_BUDGET, PROFILE_BUDGET, INDEX_BUDGET, UNUSED_DAYS = 6000, 4000, 1500, 30
REPORT = DATA / "upkeep.json"
MEMORY, SKILLS_AT = "Settings, under Memory", "Settings, under Skills"


def _walk_stats(p: Path) -> tuple[float, int]:
    """Newest change anywhere in p and its size on disk, without following links."""
    st = p.lstat(); newest, size = st.st_mtime, st.st_blocks * 512
    if stat.S_ISDIR(st.st_mode):
        for root, dirs, files in os.walk(p, followlinks=False):
            for n in dirs + files:
                try:
                    s = os.lstat(os.path.join(root, n)); newest = max(newest, s.st_mtime); size += s.st_blocks * 512
                except OSError:
                    pass
    return newest, size


def leftovers(tmp: Path | None = None, now: float | None = None) -> list[Path]:
    """Trial temp folders and files nothing has changed for a day."""
    tmp = Path(tmp or tempfile.gettempdir()).resolve()
    data = DATA.resolve()
    if tmp == Path("/") or tmp == Path.home().resolve() or tmp == data or tmp in data.parents:
        return []  # a temp folder set to one of these is a mistake; leave everything
    now, uid, out = now or time.time(), os.getuid(), []
    for p in tmp.iterdir():
        try:
            st = p.lstat()
            if not p.name.startswith(PREFIXES) or stat.S_ISLNK(st.st_mode) or st.st_uid != uid:
                continue
            if now - _walk_stats(p)[0] > STALE_S:
                out.append(p)
        except OSError:
            continue
    return out


def sweep(paths: list[Path], tmp: Path) -> dict:
    tmp = Path(tmp).resolve()
    sizes = {p: _walk_stats(p)[1] for p in paths}
    total = sum(sizes.values())
    if len(paths) > MAX_ITEMS or total > MAX_BYTES:
        return {"removed": 0, "bytes": 0, "refused": f"{len(paths)} items and {total // 1_000_000} MB is more than a day's leftovers"}
    removed = freed = 0
    for p in paths:
        if p.parent != tmp or not p.name.startswith(PREFIXES) or p.is_symlink():
            continue  # checked again just before deleting
        try:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
            removed, freed = removed + 1, freed + sizes[p]
        except OSError as e:
            log.info("upkeep: %s: %s", p, e)
    return {"removed": removed, "bytes": freed, "refused": ""}


def _flag(kind: str, name: str, text: str, where: str) -> dict:
    return {"kind": kind, "name": name, "text": text, "where": where}


def _metas() -> list[dict]:
    out = []
    for p in SESSIONS.glob("*/meta.json"):
        try:
            m = json.loads(p.read_text())
            if isinstance(m, dict):
                out.append(m)
        except (OSError, ValueError):
            continue
    return out


def notes(folders: list[str]) -> tuple[list[dict], list[dict]]:
    """Folders whose notes and profile-of-the-project are past the budget, and the five largest."""
    flags, found = [], []
    for f in folders:
        d, chars, state = Path(f) / ".luma", 0, ""
        for n in ("state.md", "project.md"):
            try:
                t = (d / n).read_text(errors="replace")
            except OSError:
                continue
            chars += len(t)
            state = t if n == "state.md" else state
        if chars:
            found.append({"folder": f, "chars": chars, "state": state})
    found.sort(key=lambda x: -x["chars"])
    for x in found:
        if x["chars"] <= NOTES_BUDGET:
            break
        secs, name = {}, ""
        for line in x["state"].splitlines():
            if line.startswith("## "):
                name = line[3:].strip()
            secs.setdefault(name, []).append(line)
        big = max(secs, key=lambda k: sum(len(l) + 1 for l in secs[k]), default="")
        more = f" Most of it is under {big} ({sum(l.startswith('- ') for l in secs[big])} lines)." if big else ""
        flags.append(_flag("notes", x["folder"], f"The notes for {Path(x['folder']).name} are {x['chars']:,} characters, past the {NOTES_BUDGET:,} budget, and every chat there reads them.{more}", MEMORY))
    return flags, [{"folder": x["folder"], "chars": x["chars"]} for x in found[:5]]


def profile() -> list[dict]:
    try:
        n = len(PROFILE.read_text(errors="replace"))
    except OSError:
        return []
    if n <= PROFILE_BUDGET:
        return []
    return [_flag("profile", "profile", f"Your profile is {n:,} characters, past the {PROFILE_BUDGET:,} budget, and every chat reads it.", MEMORY)]


def _when(e: dict, fallback: float) -> float:
    try:
        return time.mktime(time.strptime(str(e["ts"]), "%Y-%m-%dT%H:%M:%S"))
    except (KeyError, ValueError):
        return fallback


def usage(since: float) -> dict[str, float]:
    """When each skill was last used in a chat, from chats changed since `since`."""
    last: dict[str, float] = {}
    for p in SESSIONS.glob("*/events.jsonl"):
        try:
            mt = p.stat().st_mtime
            if mt < since:
                continue
            with open(p, errors="replace") as f:
                for line in f:
                    if '"skill"' not in line and "Using the " not in line:
                        continue
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    u = e.get("update") if isinstance(e, dict) else None
                    name = None
                    if isinstance(u, dict) and (u.get("_meta") or {}).get("toolName") == "skill":
                        name = (u.get("rawInput") or {}).get("skill")
                    elif isinstance(e, dict) and e.get("type") == "notice" and str(e.get("text", "")).startswith("Using the ") and str(e["text"]).endswith(" guide"):
                        name = e["text"][len("Using the "):-len(" guide")]
                    if isinstance(name, str):
                        last[name] = max(last.get(name, 0), _when(e, mt))
        except OSError:
            continue
    return last


def skill_flags(tools=None, now: float | None = None) -> tuple[list[dict], int]:
    """Flags about skills, and the tokens the enabled ones cost in every chat."""
    now, flags = now or time.time(), []
    reg = skills.load_registry()
    found = {s.name: s for s in skills.discover(available=tools or skills.HARNESS_TOOLS)}
    on = {n for n, e in reg.items() if e.get("kinds")}
    index = sum(found[n].desc_tokens for n in on if n in found)
    if index > INDEX_BUDGET:
        flags.append(_flag("index", "skills", f"The skill list costs about {index:,} tokens in every chat, past the {INDEX_BUDGET:,} budget. Turn off skills you don't use here.", SKILLS_AT))
    for name, e in sorted(reg.items()):
        src = e.get("source_path")
        if not src or not Path(src).exists():
            flags.append(_flag("orphan", name, f"{name}: its source folder is gone. It still works from LumaCode's copy and can't be updated.", SKILLS_AT))
        home = DATA / "skills" / name
        if not home.is_dir():
            flags.append(_flag("broken", name, f"{name} is listed but its files are gone. Install it again.", SKILLS_AT))
            continue
        try:
            meta, _ = skills.parse_frontmatter((home / "SKILL.md").read_text(errors="replace"))
        except OSError:
            meta = {}
        if not (meta.get("name") and meta.get("description")):
            flags.append(_flag("broken", name, f"{name} can't load: its SKILL.md is missing or has no name or description. Install it again.", SKILLS_AT))
        for p in sorted(home.rglob("*.py")):
            if "__pycache__" in p.parts:
                continue
            try:
                compile(p.read_text(errors="replace"), str(p), "exec")
            except SyntaxError as x:
                flags.append(_flag("broken", name, f"{name} can't load: {p.name} has a syntax error on line {x.lineno}. Install it again.", SKILLS_AT))
            except (OSError, ValueError):
                continue
    born = []
    for m in _metas():
        try:
            born.append(time.mktime(time.strptime(m["created"], "%Y-%m-%dT%H:%M:%S")))
        except (KeyError, ValueError, TypeError):
            continue
    since = now - UNUSED_DAYS * 86400
    if born and min(born) <= since:  # else not enough history to say a skill is unused
        last = usage(since)
        for name, e in sorted(reg.items()):
            if e.get("source") == "user" and name in on and last.get(name, 0) < since:
                t = found[name].desc_tokens if name in found else 0
                flags.append(_flag("unused", name, f"{name} hasn't been used in a chat for {UNUSED_DAYS} days. Its description costs about {t} tokens in every chat. Remove it under Skills if you don't need it here.", SKILLS_AT))
    return flags, index


def _size(p: Path) -> int:
    try:
        return _walk_stats(p)[1]
    except OSError:
        return 0


def sizes() -> dict:
    logs = [*DATA.glob("lumad.log*"), DATA / "lumad.err.log", DATA / "audit.log", DATA / "approvals.jsonl"]
    return {"chats": _size(SESSIONS), "skills": _size(DATA / "skills") + _size(DATA / "skills-adapted"),
            "self_improvement": _size(store.FOLDER), "logs": sum(_size(p) for p in logs), "cache": _size(DATA / "cache")}


def run(tools=None, dry: bool = False, tmp: Path | None = None, now: float | None = None) -> dict:
    """One pass. With dry, nothing is deleted or written."""
    tmp = Path(tmp or tempfile.gettempdir())
    r = {"ran": time.time(), "swept": {}, "flags": [], "sizes": {}, "errors": [],
         "prompt": {"system_chars": 0, "profile_chars": 0, "index_tokens": 0, "notes": []}}

    def part(name, fn):
        try:
            fn()
        except Exception:
            log.exception("upkeep: %s failed", name)
            r["errors"].append(name)

    def clear():
        old = leftovers(tmp, now)
        if dry:
            r["would_clear"] = [str(p) for p in old]
        else:
            r["swept"] = sweep(old, tmp)

    def memory_part():
        folders = sorted({m["dir"] for m in _metas() if m.get("dir") and Path(m["dir"]).is_dir()})
        flags, r["prompt"]["notes"] = notes(folders)
        r["flags"] += flags + profile()
        try:
            r["prompt"]["profile_chars"] = len(PROFILE.read_text(errors="replace"))
        except OSError:
            pass
        mine = sorted(SESSIONS.glob("*/qwen-home/system.md"), key=lambda p: p.stat().st_mtime)
        r["prompt"]["system_chars"] = len(mine[-1].read_text(errors="replace")) if mine else 0

    def skills_part():
        flags, r["prompt"]["index_tokens"] = skill_flags(tools, now)
        r["flags"] += flags

    part("clear", clear)
    part("memory", memory_part)
    part("skills", skills_part)
    part("sizes", lambda: r.update(sizes=sizes()))
    if not dry:
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        t = REPORT.with_suffix(".tmp")
        t.write_text(json.dumps(r, indent=1))
        os.replace(t, REPORT)
        log.info("upkeep: cleared %s, %s flags, %s errors", r["swept"].get("removed", 0), len(r["flags"]), len(r["errors"]))
    return r


def last() -> dict:
    try:
        return json.loads(REPORT.read_text())
    except (OSError, ValueError):
        return {"ran": None}
