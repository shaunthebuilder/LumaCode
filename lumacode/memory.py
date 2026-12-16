"""Memory layers: global profile, project card, task state, episodic log, proposals.

The harness writes memory; the model only proposes one-line entries through the
luma `remember` MCP tool (gateway /s/{sid}/mcp). Proposals land in <project>/.luma/proposals.md, and those about the
user in profile-proposals.md beside the profile. Lines for Decisions, Rejected and profile need the user's yes (a card in
the chat, Settings > Memory, or luma memory accept); other sections are promoted into state.md when the next session starts.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
from pathlib import Path

from .config import APPROVAL_SECTIONS, PROFILE, PROFILE_EXAMPLE, STATE_SECTIONS

MAX_LINE = 300
VALID_SECTIONS = set(STATE_SECTIONS) | {"profile"}
# Names the model reaches for that mean an existing section.
SECTION_ALIASES = {"facts": "Gotchas", "notes": "Gotchas", "learnings": "Gotchas", "todo": "Next",
                   "tasks": "Next", "status": "Now", "plan": "Next", "preferences": "profile"}


def now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def hdir(project: str | Path) -> Path:
    d = Path(project) / ".luma"
    d.mkdir(parents=True, exist_ok=True)
    return d


def ensure_project(project: str | Path, title: str = "") -> None:
    d = hdir(project)
    card = d / "project.md"
    if not card.exists():
        card.write_text(
            f"# Project: {title or Path(project).name}\n\n## Goal\n- {title or 'Not set yet.'}\n\n"
            "## Conventions\n- Plain prose, no em dashes.\n\n## Key files\n\n## Decisions\n")
    st = d / "state.md"
    if not st.exists():
        st.write_text(f"# STATE: {Path(project).name} (created {now()[:10]})\n" +
                      "".join(f"## {s}\n" for s in STATE_SECTIONS))
    for name in ("log.md", "proposals.md"):
        (d / name).touch()
    _exclude_from_git(project)


def _exclude_from_git(project: str | Path) -> None:
    # Hide .luma from git status via .git/info/exclude; .gitignore is the owner's.
    try:
        ex = Path(project) / ".git" / "info" / "exclude"
        if not ex.parent.parent.is_dir():
            return
        lines = ex.read_text().splitlines() if ex.exists() else []
        if ".luma/" not in lines:
            ex.write_text("\n".join(lines + [".luma/"]) + "\n")
    except OSError:
        pass


# ---- validation and proposals ----------------------------------------------
class MemoryError_(ValueError):
    pass


def normalise_section(section: str) -> str:
    s = (section or "").strip()
    for v in VALID_SECTIONS:
        if v.lower() == s.lower():
            return v
    alias = SECTION_ALIASES.get(s.lower())
    if alias:
        return alias
    raise MemoryError_(f"unknown section {section!r}; use one of {sorted(VALID_SECTIONS)}")


def validate_line(line: str) -> str:
    if not isinstance(line, str):
        raise MemoryError_("line must be a string")
    if "\n" in line.strip() or "\r" in line:
        raise MemoryError_("one line only")
    line = line.strip().lstrip("-* ").strip()
    if not line:
        raise MemoryError_("empty line")
    if len(line) >= MAX_LINE:
        raise MemoryError_(f"line is {len(line)} chars; limit is {MAX_LINE - 1}")
    return line


def _key(line: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", line.lower()).strip()


PROP_RE = re.compile(r"^- \[(?P<id>[0-9a-f]{6})\] \[(?P<status>[a-z-]+)\] \((?P<section>[A-Za-z]+)\) (?P<line>.*)$")


def _prop_file(project: str | Path | None) -> Path:
    """None: facts about the user. They wait beside the profile, so they outlive the chat that noted them."""
    return hdir(project) / "proposals.md" if project else PROFILE.with_name("profile-proposals.md")


def read_proposals(project: str | Path | None) -> list[dict]:
    p = _prop_file(project)
    out = []
    for l in p.read_text().splitlines() if p.exists() else []:
        m = PROP_RE.match(l)
        if m:
            out.append(m.groupdict())
    return out


def _write(p: Path, text: str) -> None:
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, p)


def _write_proposals(project: str | Path | None, props: list[dict]) -> None:
    p = _prop_file(project)
    p.parent.mkdir(parents=True, exist_ok=True)
    _write(p, "".join(f"- [{x['id']}] [{x['status']}] ({x['section']}) {x['line']}\n" for x in props))


def existing_lines(project: str | Path, section: str) -> set[str]:
    if section == "profile":
        text = PROFILE.read_text() if PROFILE.exists() else ""
    else:
        text = (hdir(project) / "state.md").read_text()
    return {_key(l) for l in text.splitlines() if l.strip().startswith("-")}


OPEN = ("pending", "needs-approval")
CHAT_OWN = {"Goal", "Now", "Next", "Run"}  # about the work at hand, so no use to another chat


def propose(project: str | Path, section: str, line: str, chat: bool = False) -> dict:
    """Note one line for later. `chat`: the chat has no folder of the user's, so nothing in its own folder would ever
    reach another chat; a lasting fact goes to the profile instead. "message" tells the model what really happened."""
    section = normalise_section(section)
    line = validate_line(line)
    if chat and section not in CHAT_OWN:
        section = "profile"
    home = None if section == "profile" else project
    k = _key(line)
    if k in existing_lines(project, section):
        return {"ok": True, "duplicate": True, "message": "already saved"}
    props = read_proposals(home)
    for x in props:
        if _key(x["line"]) == k and x["section"] == section:
            if x["status"] in OPEN:
                return {"ok": True, "duplicate": True, "message": "already noted" if x["status"] == "pending" else
                        "not saved yet: the user was already asked and hasn't answered. Don't say it's saved"}
            if x["status"] == "rejected":
                return {"ok": True, "duplicate": True, "message": "not saved: the user said no to remembering this before. Tell them so"}
    pid = hashlib.sha1(f"{section}:{line}".encode()).hexdigest()[:6]
    status = "needs-approval" if section in APPROVAL_SECTIONS else "pending"
    props = [x for x in props if x["id"] != pid] + [{"id": pid, "status": status, "section": section, "line": line}]
    _write_proposals(home, props)
    where = "everywhere" if home is None else "chat" if chat else "folder"
    message = ("not saved yet: a card in the chat now asks the user whether to remember it. Don't say it's saved; say they can press Remember"
               if status == "needs-approval" else "kept for this chat only; other chats won't see it" if where == "chat"
               else "saved for later chats in this folder")
    return {"ok": True, "id": pid, "status": status, "section": section, "line": line, "where": where, "message": message}


def add_to_profile(line: str) -> None:
    text = PROFILE.read_text().rstrip() if PROFILE.exists() else "# Profile"
    if "\n## Remembered\n" not in text + "\n":
        text += "\n\n## Remembered"
    head, tail = text.split("\n## Remembered", 1)
    rest = tail.split("\n## ", 1)  # under its own heading, above any the user put after it
    PROFILE.parent.mkdir(parents=True, exist_ok=True)
    _write(PROFILE, head + "\n## Remembered" + rest[0].rstrip() + f"\n- {line}\n" + ("\n## " + rest[1] + "\n" if len(rest) > 1 else ""))


def _append_to_state(project: str | Path, section: str, line: str) -> None:
    if section == "profile":
        add_to_profile(line)
        return
    st = hdir(project) / "state.md"
    lines = st.read_text().splitlines()
    try:
        i = lines.index(f"## {section}")
    except ValueError:
        lines.append(f"## {section}")
        i = len(lines) - 1
    j = i + 1
    while j < len(lines) and not lines[j].startswith("## "):
        j += 1
    lines.insert(j, f"- {line}")
    st.write_text("\n".join(lines) + "\n")


def resolve(project: str | Path | None, pid: str, accept: bool, chat: bool = False) -> dict:
    props = read_proposals(project)
    for x in props:
        if x["id"] == pid and x["status"] in OPEN:
            section = "profile" if project is None or (chat and x["section"] not in CHAT_OWN) else x["section"]
            if accept and _key(x["line"]) not in existing_lines(project, section):
                _append_to_state(project, section, x["line"])
            x["status"] = "accepted" if accept else "rejected"
            _write_proposals(project, props)
            return x
    raise MemoryError_(f"no open proposal {pid}")


def _notes(text: str) -> list[dict]:
    out, section = [], ""
    for l in re.sub(r"<!--.*?-->", "", text, flags=re.S).splitlines():
        if l.startswith("## "):
            section = l[3:].strip()
        elif l.startswith("- ") and l[2:].strip():
            out.append({"section": section, "line": l[2:].strip()})
    return out


def about() -> list[dict]:
    """What every chat knows about the user, without the example's placeholders."""
    blank = {x["line"] for x in _notes(PROFILE_EXAMPLE.read_text())} if PROFILE_EXAMPLE.exists() else set()
    return [x for x in _notes(PROFILE.read_text() if PROFILE.exists() else "") if x["line"] not in blank]


