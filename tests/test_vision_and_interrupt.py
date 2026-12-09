"""visual_review plumbing, image pass-through in the gateway, attachment notes, interrupted turns on shutdown."""
import asyncio
import json
import time
from types import SimpleNamespace

from aiohttp import web
from PIL import Image

from lumacode import mcp_http, vision
from lumacode.daemon import Daemon, describe_attachment
from tests.test_gateway_guards import run, sse

IMG = {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}


def test_gateway_forwards_image_parts_unchanged():
    msgs = [{"role": "user", "content": [{"type": "text", "text": "look"}, IMG]}]
    for tools in (True, False):
        body = {"model": "m", "stream": True, "messages": msgs}
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": "shell"}}]
        st, _, reqs, _, _ = asyncio.run(run([sse({"content": "ok"})], body=body))
        assert st == 200 and reqs[0]["messages"][0]["content"] == msgs[0]["content"]


def test_visual_review_tool_listed_for_write_and_build_only():
    assert "visual_review" in mcp_http.MCP_BY_KIND["write"] and "visual_review" in mcp_http.MCP_BY_KIND["build"]
    assert "visual_review" not in mcp_http.MCP_BY_KIND["research"]
    d = [t for t in mcp_http.TOOL_DEFS if t["name"] == "visual_review"][0]
    assert len(d["description"].split()) < 50


def test_review_png_with_fake_model(tmp_path):
    Image.new("RGB", (3200, 800), "white").save(tmp_path / "shot.png")
    seen = []

    async def up(r):
        seen.append(await r.json())
        return web.json_response({"choices": [{"message": {"content": "area 1 / top: clipped -> pad [high]\nOverall: 3/5"}}]})

    async def go():
        app = web.Application()
        app.router.add_post("/v1/chat/completions", up)
        from aiohttp.test_utils import TestServer
        async with TestServer(app) as us:
            return await vision.review("shot.png", str(tmp_path), "contrast", upstream=str(us.make_url("/v1")))
    r = asyncio.run(go())
    assert r["score"] == "3" and r["images"] == 1 and r["type"] == "web"
    body = seen[0]
    parts = body["messages"][0]["content"]
    assert parts[1]["type"] == "image_url" and body["reasoning_effort"] == "low"
    import base64, io
    im = Image.open(io.BytesIO(base64.b64decode(parts[1]["image_url"]["url"].split(",", 1)[1])))
    assert im.width == 1600 and "contrast" in parts[0]["text"]


def test_attachment_notes(tmp_path):
    (tmp_path / "a.png").write_bytes(b"x")
    (tmp_path / "r.pdf").write_bytes(b"x")
    (tmp_path / "r.pdf.txt").write_text("p1\fp2\f")
    assert describe_attachment("a.png", tmp_path) == "- a.png (image; look at it with read_file)"
    note = describe_attachment("r.pdf", tmp_path)
    assert "2 pages; text in r.pdf.txt; read_file shows the pages)" in note


def test_shutdown_ends_busy_turn(tmp_path):
    events, saved = [], []

    async def emit(kind, data):
        events.append((kind, data))

    async def close():
        pass

    async def go():
        async def hang():
            await asyncio.sleep(60)
        s = SimpleNamespace(id="s1", busy=True, turn_t0=time.monotonic() - 2, meta={"dir": str(tmp_path)},
                            emit=emit, save=lambda: saved.append(1), subscribers=set(),
                            acp=SimpleNamespace(close=close), worker=asyncio.create_task(hang()))
        idle = SimpleNamespace(id="s2", busy=False, meta={}, emit=emit, save=lambda: None, subscribers=set(),
                               acp=None, worker=None)
        d = Daemon(token="ab" * 16)
        d.sessions = {"s1": s, "s2": idle}
        await d._on_shutdown(None)
        return s
    s = asyncio.run(go())
    assert events == [("turn_end", {"stopReason": "interrupted", "seconds": events[0][1]["seconds"]})]
    assert events[0][1]["seconds"] >= 2 and saved and s.meta["error"] == "interrupted by daemon restart"
    assert s.worker.cancelled()
