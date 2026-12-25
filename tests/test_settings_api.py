"""Settings for cloud models, web search and the browser: what gets saved, and that no key ever comes back."""
import asyncio
import json
import sys
import types
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from lumacode import config, crafts

_stubs = []
for _n in ("keys", "cloud"):  # everything used from these two is replaced below
    try:
        __import__("lumacode." + _n)
    except ModuleNotFoundError:
        sys.modules["lumacode." + _n] = types.ModuleType("lumacode." + _n)
        _stubs.append("lumacode." + _n)
from lumacode import settings_api  # noqa: E402

for _n in _stubs:
    del sys.modules[_n]

GOOD, BAD, NEW = "sk-good-key-1234", "sk-refused-key-9999", "sk-newer-key-5678"
OTHERS = {"voice_skill": "mine", "models": [{"id": "qwen"}], "browser": {"signed_in": True}}
MODELS = [{"id": "big/one", "name": "Big One", "context": 1000, "efforts": ["low", "medium"]}, {"id": "small", "name": "Small"}]


class CloudError(Exception):
    pass


class Kit:
    def __init__(self):
        self.keys, self.asked, self.sent, self.browser_calls = {}, [], [], []
        self.env = False
        k = self.keys
        self.keymod = SimpleNamespace(get=k.get, put=k.__setitem__, drop=lambda n: k.pop(n, None), hint=lambda n: "…" + k[n][-4:] if n in k else None)
        preset = {"name": "Anthropic", "url": "https://api.anthropic.com/v1", "format": "claude"}
        self.cloud = SimpleNamespace(
            CloudError=CloudError, PRESETS={"anthropic": preset, "openai": {"name": "OpenAI", "url": "https://api.openai.com/v1", "format": "openai"}},
            services=lambda: crafts.load_settings().get("cloud", []), save=lambda s: crafts.save_settings({**crafts.load_settings(), "cloud": s}),
            valid=lambda s: None if s["url"].startswith(("https://", "http://127.0.0.1", "http://localhost")) else "The address must start with https.",
            available=self.available, complete=self.complete,
            entries=lambda: [{"service": s["id"], "model": m["id"]} for s in self.cloud.services() for m in s["models"]])
        self.search = SimpleNamespace(tavily_source=lambda: "settings" if "tavily" in k else "env" if self.env else None, usage=self.usage)
        self.daemon = SimpleNamespace(browser=SimpleNamespace(status=lambda: {"signing_in": "signin" in self.browser_calls[-1:]}, signin=self.b("signin"),
                                                              signin_done=self.b("done"), clear=self.b("clear")))

    async def available(self, s, key=None):
        self.asked.append(s["url"])
        if (key or self.keys.get(s["id"])) == BAD:
            raise CloudError(f"{s['name']} refused the key. Check it in Settings.")
        return MODELS

    async def complete(self, entry, messages, max_tokens=0, **_):
        self.sent.append((entry["model"], max_tokens))
        return "OK"

    def usage(self):
        if self.keys.get("tavily") == BAD:
            raise OSError("401 " + BAD)
        return {"used": 12, "limit": 1000}

    def b(self, name):
        async def go(url=None):
            self.browser_calls.append(name)
        return go


@pytest.fixture
def kit(monkeypatch, tmp_path):
    k = Kit()
    monkeypatch.setattr(config, "DATA", tmp_path)
    for name, mod in (("keys", k.keymod), ("cloud", k.cloud), ("search", k.search)):
        monkeypatch.setattr(settings_api, name, mod)
    crafts.save_settings(OTHERS)
    return k


def calls(kit, *steps):
    """Each (method, path, body) in turn: [(status, reply)]. No reply may hold a key, and nothing else in settings may change."""
    async def go():
        r, app, out = web.RouteTableDef(), web.Application(), []
        settings_api.add_routes(r, kit.daemon)
        app.add_routes(r)
        async with TestClient(TestServer(app)) as c:
            for method, path, *body in steps:
                res = await c.request(method, path, **({"json": body[0]} if body else {}))
                text = await res.text()
                assert not any(k in text for k in (GOOD, BAD, NEW)), path
                out.append((res.status, json.loads(text)))
                now = crafts.load_settings()
                assert {n: now.get(n) for n in OTHERS if n != "browser" or "enabled" not in path} == {
                    n: v for n, v in OTHERS.items() if n != "browser" or "enabled" not in path}, path
        assert not any(k in json.dumps(crafts.load_settings()) for k in (GOOD, BAD, NEW))
        return out
    return asyncio.run(go())


ADD = ("POST", "/cloud/services", {"preset": "anthropic", "key": GOOD})