def folder_notes(project: str | Path) -> list[dict]:
    """The lasting lines of a folder; Goal, Now and Next are the harness's own and change every turn."""
    st = Path(project) / ".luma" / "state.md"
    return [x for x in _notes(st.read_text()) if x["section"] not in ("Goal", "Now", "Next")] if st.is_file() else []


def forget(project: str | Path | None, section: str, line: str) -> None:
    p = Path(project) / ".luma" / "state.md" if project else PROFILE
    lines, here = p.read_text().splitlines() if p.is_file() else [], ""
    for i, l in enumerate(lines):
        if l.startswith("## "):
            here = l[3:].strip()
        elif here == section and l.startswith("- ") and l[2:].strip() == line:
            del lines[i]
            _write(p, "\n".join(lines) + "\n")
            return
    raise MemoryError_("that line isn't there any more")


def promote_auto(project: str | Path) -> int:
    """At session start: move 'pending' (non-approval) proposals into state.md."""
    n = 0
    for x in read_proposals(project):
        if x["status"] == "pending":
            resolve(project, x["id"], True)
            n += 1
    return n


# ---- episodic log and context file ----------------------------------------
def log(project: str | Path, text: str) -> None:
    with open(hdir(project) / "log.md", "a") as f:
        f.write(f"- {now()} {text.strip()}\n")


