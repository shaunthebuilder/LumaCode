"""The open-web proxy admits public sites and the model gateway, and nothing else on this Mac or the LAN."""
import asyncio
import socket

import pytest
from aiohttp import web

from lumacode import webproxy


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize("host,port,ok", [
    ("93.184.215.14", 443, True), ("93.184.215.14", 22, False), ("10.0.0.5", 443, False),
    ("192.168.1.10", 80, False), ("169.254.169.254", 80, False), ("localhost", 7788, False),
    ("127.0.0.1", webproxy.GW_PORT, True), ("::ffff:127.0.0.1", 443, False),
])
def test_resolve_rules(host, port, ok):
    async def go():
        return await webproxy.resolve(host, port)
    if ok:
        assert asyncio.run(go())
    else:
        with pytest.raises(PermissionError):
            asyncio.run(go())


def test_proxies_gateway_both_ways(monkeypatch):
    gw, px = _free_port(), _free_port()
    monkeypatch.setattr(webproxy, "GW_PORT", gw)

    async def go():
        app = web.Application()
        app.router.add_get("/hi", lambda r: web.Response(text="hello " + r.headers.get("Connection", "")))
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", gw).start()
        server = await webproxy.start(px)
        out = []
        # plain http, absolute-form
        r, w = await asyncio.open_connection("127.0.0.1", px)
        w.write(f"GET http://127.0.0.1:{gw}/hi HTTP/1.1\r\nHost: 127.0.0.1\r\nProxy-Connection: keep-alive\r\n\r\n".encode())
        out.append((await r.read()).decode())
        w.close()
        # CONNECT tunnel
        r, w = await asyncio.open_connection("127.0.0.1", px)
        w.write(f"CONNECT 127.0.0.1:{gw} HTTP/1.1\r\n\r\n".encode())
        assert (await r.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 200")
        w.write(b"GET /hi HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
        out.append((await r.read()).decode())
        w.close()
        # refused: the control API port
        r, w = await asyncio.open_connection("127.0.0.1", px)
        w.write(b"CONNECT 127.0.0.1:7788 HTTP/1.1\r\n\r\n")
        out.append((await r.read()).decode())
        w.close()
        server.close()
        await runner.cleanup()
        return out
    plain, tunnel, refused = asyncio.run(go())
    assert plain.startswith("HTTP/1.1 200") and plain.endswith("hello close")
    assert tunnel.startswith("HTTP/1.1 200") and "hello" in tunnel
    assert refused.startswith("HTTP/1.1 403") and "on this Mac" in refused
