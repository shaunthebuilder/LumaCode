import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from lumacode import mcp_http, memory
from lumacode.gateway import Gateway


class FakeSess:
    async def copied(self): pass

    def __init__(self, d):
        self.meta = {"dir": str(d)}
        self.plan = []
        self.events = []

    async def emit(self, kind, data):
        self.events.append((kind, data))


class FakeDaemon:
    def __init__(self, s):
        self.sessions = {"s1": s}


@pytest.fixture
def proj(tmp_path):
    memory.ensure_project(tmp_path, "t")
    return tmp_path


def rpc(i, method, params=None):
    return {"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}


def test_mcp_endpoint(proj):
    s = FakeSess(proj)

    async def go():
        c = TestClient(TestServer(Gateway(FakeDaemon(s)).app()))
        await c.start_server()
        try:
            async def post(m, sid="s1"):
                r = await c.post(f"/s/{sid}/mcp", json=m)
                return r.status, (await r.json() if r.status not in (202, 404) else None)
            st, init = await post(rpc(1, "initialize", {"protocolVersion": "2025-03-26"}))
            assert st == 200 and init["result"]["serverInfo"]["name"] == "luma"
            assert init["result"]["protocolVersion"] == "2025-03-26"
            assert (await post({"jsonrpc": "2.0", "method": "notifications/initialized"}))[0] == 202
            _, lst = await post(rpc(2, "tools/list"))
            assert {t["name"] for t in lst["result"]["tools"]} == set(mcp_http.mcp_tools())
            _, ok = await post(rpc(3, "tools/call", {"name": "update_plan", "arguments": {"items": [
                {"step": "write app.py", "status": "in_progress"}, {"step": "run it", "status": "pending"}]}}))
            assert not ok["result"]["isError"]
            assert s.plan[0] == {"content": "write app.py", "status": "in_progress"}
            assert s.events[0][0] == "plan"
            _, ok = await post(rpc(4, "tools/call", {"name": "remember",
                                                     "arguments": {"section": "Next", "line": "Write the README."}}))
            assert not ok["result"]["isError"]
            assert "Write the README" in (proj / ".luma/proposals.md").read_text()
            assert "Write the README" not in (proj / ".luma/state.md").read_text()
            for bad in ({"name": "remember", "arguments": {"section": "Next", "line": "a\nb"}},
                        {"name": "remember", "arguments": {"section": "Next"}},
                        {"name": "update_plan", "arguments": {"items": []}},
                        {"name": "update_plan", "arguments": {"items": [{"step": "x", "status": "done"}]}}):
                _, r = await post(rpc(5, "tools/call", bad))
                assert r["result"]["isError"], bad
            _, r = await post(rpc(6, "tools/call", {"name": "rm", "arguments": {}}))
            assert r["error"]["code"] == -32602
            _, r = await post(rpc(7, "nope"))
            assert r["error"]["code"] == -32601
            r = await c.post("/s/s1/mcp", data="{not json", headers={"Content-Type": "application/json"})
            assert r.status == 400
            assert (await post(rpc(8, "tools/list"), sid="zz"))[0] == 404
        finally:
            await c.close()
    asyncio.run(go())


def test_render_tools():
    p, lines = mcp_http.render_prompt(), mcp_http.render_tools().splitlines()
    assert "{{TOOLS}}" not in p and all(l in p for l in lines)
    assert [l[2:].split(":")[0] for l in lines] == mcp_http.ALLOW + mcp_http.mcp_tools() + mcp_http.BROWSER_TOOLS
    assert "list_directory" in mcp_http.render_tools()  # excluding it blocked plain `ls`
    assert "run_shell_command" in mcp_http.render_tools()  # without it a skill that runs a script can't work


def test_startup_line(tmp_path):
    for i in range(35):
        (tmp_path / f"f{i:02d}").touch()
    line = mcp_http.startup_line(str(tmp_path))
    assert str(tmp_path) in line and "f29" in line and "f30" not in line and "+5 more" in line
    line = mcp_http.startup_line(str(tmp_path), chat=True)
    assert "no project folder" in line and str(tmp_path) not in line and "f29" not in line


def test_the_browser_has_its_own_server(proj):
    """Its calls go to daemon.browser, page text taints the chat, and a problem comes back as a sentence."""
    calls = []

    class Br:
        async def open(self, s, url, signed_in):
            calls.append(("open", url, signed_in))
            return {"url": "https://a.example/x", "title": "A"}

        async def act(self, s, action, **kw):
            calls.append((action, kw))
            raise ValueError('Click "Send" needs the user\'s approval')

        async def read(self, s, query):
            raise RuntimeError("boom")
    s = FakeSess(proj)
    s.d = type("D", (), {"browser": Br()})()

    async def go():
        async with TestClient(TestServer(Gateway(FakeDaemon(s)).app())) as c:
            async def post(m):
                return await (await c.post("/s/s1/mcp-web", json=m)).json()
            names = [t["name"] for t in (await post(rpc(1, "tools/list")))["result"]["tools"]]
            assert names == mcp_http.BROWSER_TOOLS
            assert (await post(rpc(2, "initialize")))["result"]["serverInfo"]
            r = await post(rpc(3, "tools/call", {"name": "browser_open", "arguments": {"url": "https://a.example", "signed_in": "yes"}}))
            assert json.loads(r["result"]["content"][0]["text"])["title"] == "A" and s.meta["tainted"]
            r = await post(rpc(4, "tools/call", {"name": "browser_act", "arguments": {"action": "click", "ref": 3, "x": 1}}))
            assert r["result"]["isError"] and "approval" in r["result"]["content"][0]["text"]
            r = await post(rpc(5, "tools/call", {"name": "browser_read"}))
            assert r["result"]["isError"] and "boom" not in r["result"]["content"][0]["text"]
            assert (await post(rpc(6, "tools/call", {"name": "update_plan"})))["error"]
    asyncio.run(go())
    assert calls == [("open", "https://a.example", False), ("click", {"ref": 3, "text": None, "key": None, "direction": None})]
    assert mcp_http.browser_tool("mcp__web__browser_act") == "browser_act" and mcp_http.browser_tool("browser_open") == "browser_open"
    assert mcp_http.browser_tool("mcp__evil__browser_act") is None and mcp_http.browser_tool("read_file") is None


def test_a_stuck_tool_gives_up_before_qwen_code_does(proj, monkeypatch):
    async def stuck(sess, args): await asyncio.sleep(30)
    monkeypatch.setattr(mcp_http, "_pictures", stuck)
    monkeypatch.setattr(mcp_http, "LONGEST", 0.2)
    s = FakeSess(proj)
    async def go():
        a = await mcp_http.handle(s, rpc(1, "tools/call", {"name": "find_pictures", "arguments": {}}))
        return a, await mcp_http.handle(s, rpc(2, "tools/list"))
    a, b = asyncio.run(go())
    assert a["result"]["isError"] and "was stopped" in a["result"]["content"][0]["text"] and b["result"]["tools"]
    assert 900_000 < mcp_http.QWEN_WAITS   # photo reading's own limit
