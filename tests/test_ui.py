"""Web UI serving, WebSocket subprotocol auth, stream since=, cancel."""
import asyncio
import json
from types import SimpleNamespace

import aiohttp
from aiohttp.test_utils import TestClient, TestServer

from lumacode.config import PORT
from lumacode.daemon import Daemon

TOKEN = "ab" * 16
HOST = {"Host": f"127.0.0.1:{PORT}"}


def run(d, fn):
    async def go():
        c = TestClient(TestServer(d.app()))
        await c.start_server()
        try:
            return await fn(c)
        finally:
            await c.close()
    return asyncio.run(go())


def fake_session(tmp_path, n=3):
    ev = tmp_path / "events.jsonl"
    ev.write_text("".join(json.dumps({"type": "user", "i": i}) + "\n" for i in range(n)))
    sent = []

    class Acp:
        alive = True

        async def notify(self, method, params):
            sent.append((method, params))

        async def close(self):
            pass
    return SimpleNamespace(id="s1", events=ev, subscribers=set(), acp=Acp(), acp_sid="acp-1", meta={}), sent


def test_ui_served_without_token_with_headers():
    async def fn(c):
        out = []
        for p in ("/ui", "/ui/app.js", "/ui/app.css"):
            r = await c.get(p, headers=HOST)
            out.append((r.status, r.headers.get("Content-Security-Policy", ""), r.headers.get("X-Content-Type-Options"),
                        r.headers.get("Referrer-Policy")))
        bad = await c.get("/ui/../daemon.py", headers=HOST)
        evil = await c.get("/ui", headers={"Host": "evil.example"})
        return out, bad.status, evil.status
    out, bad, evil = run(Daemon(token=TOKEN), fn)
    for status, csp, nosniff, ref in out:
        assert status == 200
        assert "frame-ancestors 'none'" in csp and "ws://127.0.0.1:7788" in csp
        assert nosniff == "nosniff" and ref == "no-referrer"
    assert bad in (401, 404) and evil == 403


def test_vendor_served():
    async def fn(c):
        res = {}
        for n in ("marked.min.js", "purify.min.js", "highlight.min.js", "hl-light.min.css", "nope.js"):
            r = await c.get("/ui/vendor/" + n, headers=HOST)
            res[n] = (r.status, len(await r.read()))
        return res
    res = run(Daemon(token=TOKEN), fn)
    assert res["nope.js"][0] == 404
    for n in ("marked.min.js", "purify.min.js", "highlight.min.js", "hl-light.min.css"):
        assert res[n][0] == 200 and res[n][1] > 1000


def test_ws_subprotocol_token_and_since(tmp_path):
    d = Daemon(token=TOKEN)
    s, _ = fake_session(tmp_path, 5)
    d.sessions["s1"] = s

    async def fn(c):
        ws = await c.ws_connect("/sessions/s1/stream?since=2", headers=HOST, protocols=("luma", "luma-token." + TOKEN))
        proto = ws.protocol
        got = [json.loads((await ws.receive(timeout=2)).data)["i"] for _ in range(3)]
        await ws.close()
        refused = None
        try:
            await c.ws_connect("/sessions/s1/stream", headers=HOST, protocols=("luma",))
        except aiohttp.WSServerHandshakeError as e:
            refused = e.status
        try:
            await c.ws_connect("/sessions/s1/stream", headers=HOST, protocols=("luma", "luma-token." + "cd" * 16))
        except aiohttp.WSServerHandshakeError as e:
            refused = (refused, e.status)
        return proto, got, refused
    proto, got, refused = run(d, fn)
    assert proto == "luma"
    assert got == [2, 3, 4]
    assert refused == (401, 401)


def test_cancel_reaches_acp(tmp_path):
    d = Daemon(token=TOKEN)
    s, sent = fake_session(tmp_path)
    d.sessions["s1"] = s

    async def fn(c):
        r = await c.post("/sessions/s1/cancel", headers={**HOST, "X-Luma-Token": TOKEN})
        return r.status, await r.json()
    status, body = run(d, fn)
    assert status == 200 and body == {"cancelled": True}
    assert sent == [("session/cancel", {"sessionId": "acp-1"})]


def test_ui_csp_allows_preview_origin():
    from lumacode.daemon import UI_HEADERS
    csp = UI_HEADERS["Content-Security-Policy"]
    assert "img-src 'self' data: blob: http://127.0.0.1:7789" in csp
    assert "frame-src http://127.0.0.1:7789" in csp


