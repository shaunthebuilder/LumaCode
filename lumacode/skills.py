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
from lumacode.clones import clone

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


def load_skill(folder: Path, source: str, available=HARNESS_TOOLS, skill_md_only: bool = False) -> Skill | None:
    md = folder / "SKILL.md"
    if not md.is_file():
        return None
    text = md.read_text(errors="replace")
    meta, body = parse_frontmatter(text)
    # A Luma-adapted SKILL.md is the contract; the copied scripts and README may still name Claude-only tools.
    texts = [text] if skill_md_only else [text] + [p.read_text(errors="replace") for p in _text_files(folder) if p != md]
    # Built-ins are written for LumaCode's own tools; a prose word like "Task" is not a Claude Code tool here.
    req = set() if source == "builtin" else required_tools(meta, texts)
    name = str(meta.get("name") or folder.name)
    desc = str(meta.get("description") or "")
    return Skill(name=name, description=desc, source=source, path=str(folder), hash=dir_hash(folder),
                 required=sorted(req), verdict=verdict(req, available),
                 missing=missing_tools(req, available),
                 desc_tokens=tokens(name + " " + desc), body_tokens=tokens(body))


def _has_dot(path: Path, root: Path) -> bool:
    return any(part.startswith(".") for part in path.relative_to(root).parts)


def _vkey(name: str) -> tuple:
    return tuple(int(x) if x.isdigit() else -1 for x in re.split(r"[.\-+]", name))


def enabled_plugin_skill_dirs(claude_home: Path) -> list[Path]:
    """skills/ of plugins enabled in settings.json; the newest cached version wins."""
    try:
        enabled = json.loads((claude_home / "settings.json").read_text()).get("enabledPlugins") or {}
    except (OSError, ValueError):
        return []
    out = []
    for key, on in sorted(enabled.items()):
        if on is not True or "@" not in key:
            continue
        plugin, market = key.rsplit("@", 1)
        base = claude_home / "plugins" / "cache" / market / plugin
        vers = [v for v in base.iterdir() if v.is_dir() and (v / "skills").is_dir()] if base.is_dir() else []
        if vers:
            out.append(max(vers, key=lambda v: _vkey(v.name)) / "skills")
    return out


def discover(claude_home: Path | None = None, project: Path | None = None,
             available=HARNESS_TOOLS) -> list[Skill]:
    """Find skills; skip dot-dir copies; dedupe by name (first wins) and by hash."""
    claude_home = claude_home or Path.home() / ".claude"
    folders: list[tuple[Path, str]] = []
    if BUILTIN.is_dir():
        folders += [(p, "builtin") for p in sorted(BUILTIN.iterdir()) if (p / "SKILL.md").is_file()]
    us = claude_home / "skills"
    if us.is_dir():
        folders += [(p, "user") for p in sorted(us.iterdir()) if p.is_dir() and not p.name.startswith(".")]
    for sk in enabled_plugin_skill_dirs(claude_home):
        folders += [(p, "plugin") for p in sorted(sk.iterdir()) if p.is_dir() and not p.name.startswith(".")]
    if project:
        ps = Path(project) / ".claude" / "skills"
        if ps.is_dir():
            folders += [(p, "project") for p in sorted(ps.iterdir()) if p.is_dir() and not p.name.startswith(".")]
    out, names, hashes = [], set(), set()
    for folder, source in folders:
        adapted = config.DATA / "skills-adapted" / folder.name
        if source == "user" and (ADAPTED / folder.name / "SKILL.md").is_file() and (adapted / "SKILL.md").is_file():
            s = load_skill(adapted, source, available, skill_md_only=True)
        else:
            s = load_skill(folder, source, available)
        if s is None or s.name in names or s.hash in hashes:
            continue
        names.add(s.name)
        hashes.add(s.hash)
        out.append(s)
    return out


# ---------- registry and install ----------

