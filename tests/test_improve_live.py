"""Going live, taking back, and bringing the old version back when the new one doesn't start. Fake LumaCodes, real git and processes."""
import json
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from lumacode.improve import live, revive

SERVER = """
import http.server, os, sys
from pathlib import Path
{crash}
(Path(os.environ["LUMACODE_HOME"]) / "lumad.pid").write_text(str(os.getpid()))
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"{version}")
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", {port}), H).serve_forever()
"""


def git(d, *a):
    return subprocess.run(["git", "-C", str(d), "-c", "user.name=T", "-c", "user.email=t@example.com", *a], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    d = tmp_path / "repo"
    (d / "lumacode").mkdir(parents=True)

    def version(v, crash=""):
        (d / "lumacode" / "daemon.py").write_text(textwrap.dedent(SERVER).format(version=v, crash=crash, port=port))
        git(d, "add", "-A")
        git(d, "commit", "-qm", v)
        return git(d, "rev-parse", "HEAD")
    (d / "lumacode").joinpath("__init__.py").touch()
    git(d, "init", "-q", "-b", "main")
    git(d, "config", "user.name", "T")
    git(d, "config", "user.email", "t@example.com")
    return d, port, version


def landing(tmp_path, d, port, sha, pid):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (home / "api.token").write_text("t")
    f = home / "landing.json"
    f.write_text(json.dumps({"state": "starting", "sha": sha, "repo": str(d), "pid": pid, "port": port, "python": sys.executable, "data": str(home), "file": str(f)}))
    return f


def said(port):
    import urllib.request
    return urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5).read().decode()


@pytest.mark.parametrize("crash,state,now", [("", "up", "new"), ("raise SystemExit('broken')", "returned", "old")])
def test_restart_and_return(tmp_path, repo, monkeypatch, crash, state, now):
    d, port, version = repo
    monkeypatch.setattr(revive, "WAIT", 6)
    monkeypatch.setattr(revive, "STEADY", 0.5)
    version("old")
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # stands for the LumaCode that's running
    sha = version("new", crash)
    f = landing(tmp_path, d, port, sha, sleeper.pid)
    import threading
    threading.Thread(target=sleeper.wait, daemon=True).start()  # so the ended process doesn't linger as a zombie
    try:
        revive.main(str(f))
        r = json.loads(f.read_text())
        assert r["state"] == state, r
        assert said(port) == now
        if state == "returned":
            assert r["reverted"] and "broken" in r["error"] and git(d, "log", "-1", "--format=%s").startswith("Revert")
    finally:
        if pid := revive.pid_of(json.loads(f.read_text())):
            revive.end(pid)


def test_merge_and_take_back(tmp_path, repo):
    d, _, version = repo
    base = version("one")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(d), str(clone))
    (clone / "new.txt").write_text("x\n")
    git(clone, "add", "-A")
    git(clone, "commit", "-qm", "self: add")
    sha = live.merge(d, clone, "HEAD", base)
    assert (d / "new.txt").exists() and git(d, "rev-parse", "HEAD") == sha
    with pytest.raises(live.CantNow, match="changed meanwhile"):
        live.merge(d, clone, "HEAD", base)
    (d / "new.txt").write_text("mine\n")
    with pytest.raises(live.CantNow, match="aren't committed"):
        live.take_back(d, sha)
    git(d, "checkout", "--", "new.txt")
    live.take_back(d, sha)
    assert not (d / "new.txt").exists()
    git(d, "checkout", "-qb", "other")
    with pytest.raises(live.CantNow, match="main branch"):
        live.ready(d)


def test_settings(monkeypatch, tmp_path):
    known = [{"id": "m", "sampling": {"temperature": 0.6}}]
    assert live.clean_setting({"id": "m", "sampling": {"temperature": 0.4, "evil": 1, "top_p": 9}}, known) == {"id": "m", "sampling": {"temperature": 0.4}}
    assert live.clean_setting({"id": "m", "sampling": {"temperature": 0.6}}, known) is None  # that's what it uses now
    assert live.clean_setting({"id": "other", "sampling": {"top_p": 0.9}}, known) is None
    kept = {"models": known, "voice_skill": "v"}
    monkeypatch.setattr(live.crafts, "load_settings", lambda: json.loads(json.dumps(kept)))
    monkeypatch.setattr(live.crafts, "save_settings", lambda s: kept.update(s))
    assert live.set_sampling("m", {"temperature": 0.4}) == {"temperature": 0.6}
    assert kept["models"][0]["sampling"] == {"temperature": 0.4} and kept["voice_skill"] == "v"
    live.set_sampling("m", {})
    assert "sampling" not in kept["models"][0]


def test_only_what_runs_needs_a_restart():
    assert live.needs_restart(["docs/a.md", "lumacode/web.py"]) and not live.needs_restart(["ui/app.js", "docs/a.md", "tests/test_a.py"])
