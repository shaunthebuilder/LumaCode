"""Keeps what the user changed by hand. A build draws a whole file from its spec, so it may only replace a file that is
still exactly what the last build made; anything else is changed in place with the edit tools. Every overwrite leaves
a copy in .luma/backups."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

KEEP = 20  # copies of one file
_EDIT = {".pptx": "deck_edit", ".docx": "doc_revise (track: false for a plain edit)", ".xlsx": "sheet_edit"}
_LOCK = threading.Lock()


def _root(path: Path, root) -> Path:
    return (Path(root) if root is not None else path.parent).resolve()


def _key(path: Path, root: Path) -> str:
    return os.path.relpath(path.resolve(), root)


def _sha(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _ledger(root: Path) -> dict:
    try:
        d = json.loads((root / ".luma" / "built.json").read_text())
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def guard(out, root=None) -> None:
    """Refuse to build over a file that isn't what the last build left there."""
    out = Path(out)
    base = _root(out, root)
    if not out.exists() or _ledger(base).get(_key(out, base)) == _sha(out):
        return
    raise ValueError(
        f"{out.name} has changed since LumaCode last built it, or LumaCode didn't build it, so building over it would wipe "
        f"what's in it now. Nothing was written. Make the change on the file itself with {_EDIT[out.suffix.lower()]}. If that "
        "can't do it, or the user asked for a fresh version, build to a new file name and tell the user its name")


def _record(out: Path, root: Path) -> None:
    with _LOCK:
        led = _ledger(root)
        led[_key(out, root)] = _sha(out)
        folder = root / ".luma"
        folder.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="built-", suffix=".tmp", dir=folder)
        with os.fdopen(fd, "w") as f:
            json.dump(led, f, indent=1)
        os.replace(tmp, folder / "built.json")


def backup(path, root=None) -> Path | None:
    """Copy the file as it is now to .luma/backups, unless the newest copy is already the same."""
    path = Path(path)
    if not path.is_file():
        return None
    base = _root(path, root)
    folder = base / ".luma" / "backups"
    if folder.resolve() != folder:  # a link in the project mustn't send copies elsewhere
        raise ValueError(".luma/backups must be a folder inside the project")
    folder.mkdir(parents=True, exist_ok=True)
    rel = _key(path, base)
    # Files of the same name in different folders keep separate copies.
    stem = path.stem if os.path.dirname(rel) == "" else f"{path.stem}-{hashlib.sha256(rel.encode()).hexdigest()[:6]}"
    mine = re.compile(re.escape(stem) + r"-(\d{8}-\d{6})(?:-(\d+))?" + re.escape(path.suffix))
    old = sorted(((m[1], int(m[2] or 1)), p) for p in folder.iterdir() if (m := mine.fullmatch(p.name)))
    if old and _sha(old[-1][1]) == _sha(path):
        return old[-1][1]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    n = max((k[1] for k, _ in old if k[0] == stamp), default=0) + 1
    dest = folder / f"{stem}-{stamp}{f'-{n}' if n > 1 else ''}{path.suffix}"
    shutil.copy2(path, dest)
    for _, p in old[:max(0, len(old) + 1 - KEEP)]:
        p.unlink(missing_ok=True)
    return dest


@contextmanager
def building(out, root=None):
    """Yields a temporary path to write the new file to. It takes the place of `out` only if the build succeeds and
    `out` is still what it was. Yields (path, result): result gains "backup" when an earlier file was kept."""
    out = Path(out)
    base = _root(out, root)
    guard(out, root)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".luma-", suffix=out.suffix, dir=out.parent)
    os.close(fd)
    tmp, res = Path(name), {}
    try:
        yield tmp, res
        guard(out, root)  # saved from Office while this was being drawn
        if out.exists():
            shutil.copymode(out, tmp)
            res["backup"] = str(backup(out, root))
        else:
            umask = os.umask(0)
            os.umask(umask)
            tmp.chmod(0o666 & ~umask)  # mkstemp makes it private
        os.replace(tmp, out)
        _record(out, base)
    finally:
        tmp.unlink(missing_ok=True)
