"""Files a request asked to be written, so a turn that forgot to save them gets one reminder."""
from __future__ import annotations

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
