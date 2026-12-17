"""Per-session model/effort settings and session delete (erases the chat's own files for good)."""
import asyncio
from pathlib import Path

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
            r = await c.post("/sessions", json={"dir": str(proj), "title": "t", "effort": "low", "make": True}, headers=H)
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
            assert proj.exists() and not [p for p in tmp_path.rglob("*") if s["id"] in p.name], "a deleted chat left files behind"
        finally:
            await c.close()
    asyncio.run(go())


def test_rename_a_chat(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "SESSIONS", tmp_path / "sessions")

    async def go():
        d = dm.Daemon(token=TOKEN)
        c = TestClient(TestServer(d.app()))
        await c.start_server()
        try:
            r = await c.post("/sessions", json={"title": "old"}, headers=H)
            s = await r.json()
            assert r.status == 201 and s["title"] == "old"
            r = await c.post(f"/sessions/{s['id']}/config", json={"title": "  a new\nname  "}, headers=H)
            got = await r.json()
            assert r.status == 200 and got["title"] == "a new name" and d.sessions[s["id"]].meta["title"] == "a new name"
            r = await c.post(f"/sessions/{s['id']}/config", json={"title": "x" * 150}, headers=H)
            assert len((await r.json())["title"]) == 120
            r = await c.post(f"/sessions/{s['id']}/config", json={"title": "   "}, headers=H)
            assert (await r.json())["title"] == "" and "title" not in d.sessions[s["id"]].meta
        finally:
            await c.close()
    asyncio.run(go())


def test_a_chat_without_a_folder_takes_its_own_along(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "SESSIONS", tmp_path / "sessions")

    async def go():
        d = dm.Daemon(token=TOKEN)
        c = TestClient(TestServer(d.app()))
        await c.start_server()
        try:
            r = await c.post("/sessions", json={"title": "t", "kind": "write"}, headers=H)  # an old client's kind is ignored
            s = await r.json()
            work = Path(s["dir"])
            assert r.status == 201 and s["chat"] is True and "kind" not in s
            (work / ".luma" / "render").mkdir(parents=True, exist_ok=True)
            (work / "page.html").write_text("x"), (work / ".luma" / "render" / "app.png").write_bytes(b"x")
            left = tmp_path / "sessions-deleting" / "old"  # a delete that a restart cut short
            left.mkdir(parents=True), d.load()
            assert not left.exists()
            assert work.is_dir() and work == (tmp_path / "sessions" / s["id"] / "work").resolve()
            assert (await c.delete(f"/sessions/{s['id']}", headers=H)).status == 200
            assert not work.exists() and s["id"] not in d.sessions
            assert not [p for p in tmp_path.rglob("*") if p.name in ("page.html", "app.png") or s["id"] in p.name]
        finally:
            await c.close()
    asyncio.run(go())
