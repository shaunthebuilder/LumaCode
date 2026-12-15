"""The window and the Mac app ask once, and hear back when something changes."""
import asyncio
import time

from lumacode import pulse
from lumacode.daemon import plain_line
from lumacode.pulse import Pulse


def kit():
    rows, parts = {"a": {"id": "a", "status": "idle"}, "b": {"id": "b", "status": "idle"}}, {"approvals": []}

    async def status():
        return {"ok": True}
    return rows, parts, Pulse(lambda: {k: dict(v) for k, v in rows.items()}, lambda: {k: list(v) for k, v in parts.items()}, status)


def test_first_everything_then_only_what_changed():
    async def go():
        rows, parts, p = kit()
        first = await p.wait(0)
        assert first["all"] and len(first["sessions"]) == 2 and first["status"] == {"ok": True} and first["approvals"] == []
        t0 = time.monotonic()
        waiting = asyncio.create_task(p.wait(first["v"], first["boot"]))
        await asyncio.sleep(0.1)
        assert not waiting.done()
        rows["b"]["status"] = "busy"
        got = await asyncio.wait_for(waiting, 3)
        assert time.monotonic() - t0 < 1 and got["sessions"] == [{"id": "b", "status": "busy"}] and "approvals" not in got and not got["all"]
        del rows["a"]
        got = await p.wait(got["v"], got["boot"])
        assert got["gone"] == ["a"] and got["sessions"] == []
        assert (await p.wait(got["v"], "another daemon"))["all"]
    asyncio.run(go())


def test_nothing_new_waits_and_goes_back_empty():
    async def go():
        _, _, p = kit()
        first = await p.wait(0)
        t0 = time.monotonic()
        got = await p.wait(first["v"], first["boot"], hold=0.3)
        assert time.monotonic() - t0 >= 0.3 and got["v"] == first["v"] and got["sessions"] == []
        await asyncio.sleep(pulse.LOOK_EVERY * 1.5)
        assert p.ticker.done()  # nobody's waiting, so nobody looks
    asyncio.run(go())


def test_news_is_heard_once_and_not_by_latecomers():
    async def go():
        _, _, p = kit()
        first = await p.wait(0)
        waiting = asyncio.create_task(p.wait(first["v"], first["boot"]))
        await asyncio.sleep(0.05)
        p.tell({"kind": "finished", "title": "Deck"})
        got = await asyncio.wait_for(waiting, 1)
        assert got["news"] == [{"kind": "finished", "title": "Deck"}]
        assert (await p.wait(got["v"], got["boot"], hold=0.05))["news"] == [] and (await p.wait(0))["news"] == []
        closing = asyncio.create_task(p.wait(got["v"], got["boot"]))
        await asyncio.sleep(0.05)
        p.close()
        await asyncio.wait_for(closing, 1)
    asyncio.run(go())


def test_a_reply_becomes_one_plain_line():
    assert plain_line("\n## Done: see [memo.docx](memo.docx), **2 pages**.\nMore") == "Done: see memo.docx, 2 pages."
    assert len(plain_line("word " * 100)) <= 143 and plain_line("") == ""


def test_a_finished_task_is_told_with_its_title_and_first_line(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from lumacode import daemon
    monkeypatch.setattr(daemon, "SESSIONS", tmp_path)
    (tmp_path / "s1").mkdir()
    told = []
    s = daemon.Session(SimpleNamespace(policy={}, pulse=SimpleNamespace(tell=told.append)), {"id": "s1", "dir": str(tmp_path), "title": "Q3 memo"})
    s.turn_t0, s.reply, s.last_stop = time.monotonic() - 90, "**Done.** It's in memo.docx", "end_turn"
    s._tell_done()
    s.last_stop = "cancelled"  # you stopped it, so you know
    s._tell_done()
    s.last_stop, s.meta["error"] = None, "agent process exited"
    s._tell_done()
    assert [(x["how"], x["title"], x["line"]) for x in told] == [("done", "Q3 memo", "Done. It's in memo.docx"), ("failed", "Q3 memo", "agent process exited")]
    assert told[0]["seconds"] == 90
