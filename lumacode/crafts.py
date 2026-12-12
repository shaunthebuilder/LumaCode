"""Detect which built-in craft guides a prompt needs, and build the [Harness] preamble that carries them."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from lumacode import config, skills

ORDER = ("deck", "doc", "sheet", "study", "email", "game", "webapp", "macapp", "research")
MAX_PER_PROMPT = 2
VOICE_CRAFTS = {"deck", "doc", "email"}

_WORDS = {
    "deck": r"pptx|decks?|slides?|presentations?|pitch",
    "doc": r"docx|word document|memo|reports?|proposals?|letter|policy",
    "sheet": r"xlsx?|excel|spreadsheets?|workbooks?|trackers?|gantt|pivot",
    "email": r"emails?|e-mails?|reply to|draft a reply|thread\.txt",
    "study": r"study page|quiz|revision|worksheet|exam prep|teach me|grade \d+",
    "game": r"games?|arcade|shooter|platformer|gameplay",
    "webapp": r"web app|webpage|html|artifact|dashboard",
    "macapp": r"swiftui|mac app|menu-bar|menubar|macos app",
    "research": r"research|cite|sources|latest|what changed",
}
PATTERNS = {k: re.compile(rf"\b(?:{v})\b", re.I) for k, v in _WORDS.items()}
EXT = {".pptx": "deck", ".docx": "doc", ".xlsx": "sheet", ".xlsm": "sheet", ".xls": "sheet", ".csv": "sheet", ".eml": "email", ".html": "webapp", ".swift": "macapp"}


def detect(text: str, attachments=()) -> list[str]:
    hits = {k for k, rx in PATTERNS.items() if rx.search(text or "")}
    for a in attachments or ():
        name = Path(str(a)).name.lower()
        if name == "thread.txt":
            hits.add("email")
        elif Path(name).suffix in EXT:
            hits.add(EXT[Path(name).suffix])
    if "game" in hits:  # the game guide covers the page itself; the web guide's forms and columns work against it
        hits.discard("webapp")
        if "macapp" in hits:
            hits.discard("game")
    return [k for k in ORDER if k in hits]


def body(name: str, home: Path | None = None, project: str | None = None) -> str:
    src = skills.BUILTIN / name / "SKILL.md"
    if not src.is_file():
        src = (home or config.DATA) / "skills" / name / "SKILL.md"
    _, b = skills.parse_frontmatter(src.read_text())
    b = b.strip()
    kit = src.parent / "kit"
    if project and kit.is_dir():  # tested starter files the guide tells the model to copy
        shutil.copytree(kit, Path(project) / ".luma" / "kit", dirs_exist_ok=True)
    hv = skills.home_vars(src.parent) if project else {}
    if hv:
        copied = skills.seed_home(hv.values(), project)
        b = skills.rewrite_home(b, hv.values(), project)
        names = ", ".join(f"${v}" for v in hv)
        b = (f"[Harness] In LumaCode this skill keeps its files in the project folder {project} ({names} is set to it)"
             + (f"; your settings files were copied there ({', '.join(copied)})" if copied else "")
             + ". Write nothing outside the project folder.\n\n" + b)
    return b


def load_settings(home: Path | None = None) -> dict:
    p = (home or config.DATA) / "settings.json"
    try:
        d = json.loads(p.read_text()) if p.is_file() else {}
    except (OSError, ValueError):
        d = {}
    return d if isinstance(d, dict) else {}


def save_settings(d: dict, home: Path | None = None) -> None:
    p = (home or config.DATA) / "settings.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=1))


NAMED = re.compile(r"(?:^|(?<=\s))[/@]([A-Za-z0-9_.-]+)")


def named_skills(text: str, home: Path | None = None) -> list[str]:
    """Installed skill names the text calls out as /name or @name, in order."""
    home = home or config.DATA
    reg = skills.load_registry(home)
    out = []
    for m in NAMED.finditer(text or ""):
        n = m.group(1).rstrip(".")
        if n in reg and n not in out and (home / "skills" / n / "SKILL.md").is_file():
            out.append(n)
    # A hyphenated skill name is distinctive enough to count bare ("make learning-material for ...").
    for n in reg:
        if "-" in n and n not in out and re.search(rf"(?<![\w/@-]){re.escape(n)}(?![\w-])", text or "") \
                and (home / "skills" / n / "SKILL.md").is_file():
            out.append(n)
    return out


def preamble(text: str, kind: str, done: list[str], home: Path | None = None, attachments=(),
             project: str | None = None, again=()) -> tuple[str, list[str]]:
    """Return (prefix, newly injected crafts). done is the session's already-injected list; again names guides it
    used before a restart, which the model has to be given once more."""
    named = [c for c in named_skills(text, home) if c not in done]
    # A skill the user names replaces the guides keyword detection would add (/learning-material, not study).
    auto = [] if any(c not in skills.BUILTIN_KINDS for c in named) else [c for c in detect(text, attachments)
                             if c not in done and c not in named and skills.enabled(c, kind, home)]
    picked = named + [c for c in again if c not in named]
    picked = (picked + [c for c in auto if c not in picked])[:max(MAX_PER_PROMPT, len(picked))]
    if not picked:
        return "", []
    out = "".join((f"[Harness] The user picked the {c} skill. Its full instructions are below, so don't load it or any "
                   f"other skill with the skill tool unless these instructions say to. Follow them.\n"
                   if c in named else f"[Harness] Craft guide for this task, from the {c} skill. Follow it.\n")
                  + f"{body(c, home, project)}\n[End of guide]\n\n" for c in picked)
    voice = load_settings(home).get("voice_skill")
    if isinstance(voice, str) and voice and VOICE_CRAFTS & set(picked) and skills.enabled(voice, kind, home):
        out += f"[Harness] Write all text in the owner's voice: call the skill tool with name {voice} before writing.\n\n"
    return out, picked
