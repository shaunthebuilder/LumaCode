"""Attachments: upload, sidecars, sanitising, prompt validation, model text."""
import asyncio
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from lumacode import daemon as dm
from lumacode.config import PORT
from lumacode.daemon import Daemon, Session

TOKEN = "ab" * 16
H = {"Host": f"127.0.0.1:{PORT}", "X-Luma-Token": TOKEN}
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def fake(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    sent = []

    async def submit(text, atts=None):
        sent.append((text, atts))
        return 1
    s = SimpleNamespace(id="s1", meta={"dir": str(root)}, submit=submit, subscribers=set())
    s.project_path = lambda rel: Session.project_path(s, rel)
    return s, sent, root


def run(s, fn):
    async def go():
        d = Daemon(token=TOKEN)
        d.sessions["s1"] = s
        c = TestClient(TestServer(d.app()))
        await c.start_server()
        try:
            return await fn(c)
        finally:
            d.sessions.clear()
            await c.close()
    return asyncio.run(go())


def form(files):
    f = aiohttp.FormData()
    for name, data in files:
        f.add_field("file", data, filename=name)
    return f


def make_docx(path):
    import docx
    d = docx.Document()
    d.add_heading("Notes for Ada", 1)
    d.add_paragraph("Sam reviewed the quarterly plan.")
    d.save(str(path))


def test_upload_sidecars_and_names(tmp_path):
    s, _, root = fake(tmp_path)
    src = tmp_path / "src"
    src.mkdir()
    make_docx(src / "notes.docx")
    files = [("a.txt", b"hello"), ("a.txt", b"again"), ("../../evil name!.png", PNG),
             ("notes.docx", (src / "notes.docx").read_bytes())]
    soffice = shutil.which("soffice") or ("/opt/homebrew/bin/soffice" if Path("/opt/homebrew/bin/soffice").exists() else None)
    if soffice and shutil.which("pdftotext"):
        subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", str(src), str(src / "notes.docx")],
                       capture_output=True, timeout=120)
        if (src / "notes.pdf").exists():
            files.append(("notes.pdf", (src / "notes.pdf").read_bytes()))

    async def fn(c):
        r = await c.post("/sessions/s1/attachments", data=form(files), headers=H)
        return r.status, await r.json()
    st, res = run(s, fn)
    assert st == 200
    by = {r["name"]: r for r in res}
    assert by["a.txt"]["path"] == "attachments/a.txt" and "a-2.txt" in by and "sidecar" not in by["a.txt"]
    assert "evil name.png" in by and by["evil name.png"]["type"] == "image"
    assert (root / "attachments/evil name.png").exists() and not list(tmp_path.glob("evil*"))
    dx = by["notes.docx"]
    assert "Sam reviewed" in (root / dx["sidecar"]).read_text()
    if "notes.pdf" in by:
        assert by["notes.pdf"]["pages"] >= 1 and "Sam" in (root / by["notes.pdf"]["sidecar"]).read_text()


def test_size_cap(tmp_path, monkeypatch):
    s, _, root = fake(tmp_path)
    monkeypatch.setattr(dm, "ATTACH_MAX_FILE", 10)

    async def fn(c):
        r = await c.post("/sessions/s1/attachments", data=form([("big.txt", b"x" * 100)]), headers=H)
        return r.status
    assert run(s, fn) == 413
    assert not (root / "attachments/big.txt").exists()


def test_prompt_attachment_validation(tmp_path):
    s, sent, root = fake(tmp_path)
    (root / "attachments").mkdir()
    (root / "attachments/r.txt").write_text("x")
    (tmp_path / "secret.txt").write_text("x")

    async def fn(c):
        bad = await c.post("/sessions/s1/prompt", json={"text": "hi", "attachments": ["../secret.txt"]}, headers=H)
        ok = await c.post("/sessions/s1/prompt", json={"text": "hi", "attachments": ["attachments/r.txt"]}, headers=H)
        return bad.status, ok.status
    assert run(s, fn) == (400, 202)
    assert sent == [("hi", ["attachments/r.txt"])]


def test_model_text_gets_block_user_event_does_not(tmp_path):
    root = tmp_path / "proj"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments/report.pdf").write_bytes(b"%PDF")
    (root / "attachments/report.pdf.txt").write_text("page one\fpage two\f")
    (root / "attachments/chart.png").write_bytes(PNG)
    events, prompts = [], []

    class Acp:
        async def request(self, method, params):
            prompts.append(params["prompt"][0]["text"])
            return {"stopReason": "end_turn"}

    async def emit(t, d):
        events.append((t, d))

    async def noop():
        pass
    s = SimpleNamespace(id="s1", meta={"dir": str(root), "kind": "build"}, emit=emit, ensure_acp=noop, wait_mcp=noop,
                        save=lambda: None, acp=Acp(), acp_sid="a1")
    s._follow_up = lambda text, stop: Session._follow_up(s, text, stop)
    asyncio.run(Session._run_prompt(s, "summarise this", ["attachments/report.pdf", "attachments/chart.png"]))
    user = [d for t, d in events if t == "user"][0]
    assert user["text"] == "summarise this" and user["attachments"] == ["attachments/report.pdf", "attachments/chart.png"]
    text = prompts[0]
    assert "[Attached files]" in text
    assert "- attachments/report.pdf (PDF, 2 pages; text in attachments/report.pdf.txt; read_file shows the pages)" in text
    assert "attachments/chart.png (image; look at it with read_file" in text
