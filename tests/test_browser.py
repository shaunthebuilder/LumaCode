"""The chat's browser, against a small site that only exists behind a test proxy. Hidden Chrome, throwaway profile."""
import asyncio
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from lumacode import browser, models, web, webproxy
from lumacode.browser import Browser, risk

PAGES = {
    "/": """<title>Home</title><h1>Flights</h1><p>Welcome aboard</p>
      <a href="/next">Next page</a> <a href="/next" target="_blank">New tab</a> <a href="mailto:a@b.c">Mail us</a>
      <label>From <input id=f name=from></label>
      <select aria-label="Class"><option>Economy<option>Business</select>
      <button onclick="document.querySelector('p').innerText='Hello '+document.querySelector('#f').value">Greet</button>
      <button onclick="alert('Boo')">Alert</button>
      <div style="height:3000px"></div><a href="/next">Far link</a>""",
    "/next": "<title>Next</title><p>The second page</p>",
    "/js": """<title>App</title><div id=r></div><script>setTimeout(()=>{r.innerHTML=
      '<p>Drawn later</p><button>Drawn button</button>'},200)</script>""",
    "/mail": """<title>Mail</title><p id=n>0</p><button id=s onclick="n.innerText=+n.innerText+1">Send</button>
      <button id=c onclick="n.innerText='went on'">Continue</button>
      <button onclick="s.innerText='Send now'">Rename</button>
      <form onsubmit="n.innerText='ordered';return false"><input aria-label="Coupon"><button>Place order</button></form>
      <a href="/next" style="display:block;width:300px;height:60px;text-align:center">Card
        <button style="display:block;width:100%;height:40px">Publish</button></a>""",
    "/secret": """<title>Pay</title><input type=password aria-label="Password" value=hunter2><input aria-label="Card number">
      <input autocomplete="cc-csc" aria-label="Code"><input type=file aria-label="Upload">
      <button onclick="document.querySelector('[type=file]').click()">Attach</button>""",
    "/frame": "<title>Outer</title><iframe src='/mail' width=600 height=400></iframe>",
}


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGES.get(urlsplit(self.path).path)
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(("<!doctype html><html lang=en>" + (body or "nothing")).encode())

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def port():
    s = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_address[1]
    s.shutdown()


async def anywhere(url):
    if not url.startswith(("http://", "https://")):
        web.check_url(url)


@pytest.fixture
def run(port, tmp_path, monkeypatch):
    """run(test) calls test(browser, sess) in one event loop and closes Chrome after it."""
    monkeypatch.setattr(browser, "check_address", anywhere)
    monkeypatch.setattr(Browser, "headless", True)

    async def broken(*a, **k):
        raise RuntimeError("no model")
    monkeypatch.setattr(models, "choose", broken)

    def go(test, enabled=lambda: True):
        async def main():
            b = Browser(tmp_path, enabled, port)
            events = []

            async def emit(t, d):
                events.append((t, d))
            sess = SimpleNamespace(id="s1", meta={"model": "m"}, dir=tmp_path, emit=emit, events=events)
            try:
                await test(b, sess)
            finally:
                await b.close()
        asyncio.run(main())
    return go


def ref(page, name):
    hits = [e for e in page["elements"] if f'"{name}"' in e.split(" = ")[0]]
    assert hits, (name, page["elements"])
    return int(hits[0][1:].split("]")[0])


