"""Files a request asked to be written, so a turn that forgot to save them gets one reminder."""
from __future__ import annotations

import difflib
import os
import re
from pathlib import Path

EXTS = "md|txt|docx|pptx|xlsx|csv|html|pdf|json|swift|py|js|ts|css"
FILE = re.compile(rf"(?<![\w/.:-])(/?[\w-][\w./-]*\.(?:{EXTS}))(?![\w/-])", re.I)
VERBS = ("writ", "save", "creat", "make", "produc", "output", "draft", "build", "generat", "export")
SKIP_DIRS = {".luma", ".git", "node_modules", ".venv", ".build", "__pycache__"}
WALK_CAP = 5000


def requested_outputs(text: str) -> list[str]:
    """File names that a write-type verb within ten words before them asks to be produced."""
    out: list[str] = []
    for m in FILE.finditer(text or ""):
        span = FILE.sub(" ", text[max(0, m.start() - 120):m.start()])  # earlier file names aren't words
        before = re.findall(r"[A-Za-z]+", span)[-10:]
        if any(w.lower().startswith(VERBS) for w in before) and m.group(1) not in out:
            out.append(m.group(1))
    return out


def _found(name: str, root: Path) -> bool:
    p = Path(name)
    if p.is_absolute():
        return p.exists()
    if (root / p).exists():
        return True
    seen = 0
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        if p.name in files:
            return True
        seen += len(files)
        if seen > WALK_CAP:
            return False
    return False


def missing_outputs(text: str, root: Path) -> list[str]:
    """Requested files that exist neither at the given path nor by name anywhere under root."""
    return [n for n in requested_outputs(text) if not _found(n, Path(root))]


def reminder(missing: list[str]) -> str:
    names = ", ".join(missing)
    return (f"[LumaCode check] You were asked to write {names}, but it isn't in the project folder. "
            "Write it now with write_file, using the work you've already done in this turn. Don't search again.")


def blocked_note(action: str, reason: str) -> str:
    return (f"[LumaCode check] Your last step ({action[:120]}) was blocked: {reason}. "
            "Don't retry it. Carry on with the task another way and finish it.")


SEEN_WITH = {".html": "app_check", ".htm": "app_check", ".svg": "visual_review", ".pptx": "deck_render",
             ".docx": "doc_render", ".xlsx": "sheet_render", ".pdf": "visual_review"}
PAGE_PARTS = {".css", ".js", ".jsx"}  # they show in the page beside them, or one folder up


def unseen(changed: list[str], looks: dict[str, float], limit: int = 3) -> dict[str, str]:
    """{file: the tool that shows it} for what people look at and this turn changed without looking at it afterwards."""
    out: dict[str, str] = {}
    for f in changed:
        p = Path(os.path.realpath(f))
        if "attachments" in p.parts or not p.is_file():
            continue
        ext, when = p.suffix.lower(), p.stat().st_mtime
        pages = [p] if ext in SEEN_WITH else []
        if ext in PAGE_PARTS:
            pages = [q for d in (p.parent, p.parent.parent) for q in sorted(d.glob("*.htm*"))][:1]
        for q in pages:
            if when > looks.get(str(q), 0):
                out.setdefault(str(q), SEEN_WITH.get(q.suffix.lower(), "app_check"))
    return dict(list(out.items())[:limit])


RESULTS = {".html", ".htm", ".pdf", ".pptx", ".docx", ".xlsx", ".zip", ".dmg", ".app"}  # what people ask for
READABLE = {".md", ".txt", ".csv", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}  # often a means to one of those


def to_open(project: str | Path, since: float, reply: str = "", limit: int = 6, drop=()) -> list[str]:
    """The files a turn made or changed that the user would open, for the links under its reply. Finished things when
    there are any, else text and pictures, else whatever changed; a file the reply names is always in, unless it is
    in drop: a working file a tool used for itself (a build spec), never a result beside what the tool made."""
    from . import memory
    root = Path(os.path.realpath(project))
    apps = [a for pat in ("*.app", "build/*.app", "dist/*.app") for a in root.glob(pat)
            if any(f.stat().st_mtime >= since for f in (a / "Contents" / "MacOS").glob("*"))]
    files = [p for p in map(Path, memory.changed_since(root, since)) if "attachments" not in p.relative_to(root).parts
             and not any(x.suffix == ".app" for x in p.parents)]
    every = apps + files
    tiers = [[p for p in every if p.suffix.lower() in RESULTS], [p for p in files if p.suffix.lower() in READABLE], files]
    best = next((t for t in tiers if t), [])
    drop = {os.path.realpath(d) for d in drop}
    named = [p for p in every if os.path.realpath(p) not in drop
             and re.search(rf"(?<![\w.-]){re.escape(p.name)}(?![\w-])", reply)]
    return [str(p) for p in dict.fromkeys([p for p in best if p in named] + named + best)][:limit]