CHAT_MARK = "<!-- this chat -->"  # the gateway sends what follows as its own message (gateway.shared_first)


def build_context(project: str | Path, startup: str = "", about: bool = True) -> str:
    """Frozen per session. What every chat shares comes first (the profile), then the mark, then this chat's own:
    date and folder (startup), project card, state. The order lets a new chat reuse the last one's prompt cache.
    about=False leaves the profile out, for chats that aren't the user's."""
    d = hdir(project)
    parts = ["# Harness memory (frozen for this session; changes apply next session)\n",
             "To record a fact for later sessions, call the `remember` tool with a state "
             "section (profile for facts about the user) and one line, and tell the user only what its answer says: "
             "some facts wait for their yes. Never edit .luma/ files directly.\n",
             "When you need the user's input, stop and ask one short question in your reply.\n"]
    if about and PROFILE.exists():
        parts.append("## User profile\n" + PROFILE.read_text().strip() + "\n")
    parts.append(CHAT_MARK + "\n" + startup)
    parts.append("## Project card\n" + (d / "project.md").read_text().strip() + "\n")
    parts.append("## Task state\n" + (d / "state.md").read_text().strip() + "\n")
    return "\n".join(parts)


def section_first(project: str | Path, section: str) -> str:
    lines = (hdir(project) / "state.md").read_text().splitlines()
    try:
        i = lines.index(f"## {section}")
    except ValueError:
        return ""
    for l in lines[i + 1:]:
        if l.startswith("## "):
            break
        if l.strip().startswith("-"):
            return l.strip().lstrip("- ").strip()
    return ""