def test_the_tools(run, tmp_path):
    async def t(b, s):
        p = await b.open(s, "http://air.test/")
        assert p["title"] == "Home" and p["text"].startswith(web.PREFIX) and "Welcome aboard" in p["text"]
        ev = s.events[-1]
        assert ev[0] == "browser" and ev[1]["action"] == "open" and ev[1]["signed_in"] is False
        assert (tmp_path / ev[1]["shot"]).read_bytes()[:2] == b"\xff\xd8"
        p = await b.act(s, "type", ref(p, "From"), text="BLR")
        assert any(e.endswith('text "From" = "BLR"') for e in p["elements"])
        p = await b.act(s, "select", ref(p, "Class"), text="business")
        assert any('"Class" = "Business"' in e for e in p["elements"])
        p = await b.act(s, "click", ref(p, "Greet"))
        assert "Hello BLR" in p["text"]
        p = await b.act(s, "click", ref(p, "Alert"))
        assert "Boo" in p["text"]
        p = await b.act(s, "press", ref(p, "From"), key="Backspace")
        assert any('= "BL"' in e for e in p["elements"])
        before = ref(p, "Far link")
        p = await b.act(s, "scroll", direction="bottom")
        assert ref(p, "Far link") < before
        with pytest.raises(ValueError, match="isn't a web page"):
            await b.act(s, "click", ref(p, "Mail us"))
        with pytest.raises(ValueError, match="key"):
            await b.act(s, "press", key="Meta+Enter")
        p = await b.act(s, "click", ref(p, "Next page"))
        assert p["title"] == "Next"
        p = await b.act(s, "back")
        assert p["title"] == "Home"
        p = await b.act(s, "click", ref(p, "New tab"))
        assert p["title"] == "Next" and "second page" in p["text"]
        p = await b.act(s, "back")
        assert p["title"] == "Home"
        p = await b.open(s, "http://air.test/js")
        assert "Drawn later" in p["text"] and ref(p, "Drawn button")
        p = await b.read(s, "drawn")
        assert "Drawn later" in p["text"] and p["elements"]
        assert "Wait" in (await b.check(s, "browser_act", {"action": "wait"}))[1]
        await b.close_chat("s1")
        with pytest.raises(ValueError, match="browser_open"):
            await b.read(s)
    run(t)


B = dict(tag="button", type="submit", lang="en", label="")
A = dict(tag="a", href="https://x.test/a", lang="en")
F = dict(tag="input", type="text", lang="en", action="press", key="Enter", label="Field")
RISKS = [
    (B | {"label": l}, v) for l, v in [
        ("Send", "stop"), ("Send now", "stop"), ("Reply all", "stop"), ("Submit comment", "stop"), ("Pay", "stop"),
        ("Pay ₹4,500", "stop"), ("Buy now", "stop"), ("Place your order", "stop"), ("Complete purchase", "stop"),
        ("Confirm & pay", "stop"), ("Confirm booking", "stop"), ("Donate", "stop"), ("Transfer", "stop"),
        ("Subscribe", "stop"), ("Start free trial", "stop"), ("Start my 7-day trial", "stop"), ("Post", "stop"),
        ("Publish", "stop"), ("Tweet", "stop"), ("Repost", "stop"), ("Go live", "stop"), ("Save and send", "stop"),
        ("📨 SEND ➤", "stop"), ("Reply", "unsure"), ("Confirm", "unsure"), ("Continue", "unsure"), ("OK", "unsure"),
        ("Checkout", "unsure"), ("Book", "unsure"), ("Upgrade", "unsure"), ("", "unsure"), ("Show filters", "ok"),
        ("Facebook", "ok"), ("Comments (12)", "ok")]
] + [
    (A | {"label": "Post office"}, "ok"), (A | {"label": "Order history"}, "ok"), (A | {"label": "Send"}, "stop"),
    (A | {"label": "Send money abroad"}, "unsure"), (A | {"label": ""}, "ok"),
    (A | {"label": "Noticias", "lang": "es"}, "ok"), (A | {"label": "Open", "href": "javascript:x()", "lang": ""}, "unsure"),
    (B | {"label": "Send", "text": ""}, "stop"),                  # icon button with only an aria-label
    (B | {"label": "Close", "text": "Send"}, "stop"),             # says one thing, shows another
    (B | {"label": "Enviar", "lang": "es"}, "unsure"), (B | {"label": "Buscar", "lang": "es", "method": "get"}, "ok"),
    (F | {"type": "search", "submit_label": "Search"}, "ok"), (F | {"method": "get"}, "ok"),
    (F | {"tag": "textarea", "label": "Message"}, "unsure"), (F | {"tag": "div", "type": "", "editable": True}, "unsure"),
    (F | {"tag": "textarea", "submit_label": "Send"}, "stop"), (F | {"label": "Message"}, "unsure"),
    (F | {"submit_label": "Place order", "method": "get"}, "stop"), (F | {"submit_label": "Log in", "method": "post"}, "ok"),
    (B | {"label": "Pay now", "action": "press", "key": "Space"}, "stop"),
    (B | {"label": "Pay now", "action": "press", "key": "Tab"}, "ok"), (F | {"key": "Space"}, "ok"),
    (F | {"action": "type", "key": "", "submit_label": "Send"}, "ok"),
    (dict(tag="input", type="checkbox", label="Subscribe to news", lang="es"), "ok"),
    (dict(tag="body", action="press", key="Enter", lang="en", label="All the text"), "unsure"),
]


