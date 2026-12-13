"""Several models in settings.json: routing, effort, loading on demand, and taking turns."""
import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from lumacode import config, models
from lumacode.gateway import Gateway


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)

    def write(*ms):
        (tmp_path / "settings.json").write_text(json.dumps({"models": list(ms)}))
    return write


class Server:
    """A model server that can be switched off and on."""

    def __init__(self, mid):
        self.id, self.on, self.seen = mid, True, []

    async def start(self):
        async def listing(req):
            return web.json_response({"data": [{"id": self.id, "reasoning": {"efforts": ["low", "high"], "default": "low"}}]},
                                     status=200 if self.on else 503)

        async def chat(req):
            if not self.on:
                return web.json_response({}, status=503)
            self.seen.append(await req.json())
            return web.json_response({"choices": [{"message": {"content": "hi"}}], "usage": {}})
        app = web.Application()
        app.router.add_get("/v1/models", listing)
        app.router.add_post("/v1/chat/completions", chat)
        self.server = TestServer(app)
        await self.server.start_server()
        self.url = str(self.server.make_url("/v1"))
        return self


def sess(**meta):
    ev = []

    async def emit(t, d):
        ev.append((t, d))
    return SimpleNamespace(meta=meta, emit=emit, events=ev, busy=True)


def test_without_a_list_the_one_server_keeps_its_own_names(home):
    assert models.find(None) == models.DEFAULT
    assert models.find("something-else") == {**models.DEFAULT, "id": "something-else"}


def test_find_effort_and_bad_entries(home):
    home({"id": "a", "url": "http://127.0.0.1:1/v1/"}, {"id": "b", "url": "http://127.0.0.1:2/v1", "effort": "high", "efforts": ["low", "high"]},
         {"id": "far", "url": "https://example.com/v1"}, {"url": "http://127.0.0.1:3/v1"}, "junk")
    assert [m["id"] for m in models.listed()] == ["a", "b"]  # a chat never leaves this Mac
    assert models.find(None)["url"] == "http://127.0.0.1:1/v1" and models.find("gone")["id"] == "a"
    b = models.find("b")
    assert [models.effort(b, x) for x in (None, "low", "medium")] == ["high", "low", "high"]
    assert models.effort(models.find("a"), None) == "medium"


def test_permission_checks_follow_the_loaded_model(home):
    async def go():
        a, b = await Server("a").start(), await Server("b").start()
        home({"id": "a", "url": a.url}, {"id": "b", "url": b.url})
        cfg = {"url": a.url + "/judgments", "model": "a", "timeout_s": 5}
        assert await models.route(cfg) == cfg
        a.on = False
        assert await models.route(cfg) == {"url": b.url + "/judgments", "model": "b", "timeout_s": 5}
        assert await models.route({"url": "http://127.0.0.1:9/v1/judgments"}) == {"url": "http://127.0.0.1:9/v1/judgments"}
    asyncio.run(go())


def test_status_lists_what_can_be_picked(home):
    async def go():
        a, b, c = [await Server(x).start() for x in "abc"]
        b.on = c.on = False
        home({"id": "a", "url": a.url}, {"id": "b", "name": "Bee", "url": b.url, "load": ["true"], "effort": "high", "efforts": ["low", "high", "xhigh"]},
             {"id": "c", "url": c.url})
        st = await models.status()
        assert st["models"] == ["a", "b"] and st["loaded"] == ["a"] and st["names"]["b"] == "Bee" and st["reachable"]
        assert st["efforts"] == {"a": {"efforts": ["low", "high"], "default": "low"}, "b": {"efforts": ["low", "high", "xhigh"], "default": "high"}}
    asyncio.run(go())


def swap(g, monkeypatch, servers):
    """models.load() that turns on the model asked for and the others off."""
    async def load(m):
        for s in servers:
            s.on = s.id == m["id"]
        return None
    monkeypatch.setattr(models, "load", load)

    async def nap(_):
        await asyncio.sleep(0.01)
    g.sleep = nap


