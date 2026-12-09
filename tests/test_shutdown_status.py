"""Shutdown closes open streams quickly; sessions report an error status."""
import asyncio
import time
from types import SimpleNamespace

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from lumacode.config import PORT
from lumacode.daemon import Daemon
from tests.test_ui import fake_session

TOKEN = "ab" * 16
HOST = {"Host": f"127.0.0.1:{PORT}"}


def test_shutdown_with_open_ws_is_fast(tmp_path):
    d = Daemon(token=TOKEN)
    s, _ = fake_session(tmp_path, 1)
    d.sessions["s1"] = s

    async def go():
        runner = web.AppRunner(d.app(), shutdown_timeout=30)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        async with aiohttp.ClientSession() as cs:
            ws = await cs.ws_connect(f"http://127.0.0.1:{port}/sessions/s1/stream",
                                     headers={"Host": HOST["Host"]}, protocols=("luma", "luma-token." + TOKEN))
            await ws.receive(timeout=2)
            t0 = time.monotonic()
            await runner.cleanup()
            took = time.monotonic() - t0
            msg = await ws.receive(timeout=2)
            return took, msg.type, ws.close_code
    took, mtype, code = asyncio.run(go())
    assert took < 3, took
    assert mtype in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING)


async def _noop():
    pass


def _sess(meta, alive):
    return SimpleNamespace(id="s1", busy=False, subscribers=set(), meta={"dir": "/tmp/x", "created": "t", **meta},
                           acp=SimpleNamespace(alive=alive, close=_noop) if alive is not None else None)


def test_error_status():
    async def fn(c, s):
        r = await c.get("/sessions/s1", headers={**HOST, "X-Luma-Token": TOKEN})
        return await r.json()

    def status(s):
        d = Daemon(token=TOKEN)
        d.sessions["s1"] = s

        async def go():
            c = TestClient(TestServer(d.app()))
            await c.start_server()
            try:
                return await fn(c, s)
            finally:
                await c.close()
        return asyncio.run(go())
    assert status(_sess({}, False))["status"] == "error"          # agent exited unexpectedly
    assert status(_sess({"error": "boom"}, None))["status"] == "error"  # last turn failed
    assert status(_sess({}, None))["status"] == "idle"
    assert status(_sess({"status": "ended"}, None))["status"] == "ended"
