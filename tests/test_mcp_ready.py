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