def test_a_chat_loads_its_model_and_sends_its_settings(home, monkeypatch):
    async def go():
        a, b = await Server("a").start(), await Server("b").start()
        b.on = False
        home({"id": "a", "url": a.url}, {"id": "b", "name": "Bee", "url": b.url, "load": ["x"], "effort": "high", "sampling": {"temperature": 0.6}})
        s = sess(model="b")
        g = Gateway(SimpleNamespace(sessions={"1": s}))
        swap(g, monkeypatch, (a, b))
        async with TestClient(TestServer(g.app())) as c:
            r = await c.post("/s/1/v1/chat/completions", json={"model": "x", "messages": [], "tools": [{"function": {"name": "t"}}]})
            assert r.status == 200
        assert not a.seen and b.seen[0]["model"] == "b" and b.seen[0]["reasoning_effort"] == "high" and b.seen[0]["temperature"] == 0.6
        assert ("notice", {"text": "Loading Bee"}) in s.events and g.gate.busy == 0
        await g.http.close()
    asyncio.run(go())


def test_two_chats_on_different_models_take_turns(home, monkeypatch):
    async def go():
        a, b = await Server("a").start(), await Server("b").start()
        b.on = False
        home({"id": "a", "url": a.url, "load": ["x"]}, {"id": "b", "url": b.url, "load": ["x"]})
        one, two = sess(model="a"), sess(model="b")
        one.model_used = time.monotonic()
        g = Gateway(SimpleNamespace(sessions={"1": one, "2": two}))
        swap(g, monkeypatch, (a, b))
        async with TestClient(TestServer(g.app())) as c:
            async def call(i):
                return (await c.post(f"/s/{i}/v1/chat/completions", json={"messages": []})).status
            wait = asyncio.create_task(call(2))
            await asyncio.sleep(0.1)
            assert not wait.done() and a.on
            assert await call(1) == 200 and a.on and not b.seen  # the first chat isn't held up, and keeps its model
            assert [t for t, d in two.events if "Waiting for another chat" in d.get("text", "")] == ["notice"]
            one.busy = False
            assert await asyncio.wait_for(wait, 5) == 200 and b.on and not a.on
            # a chat stopped while it waits gives up
            two.model_used, one.busy = time.monotonic(), True
            wait = asyncio.create_task(call(1))
            await asyncio.sleep(0.05)
            one.busy = False
            assert await asyncio.wait_for(wait, 5) == 503 and g.gate.busy == 0
        await g.http.close()
    asyncio.run(go())


def test_a_chat_without_a_choice_gets_the_first_model(home):
    async def go():
        b = await Server("b").start()
        home({"id": "b", "url": b.url})
        g = Gateway(SimpleNamespace(sessions={"1": sess()}))
        async with TestClient(TestServer(g.app())) as c:
            assert (await c.post("/s/1/v1/chat/completions", json={"model": "qwen4-35b-a3b", "messages": []})).status == 200
        assert b.seen[0]["model"] == "b"
        await g.http.close()
    asyncio.run(go())


def test_a_long_side_call_keeps_its_model(home):
    home({"id": "a", "url": "http://127.0.0.1:1/v1"}, {"id": "b", "url": "http://127.0.0.1:2/v1"})
    g, s = Gateway(SimpleNamespace(sessions={})), sess()
    with models.using(models.find("a")):
        assert g._others_using(s, models.find("b")) == "a" and not g._others_using(s, models.find("a"))
    assert not g._others_using(s, models.find("b"))


def test_load_reports_failure():
    ok, bad, missing = (asyncio.run(models.load({"id": "m", "load": x})) for x in (["true"], ["sh", "-c", "echo no room; exit 1"], ["/no/such/file"]))
    assert ok is None and bad == "no room" and "No such file" in missing