def test_preview_ui_wiring():
    from pathlib import Path
    ui = Path(__file__).resolve().parent.parent / "ui"
    js, html = (ui / "app.js").read_text(), (ui / "index.html").read_text()
    assert 'case "artifact"' in js and 'case "draft"' in js
    assert '"allow-scripts allow-forms allow-modals"' in js and "allow-same-origin" not in js
    assert "DOMPurify.sanitize" in js and "ClipboardItem" in (ui / "drafts.js").read_text() and "luma-preview" in js
    for i in ("preview", "pv-open", "pv-reveal", "pv-close", "preview-toggle"):
        assert f'id="{i}"' in html


def test_attachment_and_diff_ui_wiring():
    from pathlib import Path
    ui = Path(__file__).resolve().parent.parent / "ui"
    js, html = (ui / "app.js").read_text(), (ui / "index.html").read_text()
    for i in ("attach-btn", "file-input", "chips", "drop-overlay"):
        assert f'id="{i}"' in html
    assert 'for="file-input"' in html
    assert "/attachments`" in js and '"paste"' in js and '"drop"' in js and "Show changes" in js


def test_home_palette_theme_wiring():
    from pathlib import Path
    ui = Path(__file__).resolve().parent.parent / "ui"
    js, html = (ui / "app.js").read_text(), (ui / "index.html").read_text()
    for i in ("home", "h-input", "h-dir", "h-dir-menu", "h-attach", "h-start", "search-btn",
              "palette", "pal-input", "pal-list", "toasts", "c-meta", "inbox-btn", "settings-btn", "send"):
        assert f'id="{i}"' in html
    assert "window.lumaNewSession" in js and "luma-theme" in js and "prefers-reduced-motion" in (ui / "app.css").read_text()
    assert "decideApproval" in js and "renderSettings" in js and "/kinds`" in js
    # skills are picked with / or @, folders through the native picker or a new project, no per-kind checkboxes
    assert "skillMenu(" in js and "pickFolder" in js and '"/projects"' in js and 'type = "checkbox"' not in js


def test_loop_ui_wiring():
    from pathlib import Path
    ui = Path(__file__).resolve().parent.parent / "ui"
    js, html = (ui / "app.js").read_text(), (ui / "index.html").read_text()
    for i in ("h-goal", "c-goal", "run-bar", "queued", "h-loop", "h-loopf", "c-loop", "c-loopf", "h-dir-btn", "h-dir-menu"):
        assert f'id="{i}"' in html
    for f in ("runWords", "renderRun", "lumaOpenLoop", "folderMenu", '"Start a loop"', "minutes"):
        assert f in js
    # the round send button holds an icon; putting words in it broke it (2026-12-12)
    assert '$("h-start").innerHTML' not in js
    # the Mac app's web view showed no dialog for these, so anything behind one never ran (2026-12-12: Stop)
    import re
    assert not re.search(r"(?<![\w.])(confirm|alert|prompt)\(", js)
    swift = (ui.parent / "mac/Sources/LumaCode/MainWindow.swift").read_text()
    assert "runJavaScriptConfirmPanelWithMessage" in swift
    # nor any file picker, so the clip did nothing in the app while it worked in a browser (2026-12-12)
    assert "runOpenPanelWith" in swift and "allowsMultipleSelection = parameters.allowsMultipleSelection" in swift
    assert re.search(r'id="file-input" type="file" multiple', html)


def test_notices_reach_the_chat():
    """The daemon sends them ("Visual review: 2/5", a compaction); the app used to drop every one."""
    from lumacode import daemon
    js = (daemon.HARNESS / "ui" / "app.js").read_text()
    assert 'case "notice":' in js


def test_browser_steps_show_their_picture():
    from pathlib import Path
    js = (Path(__file__).resolve().parent.parent / "ui" / "app.js").read_text()
    assert 'case "browser": browserStep(ev)' in js and "pvUrl(ev.shot, ev.ts)" in js


def test_prose_lines_are_limited():
    """Long lines tire the eye: replies wrap at about 72 characters; tables, code and pictures keep the full column."""
    import re
    from pathlib import Path
    css = (Path(__file__).resolve().parent.parent / "ui" / "app.css").read_text()
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if ".msg.assistant" in selector and ".dr-body" in selector and "max-width" in body:
            assert re.search(r"max-width: 7\dch;", body), selector
            assert not re.search(r"\b(table|pre|img)\b", selector), selector
            return
    raise AssertionError("no prose width limit in app.css")
