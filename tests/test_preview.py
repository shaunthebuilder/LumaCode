"""Preview serving on the gateway and the open endpoint."""
import asyncio
import os
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from lumacode import daemon as dmod
from lumacode.config import PORT
from lumacode.daemon import Daemon, Session
from lumacode.gateway import Gateway

TOKEN = "ab" * 16
H = {"Host": f"127.0.0.1:{PORT}", "X-Luma-Token": TOKEN}


def mk(tmp_path):
    proj = tmp_path / "proj"
    (proj / ".luma/render/deck").mkdir(parents=True)
    (proj / ".luma/render/deck/slide-01.png").write_bytes(b"\x89PNG fake")
    (proj / "site.html").write_text("<h1>Hi Ada</h1>")
    (tmp_path / "secret.txt").write_text("nope")
    os.symlink(tmp_path / "secret.txt", proj / "link.txt")
    s = Session.__new__(Session)
    s.meta = {"id": "s1", "dir": str(proj), "created": "x"}
    s.dir = tmp_path / "sess"
    s.dir.mkdir()
    return s


def call(app, fn):
    async def go():
        c = TestClient(TestServer(app))
        await c.start_server()
        try:
            return await fn(c)
        finally:
            await c.close()
    return asyncio.run(go())


def test_preview_serves_and_guards(tmp_path):
    s = mk(tmp_path)
    key = s.preview_key()
    assert len(key) == 32 and s.preview_key() == key
    g = Gateway(SimpleNamespace(sessions={"s1": s}))

    async def fn(c):
        out = {}
        for n, p in {"png": f"/p/{key}/.luma/render/deck/slide-01.png", "html": f"/p/{key}/site.html",
                     "esc": f"/p/{key}/%2E%2E/secret.txt", "link": f"/p/{key}/link.txt",
                     "badkey": "/p/" + "0" * 32 + "/site.html", "missing": f"/p/{key}/nope.png"}.items():
            r = await c.get(p)
            out[n] = (r.status, r.headers)
        return out
    out = call(g.app(), fn)
    st, h = out["png"]
    assert st == 200 and h["Content-Type"] == "image/png" and h["X-Content-Type-Options"] == "nosniff"
    assert h["Cache-Control"] == "no-store" and "Content-Security-Policy" not in h
    st, h = out["html"]
    assert st == 200 and "connect-src 'none'" in h["Content-Security-Policy"]
    assert "frame-ancestors http://127.0.0.1:7788" in h["Content-Security-Policy"]
    for n in ("esc", "link", "badkey", "missing"):
        assert out[n][0] == 404, n


def test_the_browsers_pictures_are_served_and_nothing_else_in_the_chat_folder(tmp_path):
    s = mk(tmp_path)
    (s.dir / "browser-17.jpg").write_bytes(b"jpg")
    (s.dir / "meta.json").write_text("{}")
    (s.dir / "browser-17.jpg.txt").write_text("no")

    async def fn(c):
        return [(await c.get(f"/p/{s.preview_key()}/{n}")).status for n in
                ("browser-17.jpg", "browser-18.jpg", "meta.json", "browser-17.jpg.txt", "..%2Fsess%2Fmeta.json")]
    assert call(Gateway(SimpleNamespace(sessions={"s1": s})).app(), fn) == [200, 404, 404, 404, 404]


def daemon_with(tmp_path):
    d = Daemon(token=TOKEN)
    s = mk(tmp_path)
    s.busy, s.acp, s.subscribers = False, None, set()
    d.sessions = {"s1": s}
    return d


def test_session_json_has_preview_base(tmp_path):
    d = daemon_with(tmp_path)

    async def fn(c):
        r = await c.get("/sessions/s1", headers=H)
        return await r.json()
    j = call(d.app(), fn)
    assert j["preview_base"] == f"http://127.0.0.1:7789/p/{d.sessions['s1'].meta['preview_key']}/"


