"""Pictures of a Mac app the chat built: start it out of sight, draw its windows in light and dark, and quit it.

The app is code the model wrote, so it runs in the sandbox with no network and may write only its pictures. It never
builds the app: that is the model's job, with its own shell, since a Package.swift is code too."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path

from .config import DATA, SRT, TOKEN_FILE
from .office.deck import safe

SRC = Path(__file__).with_name("snap_mac.m")
WAIT_S = 30


def package(path: str, root) -> Path | None:
    """The Swift package folder that path names (the folder, its Package.swift or a source file), or None."""
    p = safe(path, root)
    if p.suffix == ".swift" or p.is_dir():
        base = Path(root).resolve() if root is not None else Path(p.anchor)
        for d in (p, *p.parents):
            if (d / "Package.swift").is_file():
                return d
            if d == base:
                break
        if p.suffix == ".swift":
            raise ValueError(f"no Package.swift around {path}")
    return None


def _helper() -> Path:
    out = DATA / "bin" / f"snap_mac-{hashlib.sha256(SRC.read_bytes()).hexdigest()[:12]}.dylib"
    if out.exists():
        return out
    if not shutil.which("clang"):
        raise ValueError("Xcode's command line tools are missing, so Mac apps can't be photographed")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    r = subprocess.run(["clang", "-dynamiclib", "-fobjc-arc", "-framework", "AppKit", str(SRC), "-o", str(tmp)],
                       capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise ValueError(f"the window helper didn't compile: {r.stderr[-200:]}")
    tmp.replace(out)
    return out


def _binary(pkg: Path) -> Path:
    """The app as last built, refused when the sources have moved on since."""
    names = re.findall(r"\.executable(?:Target)?\(\s*name:\s*\"([^\"]+)\"", (pkg / "Package.swift").read_text())
    built = [b for n in dict.fromkeys(names) for b in (pkg / ".build" / "debug" / n, pkg / ".build" / "release" / n) if b.is_file()]
    if not built:
        raise ValueError("it isn't built yet: run swift build --disable-sandbox with the shell tool, then app_check again")
    b = max(built, key=lambda x: x.stat().st_mtime)
    newest = max((f.stat().st_mtime for f in [pkg / "Package.swift", *(pkg / "Sources").rglob("*.swift")]), default=0)
    if newest > b.stat().st_mtime + 1:
        raise ValueError("the sources changed after the last build: run swift build --disable-sandbox with the shell tool, then app_check again")
    return b


def _run(binary: Path, out: Path) -> tuple[int | None, str, str]:
    if not SRT.exists():
        raise ValueError("the sandbox is missing, and an app the model wrote isn't started without it")
    for old in out.glob("*.png"):
        old.unlink()
    cfg = {"network": {"allowedDomains": [], "deniedDomains": [], "allowLocalBinding": False,
                       "allowMachLookup": ["com.apple.windowserver.active"]},  # drawing windows; not the clipboard or other apps
           "filesystem": {"denyRead": [os.path.expanduser(x) for x in ("~/.ssh", "~/.aws", "~/.gnupg", "~/Library/Keychains")]
                          + [str(TOKEN_FILE)], "allowWrite": [str(out)], "denyWrite": []}}
    # Set inside the sandboxed shell: macOS strips DYLD_ variables from its own tools, so they wouldn't survive the way in.
    cmd = f"LUMA_SNAP={shlex.quote(str(out))} DYLD_INSERT_LIBRARIES={shlex.quote(str(_helper()))} exec {shlex.quote(str(binary))}"
    with tempfile.TemporaryDirectory() as tmp:
        s = Path(tmp) / "srt.json"
        s.write_text(json.dumps(cfg))
        p = subprocess.Popen([str(SRT), "--settings", str(s), "-c", cmd], cwd=binary.parent, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True)
        try:
            so, se = p.communicate(timeout=WAIT_S)
            return p.returncode, so, se
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            so, se = p.communicate()
            return None, so, se


_NOISE = re.compile(r"hiservices|reply handler|NSXPCSharedListener|sandbox extension|linked against old SDK")


def shoot(path: str, root) -> dict:
    """Pictures of every window of the app at path, with what went wrong if there are none."""
    from .appcheck import _sheet
    pkg = package(path, root)
    if not pkg:
        raise ValueError(f"{path} isn't a Swift package")
    b = _binary(pkg)
    out = (Path(root).resolve() if root is not None else pkg) / ".luma" / "render" / b.name
    out.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        code, so, se = _run(b, out)
        wins = [json.loads(x[5:]) for x in so.splitlines() if x.startswith("SNAP {")]
        wins = [w for w in wins if (out / f"window-{w['window']}-{w['mode']}.png").is_file()]
        if wins or code != 0:
            break
    said = [x for x in (so + "\n" + se).splitlines() if x.strip() and not x.startswith("SNAP") and not _NOISE.search(x)]
    problems = []
    if not wins:
        problems.append("It showed no window and no menu-bar panel within a few seconds." if code == 0 else
                        f"It hung for {WAIT_S} s without showing a window." if code is None else f"It crashed on launch (exit code {code}).")
    if any(w["web"] for w in wins):
        problems.append("A window shows a web page, which comes out blank in these pictures. Check that page itself with app_check.")
    res = {"ok": bool(wins), "windows": [{"title": w["title"] or ("menu-bar panel" if w["panel"] else ""), "size": w["size"]} for w in wins if w["mode"] == "light"],
           "problems": problems, "output": "\n".join(said)[-600:]}
    if wins:
        shots = [(f"{w['title'] or ('menu-bar panel' if w['panel'] else 'window')} {w['window']}, {w['mode']}", (out / f"window-{w['window']}-{w['mode']}.png").read_bytes())
                 for w in sorted(wins, key=lambda w: (w["window"], w["mode"] == "dark"))]
        tall = max(w["size"][1] * min(2, 800 / w["size"][0]) for w in wins)  # no empty frame under a small window
        res["screenshot"] = str(_sheet(shots[:8], out / "app.png", 800, min(1000, round(tall))))
    return res
