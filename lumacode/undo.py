"""See what a task changed, and take it back.

When a task starts, the folder's files are cloned, which takes no room on this Mac's disk. When it ends, only the earlier
versions of what changed are kept, in the chat's own folder. Undoing swaps the two versions, so undoing again redoes it.
Not covered: installed packages and build output, git's own data, links, and files over 50 MB."""
from __future__ import annotations

import ctypes
import filecmp
import json
import logging
import os
import shutil
from pathlib import Path

from .pursue import _SKIP

log = logging.getLogger("lumad")
SKIP = {x.rstrip("/") for x in _SKIP}
MAX_FILES, MAX_BYTES = 10_000, 2_000_000_000  # a folder over this isn't one project
BIG = 50_000_000  # one file
KEEP, CAP = 10, 200_000_000  # tasks per chat, and the most all chats keep together
TEXT = 200_000  # the most of a file the review shows
_libc = ctypes.CDLL(None, use_errno=True)


class TooBig(Exception):
    pass


def _sig(p: str | Path) -> list[int] | None:
    try:
        s = os.lstat(p)
    except OSError:
        return None
    return [s.st_size, s.st_mtime_ns]


def look(root: Path) -> tuple[dict[str, list[int]], list[str]]:
    """({file: [size, time]}, folders) of everything undo covers."""
    files, dirs, total = {}, [], 0
    for here, sub, names in os.walk(root):
        sub[:] = [d for d in sub if d not in SKIP and not os.path.islink(os.path.join(here, d)) and not os.path.exists(os.path.join(here, d, "pyvenv.cfg"))]
        dirs += [os.path.relpath(os.path.join(here, d), root) for d in sub]
        for n in names:
            p = os.path.join(here, n)
            if n in SKIP or os.path.islink(p) or not os.path.isfile(p) or (s := _sig(p)) is None:
                continue
            files[os.path.relpath(p, root)] = s
            total += s[0]
            if len(files) > MAX_FILES or total > MAX_BYTES:
                raise TooBig
    return files, dirs


def _root(sess) -> Path:
    return Path(os.path.realpath(sess.meta["dir"]))


def begin(sess) -> int | None:
    """Clone the folder before a task. Returns its number, or None when this folder can't be covered."""
    root, home = _root(sess), sess.dir / "undo"
    if not root.is_dir() or os.stat(root).st_dev != os.stat(sess.dir).st_dev:
        return None
    files, dirs = look(root)
    n = max([int(d.name) for d in home.glob("[0-9]*") if d.name.isdigit()], default=0) + 1
    n = max(n, sess.meta.get("undo_next", 1))
    sess.meta["undo_next"] = n + 1
    old = home / str(n) / "old"
    old.mkdir(parents=True)
    for d in {os.path.dirname(f) for f in files}:
        (old / d).mkdir(parents=True, exist_ok=True)
    missed = [f for f in files if _libc.clonefile(os.fsencode(root / f), os.fsencode(old / f), 0) != 0]
    (home / str(n) / "before.json").write_text(json.dumps({"files": files, "dirs": dirs, "missed": missed}))
    return n


def finish(sess, n: int) -> list[dict]:
    """Keep the earlier versions of what changed and drop the rest. Returns [{path, how, kept}]."""
    root, d = _root(sess), sess.dir / "undo" / str(n)
    was = json.loads((d / "before.json").read_text())
    before, missed, (after, dirs) = was["files"], set(was["missed"]), look(root)
    out = []
    for f in sorted({*before, *after}):
        a, b, old = before.get(f), after.get(f), d / "old" / f
        if a == b or (a and b and a[0] == b[0] and f not in missed and old.exists() and filecmp.cmp(old, root / f, shallow=False)):
            continue
        out.append({"path": f, "how": "made" if not a else "deleted" if not b else "changed", "now": b,
                    "kept": f not in missed and max((a or [0])[0], (b or [0])[0]) <= BIG})
    if not out:
        shutil.rmtree(d, ignore_errors=True)
        return []
    keep = d / "keep"
    for x in out:
        if x["how"] != "made" and x["kept"]:
            (keep / x["path"]).parent.mkdir(parents=True, exist_ok=True)
            os.rename(d / "old" / x["path"], keep / x["path"])
    shutil.rmtree(d / "old", ignore_errors=True)
    (d / "before.json").unlink()
    _write(d, {"root": str(root), "files": out, "dirs": sorted(set(dirs) - set(was["dirs"]), reverse=True), "undone": False})
    return [{k: x[k] for k in ("path", "how", "kept")} for x in out]


def _write(d: Path, m: dict) -> None:
    tmp = d / "task.tmp"
    tmp.write_text(json.dumps(m))
    os.replace(tmp, d / "task.json")