BUILTIN = Path(__file__).parent / "builtin_skills"
BUILTIN_KINDS = {"deck": ["write"], "showcase": ["write"], "page": ["build"], "poster": ["build"], "explorable": ["build"], "doc": ["write"], "sheet": ["write"], "email": ["write"], "study": ["build"], "explainer": ["build"],
                 "webapp": ["build"], "game": ["build"], "macapp": ["build"], "research": ["research"], "design": ["build"], "CleanUp": ["build"]}


def ensure_builtins(home: Path | None = None, available=None) -> list[str]:
    """Install missing builtins, refresh changed ones in place; default kinds only on first install."""
    home = home or config.DATA
    available = available if available is not None else available_tools()
    done = []
    for folder in sorted(BUILTIN.iterdir()) if BUILTIN.is_dir() else []:
        sk = load_skill(folder, "builtin", available)
        if sk is None:
            continue
        entry = load_registry(home).get(sk.name)
        if entry and entry.get("source_hash") == sk.hash and (home / "skills" / sk.name).is_dir():
            continue
        install(sk, home, available)
        if not entry:
            reg = load_registry(home)
            reg[sk.name]["kinds"] = BUILTIN_KINDS.get(sk.name, [])
            save_registry(reg, home)
        done.append(sk.name)
    return done


ADAPTED = Path(__file__).parent / "adapted_skills"


def ensure_adapted(home: Path | None = None, claude_home: Path | None = None) -> list[str]:
    """Copy each original skill that has a Luma-adapted SKILL.md to <home>/skills-adapted/<name>/ and overwrite
    its SKILL.md with ours, when the original exists and the copy is missing or older."""
    home = home or config.DATA
    claude_home = claude_home or Path.home() / ".claude"
    done = []
    for folder in sorted(ADAPTED.iterdir()) if ADAPTED.is_dir() else []:
        ours, orig = folder / "SKILL.md", claude_home / "skills" / folder.name
        if not ours.is_file() or not (orig / "SKILL.md").is_file():
            continue
        dest = home / "skills-adapted" / folder.name
        newest = max([ours.stat().st_mtime] + [f.stat().st_mtime for f in orig.rglob("*") if f.is_file()])
        if (dest / "SKILL.md").is_file() and (dest / "SKILL.md").stat().st_mtime >= newest:
            continue
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(orig, dest, ignore=shutil.ignore_patterns("*.zip", ".git"), copy_function=clone)
        shutil.copyfile(ours, dest / "SKILL.md")
        done.append(folder.name)
    # An installed copy (home/skills/<name>) is what sessions run; refresh it when the adapted copy moved on,
    # or fixes to the original never reach a session (stress run 4, 2026-12-10). install() keeps the kinds.
    reg = load_registry(home)
    for folder in sorted(ADAPTED.iterdir()) if ADAPTED.is_dir() else []:
        dest = home / "skills-adapted" / folder.name
        entry = reg.get(folder.name)
        if not entry or not (dest / "SKILL.md").is_file():
            continue
        sk = load_skill(dest, entry.get("source", "user"), skill_md_only=True)
        if sk is not None and entry.get("source_hash") != sk.hash:
            install(sk, home)
            if folder.name not in done:
                done.append(folder.name)
    return done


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
    if skill.source != "builtin" and verdict(set(skill.required), available) == "incompatible":
        raise ValueError(f"{skill.name} is incompatible (missing {', '.join(skill.missing)}); adapt with Claude Code")
    dest = home / "skills" / skill.name
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(skill.path, dest, ignore=shutil.ignore_patterns(".*"), copy_function=clone)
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
    prev = reg.get(skill.name)
    if prev is None:  # fresh install: on in every kind whose tools it has
        from lumacode import mcp_http
        req = [] if skill.source == "builtin" else skill.required
        prev = {"kinds": [k for k in mcp_http.KINDS if kind_refusal(req, k, available) is None]}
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
    if load_registry(home).get(name, {}).get("source") == "builtin":
        raise ValueError(f"{name} is a built-in skill; disable it per kind instead of removing it")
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


# ---------- enable and placement ----------

