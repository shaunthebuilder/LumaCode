"""Skills registry: discover Claude Code skills, judge them against the harness tools, install copies.

Never writes into ~/.claude. Installed copies live in <data home>/skills/<name>/.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from lumacode import config

# Claude Code tool -> harness tool (or an instruction, for AskUserQuestion).
MAPPING = {
    "Read": "read_file",
    "Write": "write_file",
    "Edit": "edit",
    "MultiEdit": "edit",
    "Bash": "run_shell_command",
    "Glob": "glob",
    "LS": "glob",
    "Grep": "grep_search",
    "TodoWrite": "update_plan",
    "Skill": "skill",
    "AskUserQuestion": "ask one short question in your reply",
    "WebSearch": "web_search",
    "WebFetch": "fetch_page",
}
NOT_A_TOOL = {"ask one short question in your reply"}  # always available
NO_EQUIVALENT = {"Task", "Agent", "NotebookEdit", "Artifact", "ToolSearch", "claude-in-chrome",
                 "computer-use", "Monitor", "Cron", "ScheduleWakeup"}
# Ordinary English words: only matched as `Word` or "Word tool".
PROSE_WORDS = {"Read", "Write", "Edit", "Task", "Agent", "Skill", "Monitor", "Cron", "Artifact"}
HARNESS_TOOLS = frozenset({"read_file", "write_file", "edit", "glob", "grep_search", "run_shell_command",
                           "skill", "update_plan", "remember"})
TEXT_SUFFIXES = {".md", ".txt", ".py", ".sh", ".js", ".ts", ".json", ".yaml", ".yml", ".toml", ""}


def tokens(text: str) -> int:
    """Rough token estimate (4 chars per token)."""
    return (len(text) + 3) // 4


# ---------- frontmatter ----------

def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Minimal YAML frontmatter: scalars, quoted strings, >/| blocks, inline and dash lists."""
    if not text.startswith("---"):
        return {}, text
    lines = text.split("\n")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        return {}, text
    meta: dict = {}
    key = None
    for line in lines[1:end]:
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if m:
            key, val = m.group(1), m.group(2).strip()
            if val in (">", "|", ">-", "|-", ""):
                meta[key] = ""
            elif val.startswith("[") and val.endswith("]"):
                meta[key] = [v.strip().strip("'\"") for v in _split_top(val[1:-1])]
            else:
                meta[key] = _unquote(val)
        elif key and line.strip():
            s = line.strip()
            if s.startswith("- "):
                cur = meta[key] if isinstance(meta[key], list) else []
                meta[key] = cur + [_unquote(s[2:].strip())]
            elif isinstance(meta[key], str):
                meta[key] = (meta[key] + " " + s).strip()
    return meta, "\n".join(lines[end + 1:])


def _unquote(v: str) -> str:
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    return v


def _split_top(s: str) -> list[str]:
    """Split on commas not inside parentheses."""
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [x.strip() for x in out if x.strip()]


def parse_allowed_tools(value) -> set[str]:
    """'Bash(git:*), Read' or a list -> {'Bash', 'Read'}; mcp__x__y kept whole."""
    items = value if isinstance(value, list) else _split_top(str(value))
    names = set()
    for it in items:
        for part in (_split_top(it) if isinstance(it, str) else []):
            name = re.split(r"[\s(]", part.strip(), 1)[0]
            if name:
                names.add(name)
    return names


# ---------- scan and verdict ----------

def scan_tools(text: str) -> set[str]:
    """Claude Code tool names referenced in text."""
    found = set(re.findall(r"\bmcp__[\w-]+", text))
    for name in list(MAPPING) + sorted(NO_EQUIVALENT):
        esc = re.escape(name)
        if name in PROSE_WORDS:
            pat = rf"`{esc}`|\b{esc} tool\b"
        else:
            pat = rf"(?<![\w-]){esc}(?![\w-])"
        if re.search(pat, text):
            found.add(name)
    return found


def required_tools(meta: dict, texts: list[str]) -> set[str]:
    if meta.get("allowed-tools"):
        return parse_allowed_tools(meta["allowed-tools"])
    out: set[str] = set()
    for t in texts:
        out |= scan_tools(t)
    return out


def missing_tools(required: set[str], available=HARNESS_TOOLS) -> list[str]:
    miss = []
    for t in required:
        target = MAPPING.get(t)
        if target is None or (target not in NOT_A_TOOL and target not in available):
            miss.append(t)
    return sorted(miss)


def verdict(required: set[str], available=HARNESS_TOOLS) -> str:
    if not required:
        return "ready"
    return "incompatible" if missing_tools(required, available) else "adapted"


def header(required: set[str], install_dir: Path) -> str:
    """Short note naming only the tools this skill uses, plus where it is installed."""
    parts = [f"{t} is {MAPPING[t]}" if MAPPING[t] not in NOT_A_TOOL else f"for {t}, {MAPPING[t]}"
             for t in sorted(required) if t in MAPPING]
    lines = []
    if parts:
        lines.append("In this harness: " + ", ".join(parts) + ".")
    lines.append(f"This skill is installed at {install_dir}; relative paths resolve from there.")
    return "\n".join(lines) + "\n\n"


# ---------- discovery ----------

@dataclass
class Skill:
    name: str
    description: str
    source: str            # user | plugin | project
    path: str              # skill folder
    hash: str
    required: list[str] = field(default_factory=list)
    verdict: str = "ready"
    missing: list[str] = field(default_factory=list)
    desc_tokens: int = 0
    body_tokens: int = 0


def _text_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file()
                  and not any(part.startswith(".") for part in p.relative_to(folder).parts)
                  and p.suffix.lower() in TEXT_SUFFIXES)