@pytest.mark.parametrize("info,verdict", RISKS)
def test_risk(info, verdict):
    assert risk(info)[0] == verdict


def test_a_stop_needs_a_grant_that_works_once(run):
    async def t(b, s):
        p = await b.open(s, "http://mail.test/mail")
        send = {"action": "click", "ref": ref(p, "Send")}
        verdict, said, key = await b.check(s, "browser_act", send)
        assert (verdict, said) == ("stop", 'Click "Send" on mail.test') and key == ("http://mail.test/mail", "Send", "click")
        with pytest.raises(ValueError, match="hasn't approved"):
            await b.act(s, **send)
        assert "\n0" in (await b.read(s))["text"]
        b.grant(s, key)
        p = await b.act(s, **send)
        assert "\n1" in p["text"]
        with pytest.raises(ValueError, match="hasn't approved"):
            await b.act(s, "click", ref(p, "Send"))
        # approved as "Send", then the page renames it
        b.grant(s, key)
        p = await b.act(s, "click", ref(p, "Rename"))
        with pytest.raises(ValueError, match="hasn't approved"):
            await b.act(s, "click", ref(p, "Send now"))
        # Enter in a field presses the form's button
        enter = {"action": "press", "ref": ref(p, "Coupon"), "key": "Enter"}
        verdict, said, key = await b.check(s, "browser_act", enter)
        assert verdict == "stop" and "Place order" in said
        with pytest.raises(ValueError, match="Place order"):
            await b.act(s, **enter)
        b.grant(s, key)
        p = await b.act(s, **enter)
        assert "ordered" in p["text"]
        # a button inside a link: the click would land on the button
        card = next(i for i, e in enumerate(p["elements"], 1) if 'link "Card' in e)
        assert (await b.check(s, "browser_act", {"action": "click", "ref": card}))[0] == "stop"
        # and inside a frame, by focus alone
        p = await b.open(s, "http://mail.test/frame")
        with pytest.raises(ValueError, match="hasn't approved"):
            await b.act(s, "press", ref(p, "Send"), key="Space")
        assert (await b.check(s, "browser_act", {"action": "press", "key": "Enter"}))[0] == "stop"
    run(t)


def test_a_step_that_was_done_is_never_reported_as_failed(run, monkeypatch):
    """A click can start a new page just as the old one is read. Told "that didn't work", the model would send twice."""
    async def t(b, s):
        look, fails = Browser._look, [2]

        async def moving(self, *a, **k):
            if fails[0]:
                fails[0] -= 1
                raise RuntimeError("Execution context was destroyed, most likely because of a navigation")
            return await look(self, *a, **k)
        p = await b.open(s, "http://air.test/")
        monkeypatch.setattr(Browser, "_look", moving)
        n, p = ref(p, "Greet"), None
        p = await b.act(s, "click", n)
        assert "Hello" in p["text"]
        fails[0] = 99
        p = await b.act(s, "click", ref(p, "Greet"))
        assert "was done" in p["text"] and p["elements"] == []
    run(t)


def test_an_approval_covers_only_the_next_action(run):
    async def t(b, s):
        p = await b.open(s, "http://mail.test/mail")
        _, _, key = await b.check(s, "browser_act", {"action": "click", "ref": ref(p, "Send")})
        b.grant(s, key)
        p = await b.act(s, "type", ref(p, "Coupon"), text="x")  # anything else uses it up
        with pytest.raises(ValueError, match="hasn't approved"):
            await b.act(s, "click", ref(p, "Send"))
    run(t)


def test_unsure_is_settled_by_the_model(run, monkeypatch):
    said = {}

    async def choose(question, state, options, mid):
        assert mid == "m" and {o["id"] for o in options} == {"safe", "commits"}
        if isinstance(said["p"], Exception):
            raise said["p"]
        return {"safe": said["p"], "commits": 1 - said["p"]}

    async def t(b, s):
        monkeypatch.setattr(models, "choose", choose)
        p = await b.open(s, "http://mail.test/mail")
        go = {"action": "click", "ref": ref(p, "Continue")}
        for said["p"] in (RuntimeError("down"), 0.89, float("nan")):
            assert (await b.check(s, "browser_act", go))[0] == "stop"
            with pytest.raises(ValueError, match="hasn't approved"):
                await b.act(s, **go)
        said["p"] = 0.95
        assert (await b.check(s, "browser_act", go))[0] == "ok"
        assert "went on" in (await b.act(s, **go))["text"]
    run(t)