def test_a_service_is_saved_once_its_key_works(kit):
    (a, added), (b, again), (c, got) = calls(kit, ADD, ADD, ("GET", "/cloud"))
    assert (a, b, c) == (200, 400, 200) and added["added"] == "anthropic" and "already" in again["error"]
    assert [s["id"] for s in got["services"]] == ["anthropic"] and got["services"][0]["hint"] == "…1234"
    assert got["presets"][0] == {"id": "anthropic", "name": "Anthropic", "url": "https://api.anthropic.com/v1", "format": "claude"}
    assert kit.keys == {"anthropic": GOOD}


def test_a_refused_key_saves_nothing(kit):
    [(status, r)] = calls(kit, ("POST", "/cloud/services", {"preset": "anthropic", "key": BAD}))
    assert status == 400 and "refused the key" in r["error"] and not kit.keys and crafts.load_settings() == OTHERS
    out = calls(kit, ADD, ("POST", "/cloud/services/anthropic/key", {"key": BAD}))
    assert out[1][0] == 400 and kit.keys == {"anthropic": GOOD}
    assert calls(kit, ("POST", "/cloud/services/anthropic/key", {"key": NEW}))[0][0] == 200 and kit.keys == {"anthropic": NEW}


def test_http_is_only_for_this_mac(kit):
    out = calls(kit, ("POST", "/cloud/services", {"name": "Far", "url": "http://example.com/v1", "key": GOOD}))
    assert out[0][0] == 400 and "https" in out[0][1]["error"] and not kit.asked and not kit.keys
    # a service named like the search key or a preset never shares its key
    out = calls(kit, *[("POST", "/cloud/services", {"name": n, "url": "http://127.0.0.1:9/v1/", "format": "openai", "key": GOOD}) for n in ("Tavily", "OpenAI", "¿?")])
    assert [r["added"] for _, r in out] == ["tavily-2", "openai-2", "service"] and kit.asked[0] == "http://127.0.0.1:9/v1"


def test_bad_requests_are_explained(kit):
    out = calls(kit, ("POST", "/cloud/services", {"preset": "anthropic"}), ("POST", "/cloud/services", {"preset": "nope", "key": GOOD}),
                ("POST", "/cloud/services", {"preset": "anthropic", "key": "two words\nhere"}), ("POST", "/cloud/services", []),
                ("DELETE", "/cloud/services/nope"), ("POST", "/browser/enabled", {"on": "yes"}))
    assert [s for s, _ in out] == [400] * 6 and all(r["error"] for _, r in out) and not kit.keys


def test_picking_and_testing_models(kit):
    at = "/cloud/services/anthropic"
    out = calls(kit, ADD, ("GET", at + "/available"), ("POST", at + "/models", {"models": ["big/one"]}), ("POST", at + "/models", {"models": ["big/one", "made-up"]}),
                ("POST", at + "/test", {"model": "big/one"}), ("POST", at + "/test", {"model": "small"}))
    assert [s for s, _ in out] == [200, 200, 200, 400, 200, 400]
    assert out[1][1]["models"] == MODELS and "made-up" in out[3][1]["error"] and kit.sent == [("big/one", 256)]
    assert crafts.load_settings()["cloud"][0]["models"] == [MODELS[0]]


def test_removing_a_service_drops_its_key(kit):
    out = calls(kit, ADD, ("POST", "/cloud/services", {"preset": "openai", "key": NEW}), ("DELETE", "/cloud/services/anthropic"))
    assert [s["id"] for s in out[2][1]["services"]] == ["openai"] and kit.keys == {"openai": NEW}


def test_search_key_with_usage(kit):
    kit.env = True
    out = calls(kit, ("GET", "/search-key"), ("POST", "/search-key", {"key": GOOD}), ("POST", "/search-key", {"key": BAD}), ("GET", "/search-key"), ("DELETE", "/search-key"))
    assert [s for s, _ in out] == [200, 200, 400, 200, 200]
    assert out[0][1] == {"source": "env", "hint": None, "usage": {"used": 12, "limit": 1000}}
    assert out[1][1] == out[3][1] == {"source": "settings", "hint": "…1234", "usage": {"used": 12, "limit": 1000}}
    assert out[4][1]["source"] == "env" and not kit.keys


def test_browser_switch_and_sign_in(kit):
    out = calls(kit, ("POST", "/browser/signin"), ("POST", "/browser/done"), ("POST", "/browser/clear"), ("GET", "/browser"), ("POST", "/browser/enabled", {"on": False}))
    assert [s for s, _ in out] == [200] * 5 and kit.browser_calls == ["signin", "done", "clear"]
    assert out[0][1] == {"signing_in": True, "enabled": True} and out[4][1]["enabled"] is False
    assert crafts.load_settings() == {**OTHERS, "browser": {"signed_in": False}}


