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
        await d._standby_after(0)
        await runner.cleanup()
    asyncio.run(go())
    assert hits == ["/v1/memory/release"]


def test_a_turn_holds_the_model_and_notes_when_it_went_quiet():
    from lumacode.daemon import STANDBY_AFTER, Session
    calls = []

    async def go():
        async def run_prompt(text):
            s.last_stop = "cancelled"

        async def nothing(*a):
            return None
        s = SimpleNamespace(queue=asyncio.Queue(), busy=False, meta={}, _run_prompt=run_prompt,
                            _tell_done=lambda: None, _before=nothing, _after=nothing,
                            d=SimpleNamespace(keep_awake=lambda: None, schedule_standby=lambda after=None: calls.append(after)))
        await s.queue.put("stop me")
        await Session._work(s)
        assert s.quiet_since > 0
    asyncio.run(go())
    assert calls == [None] and STANDBY_AFTER >= 120


def test_short_memory_releases_early(monkeypatch):
    from lumacode import daemon
    hits = []
    monkeypatch.setattr(daemon, "memory_short", lambda: True)

    async def go():
        runner, up = await _upstream(hits)
        d = Daemon(token="ab" * 16)
        d.gw, d.sessions = SimpleNamespace(upstream=up), {}
        real = asyncio.sleep
        monkeypatch.setattr(daemon.asyncio, "sleep", lambda s: real(0))
        await asyncio.wait_for(d._standby_after(600), 5)
        assert d.model_off
        await runner.cleanup()
    asyncio.run(go())
    assert hits == ["/v1/memory/release"]


def test_waking_calls_the_model_once_and_not_while_it_is_up_or_memory_is_short(monkeypatch):
    from lumacode import daemon
    from lumacode.gateway import Gateway
    short, asked = [False], []
    monkeypatch.setattr(daemon, "memory_short", lambda: short[0])

    async def go():
        app = web.Application()

        async def answer(req):
            asked.append(await req.json())
            return web.json_response({})
        app.router.add_post("/v1/chat/completions", answer)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        d = Daemon(token="ab" * 16)
        d.gw = Gateway(d, upstream=f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/v1")
        monkeypatch.setattr(d, "schedule_standby", lambda after=None: None)
        await d.wake()
        await d.wake()  # it's up
        assert len(asked) == 1 and asked[0]["max_tokens"] == 1
        d.model_off, short[0] = True, True
        await d.wake()
        assert len(asked) == 1 and d.gw.gate.busy == 0
        await d.gw.http.close()
        await runner.cleanup()
    asyncio.run(go())


def test_only_long_idle_chats_lose_their_processes(monkeypatch):
    import time

    from lumacode import daemon
    monkeypatch.setattr(daemon, "memory_short", lambda: False)
    closed = []

    def chat(name, **k):
        async def end(reason):
            closed.append((name, reason))
        return SimpleNamespace(**{"acp": object(), "busy": False, "queue": asyncio.Queue(), "meta": {}, "end_acp": end,
                                  "quiet_since": time.monotonic() - 3 * 3600, **k})

    async def go():
        d = Daemon(token="ab" * 16)
        d.sessions = {"a": chat("a"), "b": chat("b", busy=True), "c": chat("c", quiet_since=time.monotonic()),
                      "d": chat("d", meta={"run": {"status": "running"}})}
        await d.close_idle()
    asyncio.run(go())
    assert closed == [("a", "idle")]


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
