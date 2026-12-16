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