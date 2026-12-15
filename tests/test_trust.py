"""What has to hold when things go wrong: a restart, a damaged file, a step that can't be taken back."""
import asyncio
import json
from types import SimpleNamespace

from lumacode import daemon, pursue
from lumacode.policy import Decision
from test_reviewer import FakeS, _gateway, _setup


def chunk(t):
    return {"type": "update", "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": t}}}


def chat(tmp_path, *events):
    p = tmp_path / "events.jsonl"
    p.write_text("".join(json.dumps({"ts": "t", **e}) + "\n" for e in events))
    return SimpleNamespace(events=p)


def said(t):
    return {"type": "user", "text": t}


TOOL = {"type": "update", "update": {"sessionUpdate": "tool_call", "title": "shell"}}


# ---- a restart keeps both sides ------------------------------------------------------
def test_both_sides_come_back_without_the_current_message(tmp_path):
    s = chat(tmp_path, {**said("pick a code name"), "attachments": ["/x/brief.pdf"]}, chunk("It's "), chunk("BLUE HERON."), TOOL,
             {"type": "update", "update": {"sessionUpdate": "agent_thought_chunk", "content": {"text": "secret thought"}}},
             chunk("Saved."), {"type": "files", "files": [{"path": "name.txt"}]}, said("what was it?"), said("and the date?"))
    with open(s.events, "a") as f:
        f.write('{"ts": "t", "type": "user", "te')  # cut short by a crash
    h = pursue.history(s, "what was it?")
    assert h == "User: pick a code name\n(Attached: brief.pdf)\n\nYou: It's BLUE HERON.\n\nSaved.\n(Files: name.txt)"
    assert "Never make up an answer" in pursue.recap(h) and pursue.recap("") == ""
    assert pursue.history(chat(tmp_path)) == ""


def test_the_same_words_as_an_answered_message_stay(tmp_path):
    s = chat(tmp_path, said("continue"), chunk("Did part 1."), said("continue"))
    assert pursue.history(s, "continue") == "User: continue\n\nYou: Did part 1."


def test_long_chats_keep_the_newest_whole(tmp_path):
    ev = []
    for i in range(200):
        ev += [said(f"ask {i} " + "a" * 400), chunk(f"answer {i} " + "b" * 3000)]
    h = pursue.history(chat(tmp_path, *ev, said("last"), chunk("START" + "c" * 20000 + "END")))
    assert len(h) < 50_000 and "START" in h and "END" in h and "answer 199 " + "b" * 3000 in h
    assert "earlier messages left out" in h[:60] and "ask 180 " in h and "ask 2 " not in h


# ---- one damaged file doesn't stop the rest -------------------------------------------
def test_damaged_chats_are_set_aside(tmp_path, monkeypatch):
    home = tmp_path / "sessions"
    monkeypatch.setattr(daemon, "SESSIONS", home)
    monkeypatch.setattr(daemon, "APPROVALS", tmp_path / "approvals.jsonl")
    (tmp_path / "approvals.jsonl").write_text('[1]\n{"no": "id"}\n{"id": "a1", "sta\n{"id": "a2", "status": "done"}\n')
    good = {"id": "good", "dir": str(tmp_path), "status": "idle"}
    for name, text in {"good": json.dumps(good), "cut": '{"id": "cut", "di', "empty": "", "list": "[]", "nodir": '{"id": "nodir"}',
                       "other": json.dumps(good), "odd": json.dumps({**good, "id": "odd", "status": "active", "acp_sessions": ["x"]})}.items():
        (home / name).mkdir(parents=True)
        (home / name / "meta.json").write_text(text)
        (home / name / "events.jsonl").write_text("kept\n")
    (tmp_path / "sessions-damaged" / "cut").mkdir(parents=True)
    d = daemon.Daemon()
    d.load()
    assert list(d.sessions) == ["good"] and sorted(d.damaged) == ["cut", "empty", "list", "nodir", "odd", "other"]
    assert (tmp_path / "sessions-damaged" / "cut-2" / "events.jsonl").read_text() == "kept\n" and [p.name for p in home.iterdir()] == ["good"]
    assert list(daemon.approvals_state()) == ["a2"]
    d.sessions["good"].meta["title"] = "x"
    d.sessions["good"].save()
    assert sorted(p.name for p in (home / "good").iterdir()) == ["events.jsonl", "meta.json"]
    try:
        d.sessions["good"].meta["bad"] = object()  # a save that fails halfway leaves the last good one
        d.sessions["good"].save()
    except TypeError:
        pass
    assert json.loads((home / "good" / "meta.json").read_text())["title"] == "x" and len(list((home / "good").iterdir())) == 2


def test_a_cut_short_event_is_skipped():
    assert daemon._event('{"type": "user"}') == {"type": "user"} and daemon._event('{"ty') is None and daemon._event("3") is None


# ---- what leaves this Mac always asks --------------------------------------------------
def test_no_model_can_approve_a_push(monkeypatch):
    me, params, reviews = _setup(monkeypatch, "gray", "approve")
    judged = []

    async def judge(*a):
        judged.append(a)
        return {"verdict": "allow", "p_allow": 0.99}
    monkeypatch.setattr(daemon, "judge", judge)
    monkeypatch.setattr(daemon, "decide_tool", lambda ctx, tc: Decision("ask", "git push", "shell in /p: git push"))
    ran = []

    async def run():
        ran.append(1)
        return True, "pushed"
    monkeypatch.setattr(daemon.outside, "plan", lambda ctx, tc: daemon.outside.Job("git push", "it leaves this Mac", run))
    for answer, option in (("deny", "n"), ("approve", "n")):  # approved: LumaCode pushes, so the agent's own call is turned down
        s = FakeS()
        s.last_request = "push it to the remote for me please"
        assert _gateway(me, s, params, answer) == (option, True)
        assert next(e for e in reversed(s.events) if e[0] == "permission")[1]["by"] == "user"
        assert len(ran) == (answer == "approve") and ("It worked" in getattr(s, "ran", "")) == (answer == "approve")
    assert not judged and not reviews
