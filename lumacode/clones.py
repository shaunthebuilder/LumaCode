"""Copies that take no extra room: on this Mac's disk (APFS) a clone shares the original's bytes until one of them changes."""
from __future__ import annotations

import ctypes
import filecmp
import logging
import os
import shutil
from pathlib import Path

log = logging.getLogger("lumad")
BIG = 256 * 1024  # smaller files aren't worth looking for


def clone(src, dst) -> str:
    """Copy one file, sharing its bytes where the disk can. dst must not exist. Works as a shutil.copytree copy_function."""
    try:
        if ctypes.CDLL(None, use_errno=True).clonefile(os.fsencode(src), os.fsencode(dst), 0) == 0:
            return str(dst)
    except (AttributeError, OSError):
        pass
    return shutil.copy2(src, dst)


def share(copy: Path, original: Path) -> int:
    """Replace big files in copy that equal the original's with clones of them; returns the bytes that frees."""
    freed = 0
    for p in copy.rglob("*"):
        o = original / p.relative_to(copy)
        try:
            n = p.stat().st_size
            if p.is_symlink() or not p.is_file() or n < BIG or not o.is_file() or not filecmp.cmp(p, o, shallow=False):
                continue
            tmp = p.with_name(p.name + ".clone")
            tmp.unlink(missing_ok=True)
            clone(o, tmp)
            os.replace(tmp, p)
            freed += n
        except OSError as e:
            log.info("share %s: %s", p, e)
    return freed


def share_skills(home: Path, claude_home: Path) -> None:
    """Once: installed skills used to be full copies, and one of 170 MB was on the disk three times."""
    done = home / "skills" / ".shared"
    if done.exists() or not done.parent.is_dir():
        return
    freed = 0
    for where in ("skills", "skills-adapted"):
        for d in (home / where).glob("*/"):
            original = claude_home / "skills" / d.name
            if original.is_dir():
                freed += share(d, original)
    done.write_text("")
    log.info("skills: %d MB given back", freed // 1_000_000)
