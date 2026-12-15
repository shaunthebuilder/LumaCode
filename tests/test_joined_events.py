"""Streamed text is saved in whole pieces: shown at once, read back whole, and old chats shrink without losing a word."""
import asyncio
import json
from types import SimpleNamespace

from lumacode import daemon
from lumacode.daemon import Session, _told, join_pieces


def piece(text, kind="agent_message_chunk", **more):
    return {"update": {"sessionUpdate": kind, "content": {"type": "text", "text": text}, **more}}


def chat(tmp_path, monkeypatch, **meta):
    monkeypatch.setattr(daemon, "SESSIONS", tmp_path)
    (tmp_path / "s1").mkdir()
    return Session(SimpleNamespace(policy={}), {"id": "s1", "dir": str(tmp_path), **meta})


def saved(p):
    return [json.loads(x) for x in p.read_text().splitlines()]


def test_pieces_go_out_at_once_and_are_saved_together(tmp_path, monkeypatch):
    s, seen = chat(tmp_path, monkeypatch), []

    async def go():
        hold = daemon._Hold()
        hold.late = seen
        s.subscribers.add(hold)
        for w in ("I ", "am ", "here"):
            await s.emit("update", piece(w))
        assert len(seen) == 3 and seen[0]["update"]["content"]["text"] == "I " and not s._events.exists()
        await s.emit("update", piece("hm", "agent_thought_chunk"))
        await s.emit("update", piece("", _meta={"usage": 1}))
        await s.emit("turn_end", {"seconds": 1})
    asyncio.run(go())
    evs = saved(s.events)
    assert [e["type"] for e in evs] == ["update"] * 3 + ["turn_end"]
    assert evs[0]["update"]["content"]["text"] == "I am here" and evs[2]["update"]["_meta"] == {"usage": 1}


def test_a_reader_and_the_clock_both_save_what_waits(tmp_path, monkeypatch):
    s = chat(tmp_path, monkeypatch)
    monkeypatch.setattr(daemon, "SAVE_EVERY", 0.05)

    async def go():
        await s.emit("update", piece("one"))
        assert saved(s.events)[0]["update"]["content"]["text"] == "one"
        await s.emit("update", piece("two"))
        await asyncio.sleep(0.1)
        assert len(saved(s._events)) == 2
    asyncio.run(go())


def test_an_old_chat_shrinks_and_says_the_same(tmp_path, monkeypatch):
    s = chat(tmp_path, monkeypatch)
    ev = lambda kind, d: json.dumps({"ts": "t", "type": kind, **d})
    old = [ev("user", {"text": "hi"})] + [ev("update", piece(f"w{i} ", "agent_thought_chunk")) for i in range(50)] \
        + ['{"ts": "t", "type": "update", "upd'] + [ev("update", piece("a")), ev("update", piece("é")), ev("turn_end", {})]
    s._events.write_text("\n".join(old) + "\n")
    s.join_saved()
    new = s._events.read_text().splitlines()
    assert len(new) == 5 and _told(new) == _told(old) and new[2] == old[51] and s.meta["joined"]
    assert join_pieces(new) == new


def test_a_mismatch_leaves_the_chat_alone(tmp_path, monkeypatch):
    s = chat(tmp_path, monkeypatch)
    old = "".join(json.dumps({"ts": "t", "type": "update", **piece(x)}) + "\n" for x in "abc")
    s._events.write_text(old)
    monkeypatch.setattr(daemon, "join_pieces", lambda lines: lines[:1])
    s.join_saved()
    assert s._events.read_text() == old and not s.meta.get("joined")
