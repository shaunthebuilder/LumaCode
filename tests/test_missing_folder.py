"""A typed folder that isn't there is named, not quietly made into an empty place to work."""
import asyncio
import os

from aiohttp.test_utils import TestClient, TestServer

from lumacode import daemon as dm
from lumacode.config import PORT

TOKEN = "ab" * 16
H = {"Host": f"127.0.0.1:{PORT}", "X-Luma-Token": TOKEN}


def test_a_typed_folder_that_is_not_there_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "SESSIONS", tmp_path / "sessions")
    gone, real = tmp_path / "no-such-folder", os.path.realpath(tmp_path / "no-such-folder")

    async def go():
        d = dm.Daemon(token=TOKEN)
        c = TestClient(TestServer(d.app()))
        await c.start_server()
        try:
            r = await c.post("/sessions", json={"dir": str(gone), "title": "t"}, headers=H)
            got = await r.json()
            assert r.status == 400 and got["missing"] == real and real in got["error"], got
            assert not gone.exists() and not d.sessions, "a folder was made, or a chat started in it"
            r = await c.post("/sessions", json={"dir": str(gone), "title": "t", "make": True}, headers=H)
            got = await r.json()
            assert r.status == 201 and gone.is_dir() and d.sessions[got["id"]].meta["dir"] == real, got
        finally:
            await c.close()
    asyncio.run(go())


def test_the_window_offers_to_make_the_folder_it_named():
    from pathlib import Path

    js = (Path(__file__).resolve().parent.parent / "ui" / "app.js").read_text()
    assert "Object.assign(new Error(" in js and "{ data }" in js, "the error body never reaches startFromHome"
    assert "make: makeFolder" in js and "e.data?.missing" in js and '"Create it"' in js