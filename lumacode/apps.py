"""Apps that can open a file (macOS LaunchServices via a small Swift helper), for the Open With menu."""
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

from .config import DATA

SRC = Path(__file__).with_name("apps_mac.swift")
EMPTY = {"default": None, "apps": []}


def binary() -> Path | None:
    """Path to the compiled helper, building it on first use; None if swiftc is missing or fails."""
    tag = hashlib.sha256(SRC.read_bytes()).hexdigest()[:12]
    out = DATA / "bin" / f"apps_mac-{tag}"
    if out.exists():
        return out
    if not shutil.which("swiftc"):
        return None
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    r = subprocess.run(["swiftc", "-O", str(SRC), "-o", str(tmp)], capture_output=True, timeout=300)
    if r.returncode or not tmp.exists():
        return None
    tmp.replace(out)
    return out


def list_apps(path: Path) -> dict:
    """{"default": {name, path} | None, "apps": [{name, path}, ...]} sorted by name, default first."""
    try:
        b = binary()
        if b is None:
            return dict(EMPTY, apps=[])
        r = subprocess.run([str(b), str(path)], capture_output=True, timeout=10, check=False)
        if r.returncode:
            return dict(EMPTY, apps=[])
        d = json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return dict(EMPTY, apps=[])
    default = d.get("default") or None
    seen, apps = set(), []
    for a in sorted(d.get("apps") or [], key=lambda a: a["name"].lower()):
        if a["path"] not in seen:
            seen.add(a["path"])
            apps.append(a)
    if default:
        apps = [a for a in apps if a["path"] != default["path"]]
        apps.insert(0, default)
    return {"default": default, "apps": apps}
