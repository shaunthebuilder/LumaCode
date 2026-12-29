"""Pictures of a Mac app the chat built: start it out of sight, click and type in it, draw its windows in light and
dark, list its controls, and quit it.

The app is code the model wrote, so it runs in the sandbox with no network and may write only its pictures and a home
folder of its own, which stays between checks as it would on a person's Mac. It never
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
import threading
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
    tmp = out.with_suffix(f".{os.getpid()}-{threading.get_ident()}.tmp")
    r = subprocess.run(["clang", "-dynamiclib", "-fobjc-arc", "-Wno-deprecated-declarations", "-framework", "AppKit", str(SRC), "-o", str(tmp)],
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


def _run(binary: Path, out: Path, actions: list, limit: float) -> tuple[int | None, str, str]:
    if not SRT.exists():
        raise ValueError("the sandbox is missing, and an app the model wrote isn't started without it")
    for old in out.glob("*.png"):
        old.unlink()
    # 65537 is the user's temporary folder. macOS writes a file here first and then moves it into place, so without it an app can't save.
    saving = os.path.realpath(os.path.join(os.confstr(65537), "TemporaryItems"))
    home = out / "home"
    for d in ("Library/Application Support", "Library/Preferences"):
        (home / d).mkdir(parents=True, exist_ok=True)
    cfg = {"network": {"allowedDomains": [], "deniedDomains": [], "allowLocalBinding": False,
                       "allowMachLookup": ["com.apple.windowserver.active"]},  # drawing windows; not the clipboard or other apps
           "filesystem": {"denyRead": [os.path.expanduser(x) for x in ("~/.ssh", "~/.aws", "~/.gnupg", "~/Library/Keychains")]
                          + [str(TOKEN_FILE)], "allowWrite": [str(out), saving], "denyWrite": []}}
    # Set inside the sandboxed shell: macOS strips DYLD_ variables from its own tools, so they wouldn't survive the way in.
    cmd = f"CFFIXED_USER_HOME={shlex.quote(str(home))} LUMA_SNAP={shlex.quote(str(out))} LUMA_ACTIONS={shlex.quote(json.dumps(actions))} DYLD_INSERT_LIBRARIES={shlex.quote(str(_helper()))} exec {shlex.quote(str(binary))}"
    with tempfile.TemporaryDirectory() as tmp:
        s = Path(tmp) / "srt.json"
        s.write_text(json.dumps(cfg))
        p = subprocess.Popen([str(SRT), "--settings", str(s), "-c", cmd], cwd=binary.parent, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True)
        try:
            so, se = p.communicate(timeout=limit)
            return p.returncode, so, se
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            so, se = p.communicate()
            return None, so, se


_NOISE = re.compile(r"hiservices|reply handler|NSXPCSharedListener|sandbox extension|linked against old SDK")


def _time(actions) -> float:
    """How long the actions may take, after refusing a list that can't be run."""
    if not isinstance(actions, list) or not all(isinstance(a, dict) for a in actions):
        raise ValueError("actions must be a list of objects")
    if len(actions) > 30:
        raise ValueError("at most 30 actions at a time")
    waits = [a["wait_ms"] for a in actions if "wait_ms" in a]
    if not all(isinstance(w, (int, float)) and w >= 0 for w in waits) or sum(waits) > 20_000:
        raise ValueError("wait_ms must be milliseconds, 20000 at most in all")
    return sum(waits) / 1000 + sum(3.5 if "expect_text" in a or "expect_gone" in a else 0.5 for a in actions)


def _control(c: dict) -> str:
    text = f"{c['n']} {c['kind']} \"{c['label']}\"" + (f" (\"{c['tip']}\")" if c.get("tip") and c["tip"] != c["label"] else "")
    if c["kind"] in ("checkbox", "switch", "radio", "tab"):
        text += " (checked)" if c["value"] in ("1", "true") else ""
    elif c["kind"] not in ("button", "link") and (c["value"] or c["kind"] == "text"):
        text += f" = \"{'*' * len(c['value']) if c['kind'] == 'password' else c['value'][:200]}\""
    return text + (" (disabled)" if c["off"] else "")


def _steps(actions: list, lines: list[dict], code: int | None, finished: bool) -> tuple[list, str | None]:
    """One entry per action that was started, and what to say when the app didn't survive one."""
    steps, doing = {}, None
    for x in lines:
        if x.get("doing"):
            doing = x["i"]
        else:
            steps[x["i"]] = {"action": actions[x["i"]], **{k: x[k] for k in ("ok", "error") if k in x}}
    if doing is None or finished:
        return list(steps.values()), None
    what = "hung" if code is None else "quit" if code == 0 else "crashed"
    steps[doing] = {"action": actions[doing], "ok": False, "error": f"the app {what}"}
    return list(steps.values()), f"It {what} on action {doing + 1}, {json.dumps(actions[doing], ensure_ascii=False)}."


def shoot(path: str, root, actions: list | None = None) -> dict:
    """Pictures of every window of the app at path after the actions, with its controls and what went wrong."""
    actions = [] if actions is None else actions
    if isinstance(actions, list):  # a page's word for choosing from a menu
        actions = [{"fill" if k == "select" else k: v for k, v in x.items()} if isinstance(x, dict) else x for x in actions]
    limit = min(60, WAIT_S + _time(actions))
    from .appcheck import _sheet
    pkg = package(path, root)
    if not pkg:
        raise ValueError(f"{path} isn't a Swift package")
    b = _binary(pkg)
    out = (Path(root).resolve() if root is not None else pkg) / ".luma" / "render" / b.name
    out.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        code, so, se = _run(b, out, actions, limit)
        wins = [json.loads(x[5:]) for x in so.splitlines() if x.startswith("SNAP {")]
        wins = [w for w in wins if (out / f"window-{w['window']}-{w['mode']}.png").is_file()]
        steps, died = _steps(actions, [json.loads(x[5:]) for x in so.splitlines() if x.startswith("STEP {")], code, "SNAP done" in so)
        if wins or steps or code != 0:
            break
    controls = [_control(json.loads(x[8:])) for x in so.splitlines() if x.startswith("CONTROL {")]
    said = [x for x in (so + "\n" + se).splitlines() if x.strip() and not x.startswith(("SNAP", "STEP {", "CONTROL {")) and not _NOISE.search(x)]
    problems = []
    if died:
        problems.append(died)
    elif not wins:
        problems.append("It showed no window and no menu-bar panel within a few seconds." if code == 0 else
                        f"It hung for {limit:.0f} s without showing a window." if code is None else f"It crashed on launch (exit code {code}).")
    if any(w["web"] for w in wins):
        problems.append("A window shows a web page, which comes out blank in these pictures. Check that page itself with app_check.")
    res = {"ok": bool(wins) and not died and all(s["ok"] for s in steps), "windows": [{"title": w["title"] or ("menu-bar panel" if w["panel"] else ""), "size": w["size"]} for w in wins if w["mode"] == "light"],
           "problems": problems, "output": "\n".join(said)[-600:], "controls": controls, "steps": steps}
    if wins:
        shots = [(f"{w['title'] or ('menu-bar panel' if w['panel'] else 'window')} {w['window']}, {w['mode']}", (out / f"window-{w['window']}-{w['mode']}.png").read_bytes())
                 for w in sorted(wins, key=lambda w: (w["window"], w["mode"] == "dark"))]
        tall = max(w["size"][1] * min(2, 800 / w["size"][0]) for w in wins)  # no empty frame under a small window
        res["screenshot"] = str(_sheet(shots[:8], out / "app.png", 800, min(1000, round(tall))))
    return res
