"""Putting a tested change into the LumaCode that's in use, and taking it out again.

A change is one commit on the local main, never pushed, or one value in settings.json. Restarting is left to revive.py,
a program of its own: if the new version doesn't come up, something has to be left standing that can put the old one back."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .. import config, crafts
from .guard import git

LANDING = config.DATA / "self-landing.json"
RUNS = ("lumacode/", "prompts/", "policy.toml", "templates/", "qwen.sh")  # read by the running service, so it has to start again
SAMPLING = {"temperature": (0.0, 1.5), "top_p": (0.5, 1.0), "top_k": (0, 200), "min_p": (0.0, 0.3), "repetition_penalty": (1.0, 1.2),
            "presence_penalty": (0.0, 1.5)}


class CantNow(Exception):
    """Words for the owner about why it can't go live or come back now."""


def ready(repo: Path) -> str:
    """The commit it would build on. The owner's own unfinished work in the folder is never mixed up with this."""
    if git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() != "main":
        raise CantNow("LumaCode's folder isn't on its main branch.")
    if git(repo, "status", "--porcelain", "--untracked-files=no").strip():
        raise CantNow("LumaCode's folder has changes that aren't committed.")
    return git(repo, "rev-parse", "HEAD").strip()


def needs_restart(files) -> bool:
    return any(f.startswith(RUNS) for f in files)


def merge(repo: Path, clone: Path, ref: str, base: str) -> str:
    """Add the copy's commit to main. Returns the new commit."""
    if ready(repo) != base:
        raise CantNow("LumaCode changed meanwhile, so it has to be tested again.")
    git(repo, "fetch", "-q", str(clone), ref)
    git(repo, "merge", "-q", "--ff-only", "FETCH_HEAD")
    return git(repo, "rev-parse", "HEAD").strip()


def take_back(repo: Path, sha: str) -> str:
    """Undo one commit with a new one, so nothing is lost. Later work that builds on it makes that impossible."""
    ready(repo)
    try:
        git(repo, "revert", "--no-edit", sha)
    except RuntimeError:
        subprocess.run(["git", "-C", str(repo), "revert", "--abort"], capture_output=True)
        raise CantNow("Later changes build on this one, so it can't be taken out by itself.") from None
    return git(repo, "rev-parse", "HEAD").strip()


def restart(repo: Path, sha: str, change: str, why: str) -> None:
    """Hand over to revive.py. `sha` is the commit it takes back if LumaCode doesn't come up with it."""
    LANDING.write_text(json.dumps({"state": "starting", "change": change, "why": why, "sha": sha, "repo": str(repo), "pid": os.getpid(), "port": config.PORT,
                                   "python": str(config.PYTHON), "data": str(config.DATA), "file": str(LANDING)}))
    script = config.DATA / "revive.py"  # a copy, because the one in the repository may be what's broken
    shutil.copy(Path(__file__).with_name("revive.py"), script)
    with open(config.DATA / "self-restart.log", "ab") as out:
        subprocess.Popen([sys.executable, "-I", str(script), str(LANDING)], cwd="/", stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)


def landing() -> dict | None:
    """How the last restart went; None when there's nothing to settle."""
    try:
        return json.loads(LANDING.read_text())
    except (OSError, ValueError):
        return None


# ---- a model's settings ------------------------------------------------------------
def clean_setting(s, known: list[dict]) -> dict | None:
    """A trial of sampling values for one of the owner's local models, within sensible limits. None if it's anything else."""
    if not isinstance(s, dict) or not isinstance(s.get("sampling"), dict):
        return None
    m = next((m for m in known if m["id"] == s.get("id")), None) or (known[0] if known and not s.get("id") else None)
    values = {k: v for k, v in s["sampling"].items() if k in SAMPLING and isinstance(v, (int, float)) and not isinstance(v, bool)
              and SAMPLING[k][0] <= v <= SAMPLING[k][1] and (m or {}).get("sampling", {}).get(k) != v}
    return {"id": m["id"], "sampling": values} if m and values else None


def set_sampling(mid: str, values: dict) -> dict:
    """Make these a model's sampling values in settings.json. Returns the ones it had, for Undo."""
    s = crafts.load_settings()
    m = next((m for m in s.get("models") or [] if m["id"] == mid), None)
    if not m:
        raise CantNow("That model isn't in settings.json any more.")
    old = dict(m.get("sampling") or {})
    if values:
        m["sampling"] = values
    else:
        m.pop("sampling", None)
    crafts.save_settings(s)
    return old