# ---- the Settings screen and the picker, in a real browser
from tests.test_composer import page, serve  # noqa: E402,F401  (fixtures)


def test_settings_screen_and_picker(kit, page, serve):  # noqa: F811
    from lumacode.daemon import Daemon
    d = Daemon(token="t")
    d.browser = kit.daemon.browser
    async def nothing(*a, **k):  # whatever else the daemon calls when it stops
        pass
    for n in ("close", "stop", "shutdown", "close_chat"):
        setattr(d.browser, n, nothing)
    made = d.app

    def app():
        a = made()
        if not any(x.canonical == "/cloud" for x in a.router.resources()):
            r = web.RouteTableDef()
            settings_api.add_routes(r, d)
            a.add_routes(r)
        return a
    d.app = app
    cid = "anthropic:big/one"
    model = {"reachable": True, "models": ["qwen", "org/qwen", cid, "anthropic:small"], "names": {cid: "Big One", "anthropic:small": "Small"},
             "efforts": {cid: {"efforts": ["low", "medium"], "default": "low"}}, "loaded": ["qwen"], "cloud": {cid: "Anthropic", "anthropic:small": "Anthropic"}}
    page.route("**/pulse*", lambda r: r.fulfill(json={"v": 1, "boot": "x", "all": True, "sessions": [], "gone": [], "news": [], "approvals": [],
                                                      "status": {"model": model, "home": "/tmp", "sandbox": True}}) if "since=0" in r.request.url else None)
    page.goto(serve(d))
    page.evaluate("refresh()")
    assert page.evaluate("servedModels()") == ["qwen", cid, "anthropic:small"]
    # the picker: local models once, cloud ones under their service, efforts only where the model has them
    page.locator("#h-model-btn").click()
    menu = page.locator("#h-model-menu")
    assert "Sends this chat to Anthropic" in menu.inner_text() and "org/qwen" not in menu.inner_text()
    menu.get_by_text("Big One").click()
    page.evaluate("setModelPref('h', { effort: 'medium' })")
    assert page.evaluate("pickCur('h')") == {"model": cid, "effort": "medium"}
    page.evaluate("setModelPref('h', { model: 'anthropic:small' })")
    page.locator("#h-model-btn").click()
    assert page.evaluate("pickCur('h').effort") == "" and "Effort" not in menu.inner_text()
    page.keyboard.press("Escape")
    # a local server that's down never hands the chat to the cloud
    assert page.evaluate("""() => { const m = state.status.model, all = m.models; m.models = all.filter(cloudOf);
        localStorage.setItem('luma-model', '{"model":"qwen"}'); const got = pickCur('h').model; m.models = all; return got; }""") == "qwen"
    # add a service, with a refused key first
    page.locator("#settings-btn").click()
    sec = page.locator(".set-section", has_not=page.get_by_role("heading", name="Working by itself"))
    cloud, find, web_ = sec.nth(0), sec.nth(1), sec.nth(2)
    key = cloud.locator('input[type="password"]')
    assert key.get_attribute("autocomplete") == "off"
    key.fill(BAD)
    cloud.get_by_text("Check and add").click()
    cloud.get_by_text("refused the key").wait_for()
    key.fill(GOOD)
    cloud.get_by_text("Check and add").click()
    cloud.locator('input[type="search"]').fill("big")
    assert cloud.locator('[role="checkbox"]:visible').count() == 1
    cloud.locator('[role="checkbox"]:visible').click()
    cloud.get_by_text("Save 1 model").click()
    cloud.get_by_role("button", name="Test Big One").click()
    cloud.get_by_text("Works", exact=True).wait_for()
    assert cloud.locator('input[type="password"]').input_value() == ""
    find.locator("input").fill(NEW)
    find.get_by_text("Check and save").click()
    find.get_by_text("12 of 1,000 searches used").wait_for()
    web_.get_by_role("switch").click()
    web_.locator('[aria-checked="false"]').wait_for()
    web_.get_by_text("Done", exact=True).click()
    page.get_by_text("Sign-ins saved").wait_for()
    assert "always wait for your approval" in web_.inner_text() and kit.browser_calls == ["done"]
    cloud.get_by_role("button", name="Remove").click()
    assert "anthropic" in kit.keys  # the first click only asks
    cloud.get_by_role("button", name="Remove it and its key").click()
    page.get_by_text("Anthropic removed").wait_for()
    assert "anthropic" not in kit.keys and not page.errors
