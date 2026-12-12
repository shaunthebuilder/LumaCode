import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from lumacode import mcp_http, memory
from lumacode.gateway import Gateway


class FakeSess:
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
            assert [t["name"] for t in lst["result"]["tools"]] == (["update_plan", "remember", "web_search", "fetch_page", "study_build", "app_check", "ocr_images"]
                + (["ingest_photos"] if mcp_http.lm_ingest_script() else []) + ["visual_review"])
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
    for k in mcp_http.KINDS:
        p = mcp_http.render_prompt(k)
        assert "{{TOOLS}}" not in p
        lines = [l for l in mcp_http.render_tools(k).splitlines()]
        assert [l[2:].split(":")[0] for l in lines] == mcp_http.ALLOW[k] + mcp_http.MCP_BY_KIND[k]
        assert all(l in p for l in lines)
    assert "list_directory" in mcp_http.render_tools("write")  # excluding it blocked plain `ls`
    assert "run_shell_command" not in mcp_http.render_tools("research")
    with pytest.raises(ValueError):
        mcp_http.kind_of("chat")


def test_startup_line(tmp_path):
    for i in range(35):
        (tmp_path / f"f{i:02d}").touch()
    line = mcp_http.startup_line(str(tmp_path))
    assert str(tmp_path) in line and "f29" in line and "f30" not in line and "+5 more" in line