def look_note(files: dict[str, str]) -> str:
    return ("[LumaCode check] You changed " + ", ".join(Path(f).name for f in files) + " and haven't looked at the result. Look now ("
            + ", ".join(f"{t} on {f}" for f, t in files.items()) + "), compare what you see with what the user asked for, and "
            "fix what's wrong. If it's right, say so in one line; don't repeat your report.")


MISSING = re.compile(r"No such file or directory")
REFUSED = re.compile(r"Operation not permitted|Permission denied", re.I)
WORD = re.compile(r"[\w./~+-]*\w")
PRIVATE = {"Desktop", "Documents", "Downloads", "Movies", "Pictures", "Library"}  # macOS keeps these behind a yes


def tool_text(u: dict) -> str:
    """The text of a tool's result blocks, read the way the chat shows them."""
    out = []
    for c in u.get("content") or []:
        inner = c.get("content") if isinstance(c, dict) and isinstance(c.get("content"), dict) else c
        if isinstance(inner, dict) and isinstance(inner.get("text"), str):
            out.append(inner["text"])
    return "\n".join(out)


def _said(text: str, cwd: str):
    """The paths a command's error names, in the order it names them, resolved against cwd."""
    for w in WORD.findall(text):
        if "/" in w or "." in w:  # a word of the message has neither
            yield Path(w if w.startswith(("/", "~")) else os.path.join(cwd, os.path.expanduser(w)))


def _private(p: Path) -> str:
    for i, part in enumerate(p.parts):
        if part == "Volumes":
            return "/".join(p.parts[:i + 2])
        if part in PRIVATE:
            return part
    return ""


def shell_hint(text: str, cwd: str, cmd: str = "") -> str:
    """One line for the model after a command failed for a reason it can act on: a path that isn't there, with the names
    that are, a file in the project that isn't executable, or a refusal from macOS, which no command of its own can win."""
    if not text or not cwd:
        return ""
    if REFUSED.search(text):
        p = next(_said(text, cwd), None)
        if p is not None and p.resolve().is_relative_to(Path(cwd).resolve()):
            first = cmd.split()[0] if cmd.split() else ""
            same = not first or (Path(cwd) / os.path.expanduser(first)).resolve() == p.resolve()
            if p.is_file() and not os.access(p, os.X_OK) and same:
                return (f"[Harness] {p.name} isn't executable. Run it with its interpreter (bash {p.name}, "
                        f"python3 {p.name}) or chmod +x it first.")
            return (f"[Harness] {p} is inside the project, so this isn't macOS privacy: its own permissions refuse it. "
                    f"Check them with ls -l and change them with chmod if that's what you meant to do.")
        place = _private(p or Path(""))
        return (f"[Harness] macOS refused {place}: it sits behind a permission the sandbox doesn't have. Work inside the "
                f"project folder ({cwd}) and tell the user what you couldn't do." if place else
                f"[Harness] macOS refused that: a command only works inside the project folder ({cwd}), and anything "
                f"outside it needs the user, so say what you couldn't do.")
    if not MISSING.search(text):
        return ""
    p = next((q for q in _said(text, cwd) if not q.exists()), None)
    if p is None:
        return ""
    d = p.parent
    while not d.exists() and d != d.parent:
        d = d.parent
    try:
        near = difflib.get_close_matches(p.name, sorted(os.listdir(d)), n=3, cutoff=0.5)
    except OSError:
        near = []
    return (f"[Harness] Nothing at {p}. The closest names in {d} are {', '.join(near)}: use one of those, or write "
            f"{p.name} first. The project folder is {cwd}."
            if near else f"[Harness] Nothing at {p}, and nothing close to it in {d}. The project folder is {cwd}.")