def available_tools() -> frozenset:
    """Tools that exist: the allow-list plus the luma MCP tools."""
    from lumacode import mcp_http
    return frozenset(mcp_http.ALLOW) | frozenset(mcp_http.MCP_TOOLS)


def enabled(name: str, home: Path | None = None) -> bool:
    home = home or config.DATA
    return bool(load_registry(home).get(name, {}).get("kinds")) and (home / "skills" / name / "SKILL.md").is_file()


def kind_tools(kind: str) -> set[str]:
    from lumacode import mcp_http
    return set(mcp_http.ALLOW) | set(mcp_http.MCP_TOOLS)


def mapped(required) -> set[str]:
    return {MAPPING[t] for t in required if t in MAPPING} - NOT_A_TOOL


def kind_refusal(required, kind: str, available=None) -> str | None:
    """None if the skill may be enabled for kind, else the reason."""
    from lumacode import mcp_http
    if kind not in mcp_http.KINDS:
        return f"unknown kind {kind}"
    available = available if available is not None else available_tools()
    miss = missing_tools(set(required), available)
    if verdict(set(required), available) == "incompatible":
        return f"incompatible (missing {', '.join(miss)}); adapt with Claude Code"
    lack = sorted(mapped(required) - kind_tools(kind))
    if lack:
        return f"the {kind} kind lacks {', '.join(lack)}"
    return None


def set_kinds(name: str, kinds: list[str], home: Path | None = None, available=None) -> list[str]:
    home = home or config.DATA
    reg = load_registry(home)
    folder = home / "skills" / name
    if name not in reg or not folder.is_dir():
        raise ValueError(f"{name} is not installed")
    sk = load_skill(source_dir(name, folder, home), reg[name].get("source", "user"))
    req = sk.required if sk and reg[name].get("source") != "builtin" else []  # builtins are the harness's own
    for k in kinds:
        why = kind_refusal(req, k, available)
        if why:
            raise ValueError(f"can't enable {name} for {k}: {why}")
    reg[name]["kinds"] = sorted(set(kinds))
    save_registry(reg, home)
    return reg[name]["kinds"]


def place(qwen_home: Path, home: Path | None = None, project: str | None = None, named=()) -> list[str]:
    """Symlink the skills that are on (or named by the user) into <qwen_home>/skills (Qwen Code 0.29.7 follows symlinks).
    A skill with a home folder gets a real folder instead: links to its files plus a SKILL.md that names the project."""
    home = home or config.DATA
    dest = Path(qwen_home) / "skills"
    if dest.is_symlink() or dest.is_file():
        dest.unlink()
    elif dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    names = []
    for name, entry in sorted(load_registry(home).items()):
        src = home / "skills" / name
        if (entry.get("kinds") or name in named) and (src / "SKILL.md").is_file():
            defaults = list(home_vars(src).values()) if project else []
            if defaults:
                (dest / name).mkdir()
                for child in src.iterdir():
                    if child.name != "SKILL.md":
                        (dest / name / child.name).symlink_to(child.resolve(), target_is_directory=child.is_dir())
                (dest / name / "SKILL.md").write_text(rewrite_home((src / "SKILL.md").read_text(), defaults, project))
            else:
                (dest / name).symlink_to(src.resolve(), target_is_directory=True)
            names.append(name)
    return names