def test_refuses_secrets_files_and_other_addresses(run):
    async def t(b, s):
        p = await b.open(s, "http://shop.test/secret")
        assert "hunter2" not in str(p)
        for name, why in (("Password", "Password"), ("Card number", "Card"), ("Code", "Card")):
            with pytest.raises(ValueError, match=why):
                await b.act(s, "type", ref(p, name), text="1234")
        with pytest.raises(ValueError, match="files"):
            await b.act(s, "click", ref(p, "Upload"))
        p = await b.act(s, "click", ref(p, "Attach"))
        assert "asked for a file" in p["text"]
        for url in ("file:///etc/passwd", "chrome://settings", "javascript:alert(1)", "data:text/html,hi"):
            with pytest.raises(ValueError):
                await b.open(s, url)
    run(t)


def test_private_addresses_are_refused_before_chrome_starts(tmp_path):
    async def go():
        b = Browser(tmp_path, lambda: True, 1)
        for url in ("http://127.0.0.1:7788/", "http://192.168.1.1/", "localhost:7788"):
            with pytest.raises(ValueError):
                await b.open(SimpleNamespace(id="x"), url)
        assert b._pw is None
    asyncio.run(go())


def test_signed_in_pages(run, tmp_path):
    on = {"v": False}

    async def t(b, s):
        with pytest.raises(ValueError, match="turned off"):
            await b.open(s, "http://air.test/", signed_in=True)
        on["v"] = True
        p = await b.open(s, "http://air.test/", signed_in=True)
        assert p["title"] == "Home" and s.events[-1][1]["signed_in"] is True
        assert b.status()["profile"] and not b.status()["window_open"]
        on["v"] = False
        with pytest.raises(ValueError, match="turned off"):
            await b.read(s)
        await b.clear()
        assert not b.status()["profile"]
    run(t, enabled=lambda: on["v"])


def test_signing_in_waits_for_chrome_to_save(run, monkeypatch):
    waited, cmds = [], []

    def window(cmd):
        cmds.append(cmd)
        return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])

    async def sleep(s):
        waited.append(s)

    async def t(b, s):
        monkeypatch.setattr(b, "_start_window", window)
        monkeypatch.setattr(b, "sleep", sleep)
        await b.signin("https://accounts.test/")
        assert f"--user-data-dir={b.profile}" in cmds[0] and cmds[0][-1] == "https://accounts.test/"
        assert b.status()["window_open"]
        with pytest.raises(ValueError, match="sign-in window is still open"):
            await b.open(s, "http://air.test/", signed_in=True)
        with pytest.raises(ValueError, match="sign-in window is still open"):
            await b.clear()
        await b.signin_done()
        assert sum(waited) == 35 and not b.status()["window_open"]
        waited.clear()
        await b.signin()
        b._proc.kill()
        b._proc.wait()
        await b.signin_done()
        assert not waited
    run(t)


def test_an_idle_page_closes_but_one_waiting_for_an_answer_stays(run):
    async def t(b, s):
        p = await b.open(s, "http://mail.test/mail")
        b.idle = 0.2
        assert (await b.check(s, "browser_act", {"action": "click", "ref": ref(p, "Send")}))[0] == "stop"
        await asyncio.sleep(0.6)
        assert "s1" in b._tabs
        await b.read(s)
        await asyncio.sleep(0.6)
        assert "s1" not in b._tabs
    run(t)


def test_strict_proxy_refuses_this_mac_and_the_network():
    async def ask(port, target):
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(f"CONNECT {target} HTTP/1.1\r\n\r\n".encode())
        line = await r.readline()
        w.close()
        return line

    async def go():
        srv = await webproxy.start(0, strict=True)
        port = srv.sockets[0].getsockname()[1]
        for target in ("127.0.0.1:80", f"127.0.0.1:{webproxy.GW_PORT}", f"localhost:{webproxy.GW_PORT}", "[::1]:443",
                       "10.0.0.5:443", "192.168.1.1:80", "169.254.169.254:80", "0.0.0.0:80"):
            assert b"403" in await ask(port, target), target
        srv.close()
        assert await webproxy.resolve("127.0.0.1", webproxy.GW_PORT) == "127.0.0.1"
    asyncio.run(go())
    assert webproxy.BROWSER_PROXY_PORT == webproxy.GW_PORT + 2
