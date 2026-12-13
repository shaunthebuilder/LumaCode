"""Open-web proxy for sessions whose skill reads the web (the news skill: feeds, then every article and picture
they link to, on hosts nobody can list ahead of time).

srt can't allow "any site", but it can hand every HTTP(S) connection to an outside proxy (network.httpProxyPort).
This is that proxy. It admits public addresses on ports 80 and 443 and LumaCode's model gateway, and refuses
everything else: loopback, the local network, link-local and LumaCode's own control API. It checks the address
a name resolves to and connects to that same address, so a name can't be re-pointed at a local one in between.
The sandbox's filesystem rules are untouched.

The browser gets its own strict listener, which refuses the model gateway too.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
from functools import partial
from urllib.parse import urlsplit

from .gateway import GW_PORT

log = logging.getLogger("lumad.webproxy")
WEB_PROXY_PORT = GW_PORT + 1
BROWSER_PROXY_PORT = GW_PORT + 2
PORTS = {80, 443}
LOCAL_NAMES = {"127.0.0.1", "localhost", "::1"}
HEAD_LIMIT = 64 * 1024


def public(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%")[0])
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def resolve(host: str, port: int, strict: bool = False) -> str:
    """The address to dial, or raise PermissionError with the reason."""
    if host.lower() in LOCAL_NAMES:
        if port == GW_PORT and not strict:
            return "127.0.0.1"
        raise PermissionError(f"{host}:{port} is on this Mac")
    if port not in PORTS:
        raise PermissionError(f"port {port} is not 80 or 443")
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=1)  # SOCK_STREAM
    addrs = [i[4][0] for i in infos]
    if not addrs:
        raise PermissionError(f"{host} has no address")
    bad = [a for a in addrs if not public(a)]
    if bad:
        raise PermissionError(f"{host} points at a private address ({bad[0]})")
    return addrs[0]


async def _pipe(r: asyncio.StreamReader, w: asyncio.StreamWriter, half_close: bool) -> None:
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
        if half_close and w.can_write_eof():
            w.write_eof()
            return
    except (ConnectionError, OSError, asyncio.IncompleteReadError):
        pass
    if not half_close:
        w.close()


def _refuse(w: asyncio.StreamWriter, code: int, reason: str) -> None:
    body = f"LumaCode web proxy: {reason}\n".encode()
    w.write(f"HTTP/1.1 {code} {'Forbidden' if code == 403 else 'Bad Gateway'}\r\nContent-Type: text/plain\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)


async def handle(cr: asyncio.StreamReader, cw: asyncio.StreamWriter, strict: bool = False) -> None:
    sw = None
    try:
        head = await cr.readuntil(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        method, target, version = lines[0].split(" ", 2)
        if method.upper() == "CONNECT":
            host, _, p = target.rpartition(":")
            host, port = host.strip("[]"), int(p)
        else:
            u = urlsplit(target)
            if u.scheme != "http" or not u.hostname:
                raise PermissionError("only http:// URLs or CONNECT tunnels")
            host, port = u.hostname, u.port or 80
        try:
            addr = await resolve(host, port, strict)
            sr, sw = await asyncio.wait_for(asyncio.open_connection(addr, port), 15)
        except PermissionError as e:
            log.info("webproxy refused %s:%s: %s", host, port, e)
            _refuse(cw, 403, str(e))
            return
        except (OSError, asyncio.TimeoutError) as e:
            _refuse(cw, 502, f"could not reach {host}:{port} ({e.__class__.__name__})")
            return
        if method.upper() == "CONNECT":
            cw.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        else:
            path = (u.path or "/") + (f"?{u.query}" if u.query else "")
            keep = [l for l in lines[1:] if l and not l.lower().startswith(("proxy-", "connection:", "keep-alive:"))]
            sw.write("\r\n".join([f"{method} {path} {version}", *keep, "Connection: close", "", ""]).encode("latin-1"))
        await cw.drain()
        up = asyncio.ensure_future(_pipe(cr, sw, half_close=True))
        await _pipe(sr, cw, half_close=False)
        up.cancel()
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError, ConnectionError, OSError) as e:
        log.debug("webproxy: dropped a connection: %s", e)
    finally:
        for w in (sw, cw):
            if w is not None:
                w.close()


async def start(port: int = WEB_PROXY_PORT, strict: bool = False) -> asyncio.base_events.Server:
    return await asyncio.start_server(partial(handle, strict=strict), "127.0.0.1", port, limit=HEAD_LIMIT)