def _load(sess, n: int) -> tuple[Path, dict]:
    d = sess.dir / "undo" / str(int(n))
    try:
        return d, json.loads((d / "task.json").read_text())
    except (OSError, ValueError):
        raise LookupError("The earlier versions for this task are no longer kept.")


def swap(sess, n: int) -> dict:
    """Undo, or redo what was undone. A file that changed since is left alone and named."""
    d, m = _load(sess, n)
    root, left, done = Path(m["root"]), [], 0
    for x in m["files"]:
        here, kept = root / x["path"], d / "keep" / x["path"]
        # A folder on the way that became a link would lead out of the project.
        if not x["kept"] or _sig(here) != x["now"] or os.path.realpath(here.parent) != str(here.parent):
            left.append(x["path"])
            continue
        aside = kept.with_name(kept.name + ".swap")
        aside.parent.mkdir(parents=True, exist_ok=True)
        try:
            if x["now"]:
                os.rename(here, aside)
            if kept.exists():
                here.parent.mkdir(parents=True, exist_ok=True)
                os.rename(kept, here)
            if aside.exists():
                os.rename(aside, kept)
        except OSError as e:
            log.warning("undo %s: %s", here, e)
            if aside.exists() and not here.exists():
                os.rename(aside, here)
            left.append(x["path"])
            continue
        x["now"] = _sig(here)
        done += 1
        _write(d, m)  # a crash halfway still knows which version is where
    if done:
        m["undone"] = not m["undone"]
        _write(d, m)
        if m["undone"]:
            for sub in m["dirs"]:  # folders the task made, deepest first
                try:
                    os.rmdir(root / sub)
                except OSError:
                    pass
    return {"undone": m["undone"], "done": done, "left": left}


def office_text(p: Path) -> str:
    """The words of a Word, PowerPoint or Excel file, a paragraph or a cell a line."""
    def paras(xml, tag):
        return ["".join(t.text or "" for t in x.iter() if t.tag.endswith("}t")) for x in xml.iter() if x.tag.endswith(tag)]
    if p.suffix.lower() == ".docx":
        from docx import Document
        lines = paras(Document(str(p)).element.body, "}p")
    elif p.suffix.lower() == ".pptx":
        from pptx import Presentation
        lines = []
        for i, s in enumerate(Presentation(str(p)).slides, 1):
            lines += [f"Slide {i}", *paras(s._element, "}p")]
    else:
        from openpyxl import load_workbook
        book = load_workbook(p, read_only=True)
        lines = [f"{ws.title}!{c.coordinate}  {c.value}" for ws in book for row in ws.iter_rows() for c in row if c.value is not None]
        book.close()
    return "\n".join(x for x in lines if x.strip())


def _text(p: Path) -> str | None:
    """What the review shows of a file, or None when there's nothing to read in it."""
    if not p.is_file():
        return ""
    if p.suffix.lower() in (".docx", ".pptx", ".xlsx"):
        try:
            return office_text(p)[:TEXT]
        except Exception as e:
            log.info("text of %s: %s", p, e)
            return None
    raw = p.read_bytes()[:TEXT + 1]
    if len(raw) > TEXT or b"\0" in raw:
        return None
    return raw.decode("utf-8", "replace")


def review(sess, n: int) -> dict:
    d, m = _load(sess, n)
    out = []
    for x in m["files"]:
        here, kept = Path(m["root"]) / x["path"], d / "keep" / x["path"]
        old, new = (here, kept) if m["undone"] else (kept, here)
        item = {"path": x["path"], "how": x["how"], "kept": x["kept"], "since": _sig(here) != x["now"]}
        a, b = (_text(old), _text(new)) if x["kept"] else (None, None)
        if a is not None and b is not None:
            item.update(old=a, new=b)
        out.append(item)
    return {"undone": m["undone"], "files": out}


def trim(sessions: Path) -> None:
    """The last few tasks of each chat, and never more than CAP in all; the oldest go first."""
    every = []
    for home in sessions.glob("*/undo"):
        mine = sorted((d for d in home.iterdir() if d.name.isdigit() and (d / "task.json").exists()), key=lambda d: int(d.name))
        for d in mine[:-KEEP]:
            shutil.rmtree(d, ignore_errors=True)
        every += [((d / "task.json").stat().st_mtime, d) for d in mine[-KEEP:]]
    total = 0
    for _, d in sorted(every, reverse=True):
        total += sum(f.lstat().st_blocks * 512 for f in d.rglob("*") if f.is_file())
        if total > CAP:
            shutil.rmtree(d, ignore_errors=True)


def clean(sessions: Path) -> None:
    """At a start: a task that was cut off left its clones behind."""
    for d in sessions.glob("*/undo/*"):
        if not (d / "task.json").exists():
            shutil.rmtree(d, ignore_errors=True)
    trim(sessions)
