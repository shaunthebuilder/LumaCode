"""After work completes the daemon asks the model server to release the model's memory (standby)."""
import asyncio
from types import SimpleNamespace

from aiohttp import web

from lumacode.daemon import Daemon


async def _upstream(hits, busy_first=0):
    app = web.Application()

    async def release(req):
        hits.append(req.path)
        if len(hits) <= busy_first:
            return web.json_response({"error": "busy"}, status=409)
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


def test_stopped_turn_releases_at_once():
    from lumacode.daemon import Session
    calls = []

    async def go():
        async def run_prompt(text):
            s.last_stop = "cancelled" if text == "stop me" else "end_turn"
        s = SimpleNamespace(queue=asyncio.Queue(), busy=False, meta={}, _run_prompt=run_prompt,
                            d=SimpleNamespace(schedule_standby=lambda after=None: calls.append(after)))
        await s.queue.put("stop me")
        await Session._work(s)
        await s.queue.put("finish me")
        await Session._work(s)
    asyncio.run(go())
    assert calls == [0, None]


def test_release_retries_while_splash_is_busy():
    hits = []

    async def go():
        runner, up = await _upstream(hits, busy_first=2)
        d = Daemon(token="ab" * 16)
        d.gw = SimpleNamespace(upstream=up)
        d.sessions = {}
        await d._standby_after(0)
        await runner.cleanup()
    asyncio.run(go())
    assert len(hits) == 3
