"""API lock: Host/Origin checks, token auth, open /health."""
import asyncio

from aiohttp.test_utils import TestClient, TestServer

from lumacode.config import PORT
from lumacode.daemon import Daemon

TOKEN = "ab" * 16
HOST = {"Host": f"127.0.0.1:{PORT}"}


def get(path: str, headers: dict) -> tuple[int, object]:
    async def go():
        c = TestClient(TestServer(Daemon(token=TOKEN).app()))
        await c.start_server()
        try:
            r = await c.get(path, headers=headers)
            body = await r.json() if r.content_type == "application/json" else await r.text()
            return r.status, body
        finally:
            await c.close()
    return asyncio.run(go())


def test_no_token_401():
    status, body = get("/status", headers=HOST)
    assert status == 401


def test_wrong_token_401():
    status, body = get("/status", headers={**HOST, "X-Luma-Token": "cd" * 16})
    assert status == 401


def test_bad_host_403():
    status, body = get("/status", headers={"Host": "evil.example:7788", "X-Luma-Token": TOKEN})
    assert status == 403


def test_bad_origin_403():
    status, body = get("/status", headers={**HOST, "Origin": "http://evil.example", "X-Luma-Token": TOKEN})
    assert status == 403


def test_good_request_200():
    status, body = get("/status", headers={**HOST, "Origin": f"http://localhost:{PORT}", "X-Luma-Token": TOKEN})
    assert status == 200


def test_health_open():
    status, body = get("/health", headers={"Host": f"localhost:{PORT}"})
    assert status == 200
    assert body == {"ok": True}


def test_kind_picker_body_and_fallback():
    import asyncio
    from lumacode import kinds
    b = kinds.body("Draft an email to my manager")
    assert [o["id"] for o in b["options"]] == ["write", "build", "research"] and "question" in b
    r = asyncio.run(kinds.pick("x", {"url": "http://127.0.0.1:9/v1/judgments", "timeout_s": 1}, default="research"))
    assert r["kind"] == "research" and "error" in r