# ---- skill home folders follow the project ----------------------------------
# Claude Code skills often keep their files in a fixed home folder (the news skill: NEWS_HOME, default ~/News).
# LumaCode's sandbox only lets a task write inside its project folder, so a session points each such variable
# at the project, rewrites the folder in the skill's instructions, and copies the small settings files over.
_HOME_VAR = [
    re.compile(r"""os\.(?:environ\.get|getenv)\(\s*["']([A-Z][A-Z0-9_]*(?:HOME|DIR|ROOT))["']\s*,\s*["'](~/[^"']+)["']"""),
    re.compile(r"""\$\{([A-Z][A-Z0-9_]*(?:HOME|DIR|ROOT)):-((?:~|\$HOME)/[^}]+)\}"""),
    re.compile(r"""process\.env\.([A-Z][A-Z0-9_]*(?:HOME|DIR|ROOT))\s*\|\|\s*["'](~/[^"']+)["']"""),
]
_SCRIPT_EXT = {".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".ts"}
SEED_EXT = {".md", ".json", ".toml", ".yaml", ".yml", ".txt"}
_SECRET = re.compile(r"token|secret|key|cred|passw|telegram|\.env", re.I)  # never copied: credentials stay where they are
_HOST = re.compile(r"https?://([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})(?=[:/\"'\s]|$)")
_NO_HOST = re.compile(r"^(?:localhost|.*\.local|example\.(?:com|org)|.*\.example)$", re.I)


def home_vars(skill_dir: Path) -> dict[str, str]:
    """Env vars a skill's scripts read for their home folder, with the default, e.g. {"NEWS_HOME": "~/News"}."""
    out: dict[str, str] = {}
    seen = 0
    for p in sorted(Path(skill_dir).rglob("*")):
        if p.suffix not in _SCRIPT_EXT or not p.is_file() or "node_modules" in p.parts or "tests" in p.parts:
            continue
        seen += 1
        if seen > 60:
            break
        try:
            text = p.read_text(errors="ignore")[:500_000]
        except OSError:
            continue
        for rx in _HOME_VAR:
            for m in rx.finditer(text):
                out.setdefault(m.group(1), m.group(2).replace("$HOME/", "~/").rstrip("/"))
    return out


def project_env(project: str, home: Path | None = None, named=()) -> dict[str, str]:
    """Home-folder variables of the skills that are on (or named by the user), all pointed at the project folder."""
    home = home or config.DATA
    env: dict[str, str] = {}
    for name, entry in load_registry(home).items():
        if entry.get("kinds") or name in named:
            for var in home_vars(home / "skills" / name):
                env[var] = project
    return env


def rewrite_home(text: str, defaults, project: str) -> str:
    """Point a skill's instructions at the project folder instead of its default home folder."""
    for d in defaults:
        rel = d[2:] if d.startswith("~/") else d
        for form in (f"~/{rel}", f"$HOME/{rel}", str(Path.home() / rel)):
            text = re.sub(re.escape(form) + r"(?![\w-])", project.replace("\\", "\\\\"), text)
    return text


def seed_home(defaults, project: str) -> list[str]:
    """Copy small top-level settings files (reader.md and the like) from a skill's default home into the project."""
    copied = []
    for d in defaults:
        src = Path(d).expanduser()
        if not src.is_dir() or src.resolve() == Path(project).resolve():
            continue
        for f in sorted(src.iterdir()):
            dest = Path(project) / f.name
            if (f.is_file() and f.suffix.lower() in SEED_EXT and f.stat().st_size <= 1_000_000 and not dest.exists()
                    and not _SECRET.search(f.name)):
                shutil.copy2(f, dest)
                copied.append(f.name)
    return copied


def skill_hosts(skill_dir: Path) -> set[str]:
    """Hosts a skill's own scripts and config files fetch from (its feeds, its APIs), so the sandbox can let them through."""
    out: set[str] = set()
    for p in sorted(Path(skill_dir).rglob("*")):
        if p.suffix not in _SCRIPT_EXT | {".json", ".toml", ".yaml", ".yml"} or not p.is_file():
            continue
        if {"node_modules", "tests", "references", "docs"} & set(p.parts):
            continue
        try:
            text = p.read_text(errors="ignore")[:2_000_000]
        except OSError:
            continue
        out |= {h.lower() for h in _HOST.findall(text) if not _NO_HOST.match(h)}
        if len(out) > 300:
            break
    return out


def project_hosts(home: Path | None = None, named=()) -> list[str]:
    """Hosts the skills that are on (or named by the user) need, for the sandbox's network allow-list."""
    home = home or config.DATA
    hosts: set[str] = set()
    for name, entry in load_registry(home).items():
        if (entry.get("kinds") or name in named) and (home / "skills" / name / "SKILL.md").is_file():
            hosts |= skill_hosts(home / "skills" / name)
    return sorted(hosts)