def test_open_endpoint_guard(tmp_path, monkeypatch):
    d = daemon_with(tmp_path)
    calls = []
    monkeypatch.setattr(dmod.subprocess, "run", lambda argv, **k: calls.append(argv) or SimpleNamespace(returncode=0))

    async def fn(c):
        res = []
        for b in ({"path": "site.html"}, {"path": "site.html", "reveal": True}, {"path": "../secret.txt"},
                  {"path": str(tmp_path / "secret.txt")}, {"path": "link.txt"}):
            r = await c.post("/sessions/s1/open", json=b, headers=H)
            res.append((r.status, (await r.json())["ok"]))
        return res
    res = call(d.app(), fn)
    assert res[:2] == [(200, True), (200, True)]
    assert all(r == (400, False) for r in res[2:])
    assert len(calls) == 2 and calls[0][0] == "open" and calls[1][:2] == ["open", "-R"]


def test_the_pane_runs_pages_that_save_and_load_scripts(tmp_path):
    """The pane shows a page without an origin: storage, a cookie and a module have to work there all the same."""
    from playwright.async_api import async_playwright
    s = mk(tmp_path)
    (tmp_path / "proj/save.html").write_text("""<!-- made here -->
<!doctype html><title>Save</title><p id=n></p><p id=m></p><script type=module src=m.js></script><script>
localStorage.setItem('n', 1); localStorage.n2 = 2; sessionStorage.x = 'gone'; delete sessionStorage.x; document.cookie = 'a=b';
n.textContent = [localStorage.getItem('n'), localStorage.n2, localStorage.length, Object.keys(localStorage), localStorage.getItem('none'), sessionStorage.getItem('x'), document.compatMode].map(String).join(' ')</script>""")
    (tmp_path / "proj/m.js").write_text("document.getElementById('m').textContent = 'module'")

    async def fn(c):
        base = f"http://127.0.0.1:{c.port}/p/{s.preview_key()}/"
        assert (await c.get(f"/p/{s.preview_key()}/.luma/render/deck/slide-01.png")).headers.get("Access-Control-Allow-Origin") is None
        async with async_playwright() as pw:
            b = await pw.chromium.launch(args=['--disable-features=LocalNetworkAccessChecks'])  # the page around it is made up here
            page = await b.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.route(f"http://127.0.0.1:{PORT}/", lambda r: r.fulfill(content_type="text/html", body=f"<iframe sandbox='allow-scripts allow-forms allow-modals' src='{base}save.html'></iframe>"))
            await page.goto(f"http://127.0.0.1:{PORT}/")
            f = page.frame_locator("iframe")
            await f.locator("#m", has_text="module").wait_for(timeout=5000)
            said = await f.locator("#n").inner_text()
            await b.close()
            return said, errors
    assert call(Gateway(SimpleNamespace(sessions={"s1": s})).app(), fn) == ("1 2 2 n,n2 null null CSS1Compat", [])


def test_the_apps_card_starts_opens_and_stops_it(tmp_path, monkeypatch):
    from lumacode import policy
    d, opened, run = daemon_with(tmp_path), [], dmod.subprocess.run
    s = d.sessions["s1"]
    s.ctx, s.save, s.walls = policy.Ctx(s.meta["dir"], policy.load_policy()), lambda: None, \
        lambda: {"denyRead": [], "allowRead": [], "allowWrite": [s.meta["dir"]], "denyWrite": []}
    said = []

    async def emit(kind, data):
        said.append((kind, data["state"]))
    s.emit = emit
    monkeypatch.setattr(dmod.subprocess, "run", lambda argv, **k: opened.append(argv[1]) if argv[0] == "open" else run(argv, **k))

    async def fn(c):
        async def do(what):
            r = await c.post("/sessions/s1/app", json={"do": what}, headers=H)
            return r.status, (await r.json()).get("running")
        out = [await do("open")]  # nothing was ever built
        s.meta["app"] = {"command": "python3 -m http.server 18871 --bind 127.0.0.1", "port": 18871, "more_ports": []}
        out += await asyncio.gather(do("open"), do("open"))
        out.append(await do("stop"))
        s.meta["app"]["command"] = "rm -rf ~"
        return [*out, await do("open")]
    assert call(d.app(), fn) == [(400, None), (200, True), (200, True), (200, False), (400, None)]
    assert opened == ["http://localhost:18871/"] * 2 and said == [("app", "running"), ("app", "stopped")]
