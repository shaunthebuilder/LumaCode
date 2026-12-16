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
from lumacode.daemon import Daemon, Session, attached, prompt_pictures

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
    from PIL import Image
    Image.new("RGB", (40, 30), "white").save(root / "attachments/chart.png")
    events, prompts = [], []

    class Acp:
        alive = True

        async def request(self, method, params):
            prompts.append(params["prompt"])
            return {"stopReason": "end_turn"}

    async def emit(t, d):
        events.append((t, d))

    async def noop():
        pass
    s = SimpleNamespace(id="s1", meta={"dir": str(root)}, emit=emit, ensure_acp=noop, wait_mcp=noop, forget_key=lambda: None,
                        save=lambda: None, acp=Acp(), acp_sid="a1")
    for m in ("_follow_up", "_heard", "_fresh", "_turn", "show_files"):
        setattr(s, m, getattr(Session, m).__get__(s))
    asyncio.run(Session._run_prompt(s, "summarise this", ["attachments/report.pdf", "attachments/chart.png"]))
    user = [d for t, d in events if t == "user"][0]
    assert user["text"] == "summarise this" and user["attachments"] == ["attachments/report.pdf", "attachments/chart.png"]
    text = prompts[0][0]["text"]
    assert "[Attached files]" in text
    assert "- attachments/report.pdf (PDF, 2 pages; text in attachments/report.pdf.txt; read_file shows the pages)" in text
    assert "<<<\npage one\npage two\n>>>" in text  # short enough to be in the message itself
    assert "attachments/chart.png (picture 1 below)" in text
    assert [p["type"] for p in prompts[0]] == ["text", "image"] and prompts[0][1]["mimeType"] == "image/jpeg"
    assert s.meta["pictures"] == ["attachments/chart.png"]


def test_long_attachments_stay_files(tmp_path):
    (tmp_path / "long.txt").write_text("x" * 13000)
    (tmp_path / "bad.png").write_bytes(b"not a picture")
    out = attached(["long.txt", "bad.png"], tmp_path)
    assert "long.txt" in out and "xxxx" not in out and "<<<" not in out
    assert prompt_pictures(["bad.png"], tmp_path) == []


# ---- zip pipeline: unzip, convert HEIC, load ------------------------------------
def make_heic(tmp_path):
    png = tmp_path / "p.png"
    subprocess.run(["sips", "-s", "format", "png", "-z", "64", "48", "/System/Library/CoreServices/CoreTypes.bundle/"
                    "Contents/Resources/GenericDocumentIcon.icns", "--out", str(png)], capture_output=True)
    heic = tmp_path / "p.heic"
    subprocess.run(["sips", "-s", "format", "heic", str(png), "--out", str(heic)], capture_output=True)
    if not heic.exists():
        pytest.skip("sips can't write HEIC here")
    return heic.read_bytes()


def make_zip(entries):
    import io
    import zipfile
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for name, data in entries:
            z.writestr(name, data)
    return b.getvalue()


@pytest.mark.skipif(not shutil.which("sips"), reason="macOS sips needed")
def test_zip_unpacks_converts_and_lists(tmp_path):
    s, _, root = fake(tmp_path)
    heic = make_heic(tmp_path)
    z = make_zip([("Scans/IMG_1.HEIC", heic), ("Scans/IMG_2.heic", heic), ("Scans/notes.txt", b"unit 2"),
                  ("__MACOSX/Scans/._IMG_1.HEIC", b"junk"), ("Scans/.DS_Store", b"junk"),
                  ("../escape.txt", b"x"), ("/abs.txt", b"x")])

    async def fn(c):
        r = await c.post("/sessions/s1/attachments", data=form([("Archive.zip", z)]), headers=H)
        return r.status, await r.json()
    st, res = run(s, fn)
    assert st == 200 and len(res) == 1
    it = res[0]
    assert it["type"] == "zip" and it["folder"] == "attachments/Archive" and it["files"] == 3 and it["converted"] == 2
    assert sorted(it["skipped"]) == ["../escape.txt (unsafe path)", "/abs.txt (unsafe path)"]
    out = root / "attachments/Archive/Scans"
    assert sorted(p.name for p in out.iterdir()) == ["IMG_1.jpg", "IMG_2.jpg", "notes.txt"]
    assert (out / "IMG_1.jpg").read_bytes()[:2] == b"\xff\xd8"  # real JPEG
    assert not (tmp_path / "escape.txt").exists() and not (root / "escape.txt").exists()
    text = dm.describe_attachment("attachments/Archive.zip", root)
    assert text.startswith("- attachments/Archive.zip (zip, unpacked into attachments/Archive/: 3 files; "
                           "2 HEIC photos converted to JPEG)")
    assert "  - attachments/Archive/Scans/IMG_1.jpg (image; look at it with read_file)" in text
    assert "skipped: " in text


@pytest.mark.skipif(not shutil.which("sips"), reason="macOS sips needed")
def test_loose_heic_becomes_jpeg(tmp_path):
    s, _, root = fake(tmp_path)
    heic = make_heic(tmp_path)

    async def fn(c):
        r = await c.post("/sessions/s1/attachments", data=form([("IMG_9.HEIC", heic)]), headers=H)
        return await r.json()
    it = run(s, fn)[0]
    assert it["path"] == "attachments/IMG_9.jpg" and it["name"] == "IMG_9.jpg" and it["type"] == "image"
    assert not (root / "attachments/IMG_9.HEIC").exists()


def test_zip_caps(tmp_path, monkeypatch):
    s, _, root = fake(tmp_path)
    monkeypatch.setattr(dm, "ATTACH_MAX_FILE", 10)    # files 10 B, zips 2000 B
    monkeypatch.setattr(dm, "ATTACH_MAX_ZIP", 2000)
    z = make_zip([("small.txt", b"ok"), ("big.txt", b"x" * 50)])

    async def fn(c):
        ok = await c.post("/sessions/s1/attachments", data=form([("a.zip", z)]), headers=H)
        big = await c.post("/sessions/s1/attachments", data=form([("b.zip", b"x" * 3000)]), headers=H)
        plain = await c.post("/sessions/s1/attachments", data=form([("c.txt", b"x" * 50)]), headers=H)
        return await ok.json(), big.status, (await big.json())["error"], plain.status
    ok, big, err, plain = run(s, fn)
    assert ok[0]["files"] == 1 and ok[0]["skipped"] == ["big.txt (over 50 MB)"]
    assert (big, plain) == (413, 413) and "200 MB for a zip" in err


def test_safe_name_alphabets():
    import unicodedata
    assert dm.safe_name("हिंदी.pdf") == "हिंदी.pdf"
    assert dm.safe_name("café.docx") == "café.docx"
    assert dm.safe_name("cafe\u0301.pdf") == unicodedata.normalize("NFC", "caf\u00e9.pdf")
    assert dm.safe_name("४२.xlsx") == "४२.xlsx"  # Devanagari digits
    assert dm.safe_name("..\\x00/.hidden name.txt") == "hidden name.txt"  # no traversal, dots, control chars
    assert dm.safe_name("ab\x01cd.txt") == "ab_cd.txt"
    assert dm.safe_name("report v2.pdf") == "report v2.pdf"


def test_bad_zip_is_kept_with_note(tmp_path):
    s, _, root = fake(tmp_path)

    async def fn(c):
        return await (await c.post("/sessions/s1/attachments", data=form([("x.zip", b"not a zip")]), headers=H)).json()
    it = run(s, fn)[0]
    assert it["note"].startswith("not a readable zip") and (root / "attachments/x.zip").exists()