def dir_hash(folder: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(q for q in folder.rglob("*") if q.is_file()):
        h.update(str(p.relative_to(folder)).encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


def load_skill(folder: Path, source: str, available=HARNESS_TOOLS) -> Skill | None:
    md = folder / "SKILL.md"
    if not md.is_file():
        return None
    text = md.read_text(errors="replace")
    meta, body = parse_frontmatter(text)
    texts = [text] + [p.read_text(errors="replace") for p in _text_files(folder) if p != md]
    req = required_tools(meta, texts)
    name = str(meta.get("name") or folder.name)
    desc = str(meta.get("description") or "")
    return Skill(name=name, description=desc, source=source, path=str(folder), hash=dir_hash(folder),
                 required=sorted(req), verdict=verdict(req, available),
                 missing=missing_tools(req, available),
                 desc_tokens=tokens(name + " " + desc), body_tokens=tokens(body))


def _has_dot(path: Path, root: Path) -> bool:
    return any(part.startswith(".") for part in path.relative_to(root).parts)


def discover(claude_home: Path | None = None, project: Path | None = None,
             available=HARNESS_TOOLS) -> list[Skill]:
    """Find skills; skip dot-dir copies; dedupe by name (first wins) and by hash."""
    claude_home = claude_home or Path.home() / ".claude"
    folders: list[tuple[Path, str]] = []
    us = claude_home / "skills"
    if us.is_dir():
        folders += [(p, "user") for p in sorted(us.iterdir()) if p.is_dir() and not p.name.startswith(".")]
    plugins = claude_home / "plugins"
    if plugins.is_dir():
        for sk in sorted(plugins.rglob("skills")):
            if sk.is_dir() and not _has_dot(sk, plugins):
                folders += [(p, "plugin") for p in sorted(sk.iterdir())
                            if p.is_dir() and not p.name.startswith(".")]
    if project:
        ps = Path(project) / ".claude" / "skills"
        if ps.is_dir():
            folders += [(p, "project") for p in sorted(ps.iterdir()) if p.is_dir() and not p.name.startswith(".")]
    out, names, hashes = [], set(), set()
    for folder, source in folders:
        s = load_skill(folder, source, available)
        if s is None or s.name in names or s.hash in hashes:
            continue
        names.add(s.name)
        hashes.add(s.hash)
        out.append(s)
    return out


# ---------- registry and install ----------

def registry_path(home: Path | None = None) -> Path:
    return (home or config.DATA) / "skills.json"


def load_registry(home: Path | None = None) -> dict:
    p = registry_path(home)
    return json.loads(p.read_text()) if p.is_file() else {}


def save_registry(reg: dict, home: Path | None = None) -> None:
    p = registry_path(home)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(reg, indent=2))


def rewrite_paths(text: str, name: str, dest: Path) -> str:
    d = str(dest)
    text = text.replace("${CLAUDE_PLUGIN_ROOT}", d).replace("${CLAUDE_SKILL_DIR}", d)
    text = text.replace("$CLAUDE_PLUGIN_ROOT", d).replace("$CLAUDE_SKILL_DIR", d)
    return re.sub(rf"(?:~|\$HOME|{re.escape(str(Path.home()))})/\.claude/skills/{re.escape(name)}(?![\w-])",
                  lambda m: d, text)


def install(skill: Skill, home: Path | None = None, available=HARNESS_TOOLS) -> Path:
    home = home or config.DATA
    if verdict(set(skill.required), available) == "incompatible":
        raise ValueError(f"{skill.name} is incompatible (missing {', '.join(skill.missing)}); adapt with Claude Code")
    dest = home / "skills" / skill.name
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(skill.path, dest, ignore=shutil.ignore_patterns(".*"))
    for p in _text_files(dest):
        try:
            t = p.read_text()
        except UnicodeDecodeError:
            continue
        new = rewrite_paths(t, skill.name, dest)
        if new != t:
            p.write_text(new)
    md = dest / "SKILL.md"
    text = md.read_text()
    _, body = parse_frontmatter(text)
    md.write_text(text[:len(text) - len(body)] + "\n" + header(set(skill.required), dest) + body.lstrip("\n"))
    reg = load_registry(home)
    prev = reg.get(skill.name, {})
    reg[skill.name] = {"source": skill.source, "source_path": skill.path, "source_hash": skill.hash,
                       "installed_hash": dir_hash(dest), "kinds": prev.get("kinds", []),
                       "adapted": (home / "skills-adapted" / skill.name).is_dir()}
    save_registry(reg, home)
    return dest


def needs_update(skill: Skill, home: Path | None = None) -> bool:
    entry = load_registry(home).get(skill.name)
    return bool(entry) and entry.get("source_hash") != skill.hash


def update(skill: Skill, home: Path | None = None, available=HARNESS_TOOLS) -> bool:
    if not needs_update(skill, home):
        return False
    install(skill, home, available)
    return True


def remove(name: str, home: Path | None = None, trash: Path | None = None) -> Path | None:
    home = home or config.DATA
    trash = trash or Path.home() / ".Trash"
    src = home / "skills" / name
    target = None
    if src.exists():
        trash.mkdir(parents=True, exist_ok=True)
        target = trash / name
        if target.exists():
            target = trash / f"{name} {time.strftime('%H.%M.%S')}"
        shutil.move(str(src), str(target))
    reg = load_registry(home)
    reg.pop(name, None)
    save_registry(reg, home)
    return target


def source_dir(name: str, original: Path, home: Path | None = None) -> Path:
    """An Opus-adapted copy in <home>/skills-adapted/<name>/ wins over the original."""
    adapted = (home or config.DATA) / "skills-adapted" / name
    return adapted if adapted.is_dir() else original


def to_dict(s: Skill) -> dict:
    return asdict(s)
