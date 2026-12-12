import asyncio
import socket
import time

from lumacode import mcp_http
from lumacode.daemon import Session
from lumacode.gateway import Gateway


class Fake:
    def __init__(self):
        self.mcp_ready = asyncio.Event()
        self.mcp_waited = False
        self.events = []
        self.meta = {"dir": "/tmp"}
        self.plan = []

    async def emit(self, kind, data):
        self.events.append((kind, data))


def test_first_prompt_waits_for_tools_list():
    async def go():
        f = Fake()
        async def lister():
            await asyncio.sleep(0.05)
            await mcp_http.handle(f, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        asyncio.create_task(lister())
        await Session.wait_mcp(f, timeout=2)
        assert f.events[0][0] == "mcp_ready" and f.events[0][1]["wait_s"] >= 0.04
        await Session.wait_mcp(f, timeout=2)  # second prompt does not wait or emit
        assert len(f.events) == 1
    asyncio.run(go())


def test_first_prompt_times_out():
    async def go():
        f = Fake()
        await Session.wait_mcp(f, timeout=0.05)
        assert f.events[0][0] == "mcp_timeout"
    asyncio.run(go())


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def test_gateway_start_stop_start_frees_port():
    async def go():
        port = _free_port()
        class D: sessions = {}
        for _ in range(3):
            g = Gateway(D())
            t0 = time.monotonic()
            await g.start(port=port)
            await g.stop()
            assert time.monotonic() - t0 < 2
            s = socket.socket(); s.bind(("127.0.0.1", port)); s.close()  # port is free now
    asyncio.run(go())


def test_qwen_code_waits_for_our_tools_before_the_first_call(tmp_path, monkeypatch):
    """tools/list being served isn't the same as registered: the first call used to go out without update_plan."""
    from lumacode import daemon, memory
    monkeypatch.setattr(daemon, "SESSIONS", tmp_path / "s")
    monkeypatch.setattr(memory, "PROFILE", tmp_path / "profile.md")
    (tmp_path / "s").mkdir()
    got = {}

    class Acp:
        def __init__(self, *a):
            self.alive = True

        async def start(self, argv, cwd, env, err):
            got.update(env)

        async def request(self, method, *a, **k):
            return {"sessionId": "x"}
    monkeypatch.setattr(daemon, "AcpClient", Acp)
    monkeypatch.setattr(Session, "_qwen_home", lambda self: tmp_path)
    monkeypatch.setattr(Session, "_argv", lambda self: [])
    s = daemon.Daemon().create(str(tmp_path / "p"), "t")
    asyncio.run(s.ensure_acp())
    assert got["QWEN_CODE_LEGACY_MCP_BLOCKING"] == "1"
