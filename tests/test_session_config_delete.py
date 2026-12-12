"""Per-session model/effort settings and session delete (moves the folder to sessions-trash)."""
import asyncio

from aiohttp.test_utils import TestClient, TestServer

from lumacode import daemon as dm
from lumacode.config import PORT

TOKEN = "ab" * 16
H = {"Host": f"127.0.0.1:{PORT}", "X-Luma-Token": TOKEN}


def test_config_and_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "SESSIONS", tmp_path / "sessions")
    proj = tmp_path / "proj"

    async def go():
        d = dm.Daemon(token=TOKEN)
        c = TestClient(TestServer(d.app()))
        await c.start_server()
        try:
            r = await c.post("/sessions", json={"dir": str(proj), "kind": "build", "title": "t", "effort": "low"}, headers=H)
            s = await r.json()
            assert r.status == 201 and s["effort"] == "low" and s["model"] == ""
            r = await c.post(f"/sessions/{s['id']}/config", json={"effort": "xhigh", "model": "qwen4-35b-a3b"}, headers=H)
            assert (await r.json())["effort"] == "xhigh" and d.sessions[s["id"]].meta["model"] == "qwen4-35b-a3b"
            r = await c.post(f"/sessions/{s['id']}/config", json={"effort": "max"}, headers=H)
            assert r.status == 400
            r = await c.post(f"/sessions/{s['id']}/config", json={"effort": ""}, headers=H)
            assert "reasoning_effort" not in d.sessions[s["id"]].meta
            d.sessions[s["id"]].busy = True
            assert (await c.delete(f"/sessions/{s['id']}", headers=H)).status == 409
            d.sessions[s["id"]].busy = False
            assert (await c.delete(f"/sessions/{s['id']}", headers=H)).status == 200
            assert s["id"] not in d.sessions and not (tmp_path / "sessions" / s["id"]).exists()
            assert [p.name.split("-1")[0] for p in (tmp_path / "sessions-trash").iterdir()] and proj.exists()
        finally:
            await c.close()
    asyncio.run(go())
