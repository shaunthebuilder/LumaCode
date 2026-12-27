"""The project's own server: it runs, only on its port, and nothing is left behind."""
import json
import time
import urllib.request

import pytest

from lumacode import server
from lumacode.config import SRT
from lumacode.server import Server, answers, ports_of

pytestmark = pytest.mark.skipif(not SRT.exists(), reason="no sandbox here")
APP = """import http.server, os, socket, sys
def reach(port):
    s = socket.socket(); s.settimeout(1)
    try: s.connect(("127.0.0.1", port)); return "open"
    except PermissionError: return "refused by the sandbox"
    except OSError as e: return type(e).__name__
def read(p):
    try: return open(p).read()
    except OSError as e: return type(e).__name__
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers()
        self.wfile.write(repr({"other": reach(int(sys.argv[2])), "secret": read(sys.argv[3])}).encode())
print("ready"); http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
"""


def walls(d, closed=()):
    return {"denyRead": [str(x) for x in closed], "allowRead": [], "allowWrite": [str(d)], "denyWrite": []}


def test_it_reaches_its_own_port_and_nothing_else(tmp_path):
    (proj := tmp_path / "proj").mkdir()
    (secret := tmp_path / "secret").mkdir()
    (secret / "k").write_text("s3cret")
    (proj / "app.py").write_text(APP)
    import http.server
    import threading
    other = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    s = Server(f"python3 app.py 18841 {other.server_address[1]} {secret}/k", [18841], str(proj), walls(proj, [secret]))
    try:
        s.start(20)
        said = urllib.request.urlopen(s.url, timeout=5).read().decode()
        assert "refused by the sandbox" in said and "s3cret" not in said and "ready" in s.news()
        assert s.news() == "" or "GET" in s.lines[-1]
    finally:
        s.stop()
        other.shutdown()
    end = time.time() + 3
    while answers(18841) and time.time() < end:
        time.sleep(0.05)
    assert not answers(18841) and not s.alive


@pytest.mark.parametrize("code,words", [("import nothing_here", ["stopped at once", "nothing_here"]),
                                        ("import http.server as h; h.HTTPServer(('127.0.0.1', 18999), h.SimpleHTTPRequestHandler)", ["only listen on port 18842"]),
                                        ("import time; time.sleep(60)", ["nothing answered on port 18842"])])
def test_a_server_that_does_not_come_up_says_why(tmp_path, code, words):
    (tmp_path / "app.py").write_text(code)
    s = Server("python3 app.py", [18842], str(tmp_path), walls(tmp_path))
    with pytest.raises(ValueError) as e:
        s.start(2)
    assert all(w in str(e.value) for w in words) and not s.alive


def test_ports():
    assert ports_of("5173", [8000, 5173]) == [5173, 8000]
    for bad in (80, None, "x", True, server.PORT, 70000):
        with pytest.raises(ValueError):
            ports_of(bad)


def test_rules_that_moved_stop_it(tmp_path, monkeypatch):
    """If srt words its rules differently one day, the ports must not silently stay wide open."""
    sdk = tmp_path / "sdk.mjs"
    sdk.write_text("export const SandboxManager = { initialize: async () => {}, wrapWithSandboxArgv: async () => ({ argv: ['/bin/bash', '-c', 'echo ran'], env: {} }) };")
    monkeypatch.setattr(server, "SDK", sdk)
    s = Server("echo hi", [18843], str(tmp_path), walls(tmp_path))
    with pytest.raises(ValueError, match="rules have changed"):
        s.start(10)
    assert "ran" not in "\n".join(s.lines) and json.dumps(list(s.lines))
