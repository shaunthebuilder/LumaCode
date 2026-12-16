"""Restart LumaCode after it changed itself, and put the old version back if the new one doesn't answer.

Runs on its own, outside LumaCode, with nothing but Python's standard library: python revive.py LANDING.json"""
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

WAIT = 60     # seconds a version gets to answer
STEADY = 8    # seconds it then has to stay up


def answers(c, path="/health"):
    req = urllib.request.Request(f"http://127.0.0.1:{c['port']}{path}")
    try:
        if path != "/health":
            req.add_header("X-Luma-Token", (Path(c["data"]) / "api.token").read_text().strip())
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status == 200
    except OSError:
        return False


def alive(pid):
    try:
        os.waitpid(pid, os.WNOHANG)  # one it started itself stays listed after it ends until somebody asks
    except OSError:
        pass
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def end(pid):
    """Stop a process: politely first, so that it closes its chats."""
    for sig, wait in ((signal.SIGTERM, 20), (signal.SIGKILL, 5)):
        try:
            os.kill(pid, sig)
        except OSError:
            return
        stop = time.time() + wait
        while time.time() < stop and alive(pid):
            time.sleep(0.2)
        if not alive(pid):
            return


def start(c):
    """Start LumaCode and see that it works. Returns its process id, or what went wrong as text."""
    time.sleep(3)
    if not answers(c):  # macOS may have started it again by itself, when it runs as a login item
        log = open(Path(c["data"]) / "lumad.err.log", "ab")
        env = {k: v for k, v in os.environ.items() if k != "LUMACODE_HOME"}
        if c["data"] != str(Path.home() / "Library" / "Application Support" / "LumaCode"):
            env["LUMACODE_HOME"] = c["data"]
        subprocess.Popen([c["python"], "-m", "lumacode.daemon"], cwd=c["repo"], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                         start_new_session=True, env={**env, "PYTHONPATH": c["repo"]})
    stop = time.time() + WAIT
    while time.time() < stop and not answers(c):
        time.sleep(0.5)
    time.sleep(STEADY)
    bad = [p for p in ("/health", "/ui", "/sessions", "/self") if not answers(c, p)]
    if not bad:
        return ""
    tail = (Path(c["data"]) / "lumad.err.log").read_text(errors="replace")[-800:]
    return f"no answer from {', '.join(bad)}. {tail}"


def pid_of(c):
    try:
        return int((Path(c["data"]) / "lumad.pid").read_text())
    except (OSError, ValueError):
        return None


def main(path):
    c = json.loads(Path(path).read_text())
    end(c["pid"])
    wrong = start(c)
    c.update(state="up")
    if wrong:
        if pid := pid_of(c):
            end(pid)
        back = subprocess.run(["git", "-C", c["repo"], "revert", "--no-edit", c["sha"]], capture_output=True, text=True)
        again = start(c)
        c.update(state="returned", error=wrong[-600:], reverted=back.returncode == 0, still_down=again[-300:])
    tmp = path + ".tmp"
    Path(tmp).write_text(json.dumps(c))
    os.replace(tmp, path)
    print(time.strftime("%Y-%m-%d %H:%M:%S"), c["state"], c.get("error", ""))


if __name__ == "__main__":
    main(sys.argv[1])
