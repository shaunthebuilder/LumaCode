"""After work completes the daemon asks the model server to release the model's memory (standby)."""
import asyncio
from types import SimpleNamespace

from aiohttp import web

from lumacode.daemon import Daemon


async def _upstream(hits):
    app = web.Application()

    async def release(req):
        hits.append(req.path)
        return web.json_response({"released": True})
    app.router.add_post("/v1/memory/release", release)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return runner, f"http://127.0.0.1:{port}/v1"


def test_release_only_when_all_idle():
    hits = []

    async def go():
        runner, up = await _upstream(hits)
        d = Daemon(token="ab" * 16)
        d.gw = SimpleNamespace(upstream=up)
        d.sessions = {"a": SimpleNamespace(busy=True)}
        await d._standby_after(0)
        assert hits == []
        d.sessions["a"].busy = False
        d.loops = {"l1": SimpleNamespace(state={"status": "running"})}
        await d._standby_after(0)
        assert hits == []
        d.loops["l1"].state["status"] = "done"
        await d._standby_after(0)
        await runner.cleanup()
    asyncio.run(go())
    assert hits == ["/v1/memory/release"]
