import json
import socket
import subprocess
import sys
from types import SimpleNamespace

import pytest

from lumacode import cli, daemon as dm


def test_settings_disable_non_user_skill_levels(tmp_path, monkeypatch):
    monkeypatch.setattr(dm.skills, "place", lambda qh, kind, **k: None)
    monkeypatch.setattr(dm.memory, "build_context", lambda d, s="": "")
    monkeypatch.setattr(dm.mcp_http, "startup_line", lambda d: "")
    s = dm.Session.__new__(dm.Session)
    s.dir, s.meta = tmp_path, {"id": "t1", "kind": "write", "dir": str(tmp_path)}
    qh = s._qwen_home()
    cfg = json.loads((qh / "settings.json").read_text())
    assert cfg["skills"]["disabledLevels"] == ["project", "extension", "bundled"]
    assert cfg["ui"]["enableFollowupSuggestions"] is False
    # Qwen Code can't tell Qwen4 takes images from its name; without this read_file refuses every image
    mp = cfg["modelProviders"]["openai"][0]
    assert mp["id"] in dm.VISION_MODELS and mp["generationConfig"]["modalities"] == {"image": True}


def test_stop_pid_waits_kills_and_removes_pidfile(tmp_path):
    p = subprocess.Popen([sys.executable, "-c", "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"])
    pidf = tmp_path / "lumad.pid"
    pidf.write_text(str(p.pid))
    assert cli.stop_pid(p.pid, pidf, wait=0.3) == "killed"
    p.wait(timeout=5)
    assert not pidf.exists()


def test_stale_pid_detection(tmp_path):
    p = subprocess.Popen([sys.executable, "-c", "pass"]); p.wait()
    assert not cli._alive(p.pid) and cli._alive(None) is False


def test_start_names_busy_port(tmp_path, monkeypatch, capsys):
    srv = socket.socket(); srv.bind((cli.HOST, 0)); srv.listen(); port = srv.getsockname()[1]
    try:
        monkeypatch.setattr(cli, "PORT", port)
        monkeypatch.setattr(cli, "DATA", tmp_path)
        monkeypatch.setattr(cli, "up", lambda: False)
        (tmp_path / "lumad.pid").write_text("999999")  # stale
        real = cli.wait_ports_free
        monkeypatch.setattr(cli, "wait_ports_free", lambda wait=5.0: real(0.2))
        with pytest.raises(SystemExit) as e:
            cli.daemon("start")
        assert f"{cli.HOST}:{port}" in str(e.value)
        assert not (tmp_path / "lumad.pid").exists()
    finally:
        srv.close()