# ---- harness-written task state ---------------------------------------------
# The model almost never calls `remember` (2 of 57 sessions did), so LumaCode itself keeps Goal, Now and Next
# current at the end of every turn. Lines the model proposed in other sections are left alone.
OUTCOME = {"end_turn": "Finished", "cancelled": "Stopped by the user", "max_turn_requests": "Hit the step limit",
           "max_tokens": "Ran out of room in one reply", "refusal": "Refused"}
PLAN_TAG = "plan: "
LATEST_TAG = "Latest request: "


def _one_line(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _first_sentence(text: str) -> str:
    text = re.sub(r"[`*_#>\[\]]|\(\S+\)", "", text or "")  # drop markdown and link targets
    m = re.search(r"(.+?[.!?])(\s|$)", re.sub(r"\s+", " ", text).strip())
    return m.group(1) if m else text


def _set_section(project: str | Path, section: str, lines: list[str], keep=lambda l: False) -> None:
    st = hdir(project) / "state.md"
    old = st.read_text().splitlines()
    try:
        i = old.index(f"## {section}")
    except ValueError:
        old.append(f"## {section}")
        i = len(old) - 1
    j = i + 1
    while j < len(old) and not old[j].startswith("## "):
        j += 1
    kept = [l for l in old[i + 1:j] if l.strip() and keep(l)]
    st.write_text("\n".join(old[:i + 1] + kept + [f"- {l}" for l in lines] + old[j:]) + "\n")


SKIP_DIRS = {"node_modules", ".build", "build", "dist", "venv", ".venv", "__pycache__", "DerivedData"}


def changed_since(project: str | Path, since: float, limit: int = 5000) -> list[str]:
    """Files in the project modified since the turn began, newest first (scripts make files the tools never see)."""
    hits, seen = [], 0
    for root, dirs, names in os.walk(project):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
        for n in names:
            seen += 1
            if seen > limit:
                break
            if n.startswith("."):
                continue
            p = os.path.join(root, n)
            try:
                m = os.stat(p).st_mtime
            except OSError:
                continue
            if m >= since:
                hits.append((m, p))
    return [p for _, p in sorted(hits, reverse=True)]


def write_turn_state(project: str | Path, goal: str, stop, reply: str = "", files=(), plan=(),
                     since: float | None = None, latest: str = "") -> None:
    """End of a turn: set Goal if empty and keep the latest request under it, overwrite Now with what happened,
    refresh Next from the unfinished plan."""
    if not section_first(project, "Goal") and goal:
        _set_section(project, "Goal", [_one_line(goal, 280)])
    if latest:
        _set_section(project, "Goal", [_one_line(LATEST_TAG + latest, MAX_LINE - 1)],
                     keep=lambda l: not l.strip().lstrip("- ").startswith(LATEST_TAG))
    root = Path(project).resolve()
    rel = []
    for f in (changed_since(project, since) if since else []) + list(files):
        try:
            p = Path(f).resolve().relative_to(root)
        except ValueError:
            p = Path(f)
        if str(p) not in rel and not str(p).startswith(".luma"):
            rel.append(str(p))
    now_line = f"{now()[:16].replace('T', ' ')} {OUTCOME.get(stop, f'Ended ({stop})')}."
    if rel:
        now_line += f" Files: {', '.join(rel[:4])}" + (f" and {len(rel) - 4} more" if len(rel) > 4 else "") + "."
    said = _first_sentence(reply)
    if said:
        now_line += f" Said: {said}"
    _set_section(project, "Now", [_one_line(now_line, MAX_LINE - 1)])
    todo = [_one_line(PLAN_TAG + e.get("content", ""), MAX_LINE - 1) for e in plan
            if e.get("status") != "completed" and e.get("content")][:5]
    _set_section(project, "Next", todo, keep=lambda l: not l.strip().lstrip("- ").startswith(PLAN_TAG))
