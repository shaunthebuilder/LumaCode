"""A chat's summary carries the time of its last message; without one it falls back to created."""
import asyncio

from lumacode import daemon as dm


def test_summary_carries_the_last_message_time(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "SESSIONS", tmp_path / "sessions")

    async def go():
        d = dm.Daemon(token="ab" * 16)
        d.app()  # builds the pulse, whose rows are the chat summaries the UI sorts by
        s = d.create("", "t")
        assert d.pulse.rows_now()[s.id]["last"] == s.meta["created"], "a chat never used has only its created time"
        await s._heard("the latest message", [])
        listed = d.pulse.rows_now()[s.id]
        assert listed["last"] == s.meta["last"] and listed["last"] >= s.meta["created"]
        s.meta.pop("last")  # a chat made before this change
        assert d.pulse.rows_now()[s.id]["last"] == s.meta["created"]
    asyncio.run(go())


def test_usual_comes_from_saved_turns(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "SESSIONS", tmp_path / "sessions")

    async def go():
        d = dm.Daemon(token="ab" * 16)
        d.app()
        assert dm.usual_secs("chat") == 0, "too few turns saved to say anything"
        dm.note_turn("chat", 100)
        dm.note_turn("chat", 200)
        dm.note_turn("chat", 300)
        assert dm.usual_secs("chat") == 200 and dm.usual_secs("run") == 0
        s = d.create("", "t")
        assert d.pulse.rows_now()[s.id]["usual"] == 200
        s.meta["run"] = {"status": "running", "goal": "g", "checks": []}  # a goal at work: its own usual time
        assert d.pulse.rows_now()[s.id]["usual"] == 0
        for n in range(10, 420, 10):  # the record stays small, newest kept
            dm.note_turn("chat", n)
        assert len(dm.times()) == 40 and dm.times()[-1]["t"] == 410
    asyncio.run(go())