"""Memory layers: global profile, project card, task state, episodic log, proposals.

The harness writes memory; the model only proposes one-line entries through the
luma `remember` MCP tool (gateway /s/{sid}/mcp). Proposals land in <project>/.luma/proposals.md. Lines for
Decisions, Rejected and profile need the user's approval (luma memory accept);
other sections are promoted into state.md when the next session starts.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path

from .config import APPROVAL_SECTIONS, PROFILE, STATE_SECTIONS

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


def read_proposals(project: str | Path) -> list[dict]:
    p = hdir(project) / "proposals.md"
    out = []
    for l in p.read_text().splitlines() if p.exists() else []:
        m = PROP_RE.match(l)
        if m:
            out.append(m.groupdict())
    return out


def _write_proposals(project: str | Path, props: list[dict]) -> None:
    p = hdir(project) / "proposals.md"
    p.write_text("".join(f"- [{x['id']}] [{x['status']}] ({x['section']}) {x['line']}\n" for x in props))


def existing_lines(project: str | Path, section: str) -> set[str]:
    text = PROFILE.read_text() if section == "profile" and PROFILE.exists() else \
        (hdir(project) / "state.md").read_text()
    return {_key(l) for l in text.splitlines() if l.strip().startswith("-")}


def propose(project: str | Path, section: str, line: str) -> dict:
    section = normalise_section(section)
    line = validate_line(line)
    k = _key(line)
    props = read_proposals(project)
    if any(_key(x["line"]) == k and x["section"] == section and x["status"] != "rejected" for x in props) \
            or k in existing_lines(project, section):
        return {"ok": True, "duplicate": True, "message": "already recorded or proposed"}
    pid = hashlib.sha1(f"{section}:{line}".encode()).hexdigest()[:6]
    status = "needs-approval" if section in APPROVAL_SECTIONS else "pending"
    props.append({"id": pid, "status": status, "section": section, "line": line})
    _write_proposals(project, props)
    return {"ok": True, "id": pid, "status": status}


def _append_to_state(project: str | Path, section: str, line: str) -> None:
    if section == "profile":
        with open(PROFILE, "a") as f:
            f.write(f"- {line}\n")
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


def resolve(project: str | Path, pid: str, accept: bool) -> dict:
    props = read_proposals(project)
    for x in props:
        if x["id"] == pid and x["status"] in ("pending", "needs-approval"):
            if accept:
                _append_to_state(project, x["section"], x["line"])
            x["status"] = "accepted" if accept else "rejected"
            _write_proposals(project, props)
            return x
    raise MemoryError_(f"no open proposal {pid}")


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


def build_context(project: str | Path) -> str:
    """Frozen per session. Shared parts first (profile), project last (card, state)."""
    d = hdir(project)
    parts = ["# Harness memory (frozen for this session; changes apply next session)\n",
             "To record a fact for later sessions, call the `remember` tool with a state "
             "section and one line. Never edit .luma/ files directly.\n",
             "When you need the user's input, stop and ask one short question in your reply.\n"]
    if PROFILE.exists():
        parts.append("## User profile\n" + PROFILE.read_text().strip() + "\n")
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
