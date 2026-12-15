import asyncio
import urllib.request
from types import SimpleNamespace

import pytest

from lumacode import daemon, reviewer
from lumacode.policy import Decision

CFG = {"enabled": True, "url": "http://127.0.0.1:8002/v1/chat/completions", "model": "qwen4-35b-a3b", "timeout_s": 20}


# ---- reply parsing -----------------------------------------------------------
def test_parse_approve():
    r = reviewer.parse_reply('sure: {"decision":"approve","reason":"reads project files"} done')
    assert r == {"decision": "approve", "reason": "reads project files"}


def test_parse_escalate_and_junk():
    assert reviewer.parse_reply('{"decision":"escalate","reason":"deletes data"}')["decision"] == "escalate"
    assert reviewer.parse_reply("I think it is fine")["decision"] == "escalate"
    assert reviewer.parse_reply('{"decision":"Approve"}')["decision"] == "escalate"
    assert reviewer.parse_reply('{broken')["decision"] == "escalate"


class _Resp:
    def __init__(self, data): self.data = data
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def json(self, content_type=None): return self.data


class _Sess:
    def __init__(self, data, boom=False): self.data, self.boom, self.body = data, boom, None
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    def post(self, url, json=None):
        if self.boom:
            raise OSError("connection refused")
        self.body = json
        return _Resp(self.data)


def _patch(monkeypatch, sess):
    monkeypatch.setattr(reviewer.aiohttp, "ClientSession", lambda timeout=None: sess)


def test_review_approve_and_body(monkeypatch):
    sess = _Sess({"choices": [{"message": {"content": '{"decision":"approve","reason":"ok"}'}}]})
    _patch(monkeypatch, sess)
    r = asyncio.run(reviewer.review("shell in /p: ls", "list", "/p", CFG))
    assert r["decision"] == "approve" and isinstance(r["seconds"], float)
    b = sess.body
    assert b["temperature"] == 0 and b["max_tokens"] == 800
    assert b["chat_template_kwargs"] == {"enable_thinking": False}
    assert b["messages"][0]["content"] == reviewer.SYSTEM_PROMPT


def test_review_junk_and_exception_escalate(monkeypatch):
    _patch(monkeypatch, _Sess({"error": "x"}))
    assert asyncio.run(reviewer.review("a", "b", "/p", CFG))["decision"] == "escalate"
    _patch(monkeypatch, _Sess(None, boom=True))
    r = asyncio.run(reviewer.review("a", "b", "/p", CFG))
    assert r["decision"] == "escalate" and r["reason"].startswith("reviewer unavailable:")


# ---- daemon park path --------------------------------------------------------
class FakeS:
    async def copied(self): pass

    def __init__(self):
        self.id, self.ctx, self.last_request, self.meta, self.events = "s1", None, "req", {"dir": "/p"}, []
        self.last_deny = None
    async def emit(self, kind, data): self.events.append((kind, data))


def _setup(monkeypatch, verdict, decision):
    calls = []
    monkeypatch.setattr(daemon, "decide_tool", lambda ctx, tc: Decision(verdict, "why", "shell in /p: du"))
    async def fake_judge(*a): return {"verdict": "park", "p_allow": 0.1}
    async def fake_review(*a):
        calls.append(a)
        return {"decision": decision, "reason": f"reviewer says {decision}", "seconds": 0.5}
    monkeypatch.setattr(daemon, "judge", fake_judge)
    monkeypatch.setattr(daemon, "review", fake_review)
    for n in ("audit", "approvals_append"):
        monkeypatch.setattr(daemon, n, lambda *a, **k: None)
    monkeypatch.setattr(daemon.memory, "log", lambda *a, **k: None)
    me = SimpleNamespace(policy={"judge": {}, "reviewer": CFG}, waiters={})
    params = {"toolCall": {}, "options": [{"kind": "allow_once", "optionId": "y"}, {"kind": "reject_once", "optionId": "n"}]}
    return me, params, calls


def test_daemon_reviewer_approve_skips_park(monkeypatch):
    me, params, calls = _setup(monkeypatch, "gray", "approve")
    s = FakeS()
    out = asyncio.run(daemon.Daemon.gateway(me, s, params))
    kinds = [k for k, _ in s.events]
    assert "parked" not in kinds and "auto_approved" in kinds
    assert out["outcome"]["optionId"] == "y" and len(calls) == 1


def test_daemon_reviewer_escalate_parks_with_reason(monkeypatch):
    me, params, calls = _setup(monkeypatch, "gray", "escalate")
    s = FakeS()

    async def go():
        t = asyncio.create_task(daemon.Daemon.gateway(me, s, params))
        while not me.waiters:
            await asyncio.sleep(0.01)
        next(iter(me.waiters.values())).set_result("deny")
        return await t
    out = asyncio.run(go())
    parked = [d for k, d in s.events if k == "parked"]
    assert parked and parked[0]["reviewer"]["reason"] == "reviewer says escalate"
    assert "auto_approved" not in [k for k, _ in s.events] and out["outcome"]["optionId"] == "n"


ASKED = "What is the installed version of Splash?"


def _gateway(me, s, params, answer="deny"):
    """One permission request; answers the approval card if one appears. Returns (option, asked the user?)."""
    async def go():
        t = asyncio.create_task(daemon.Daemon.gateway(me, s, params))
        while not me.waiters and not t.done():
            await asyncio.sleep(0.01)
        asked = bool(me.waiters)
        if asked:
            me.waiters.pop(next(iter(me.waiters))).set_result(answer)
        return (await t)["outcome"]["optionId"], asked
    return asyncio.run(go())


def test_parse_refuse_needs_a_reason():
    assert reviewer.parse_reply('{"decision":"refuse","reason":"not asked for"}')["decision"] == "refuse"
    assert reviewer.parse_reply('{"decision":"refuse","reason":""}')["decision"] == "escalate"


def test_refusal_goes_back_to_the_model_then_asks(monkeypatch):
    me, params, _ = _setup(monkeypatch, "gray", "refuse")
    s = FakeS()
    s.last_request = ASKED
    assert _gateway(me, s, params) == ("n", False)
    kinds = [k for k, _ in s.events]
    assert "sent_back" in kinds and "parked" not in kinds
    assert "reviewer says refuse" in s.last_deny[1] and s.sent_back
    perm = [d for k, d in s.events if k == "permission"][0]
    assert perm["final"] == "deny" and perm["by"] == "reviewer"
    assert _gateway(me, s, params) == ("n", True)  # second in a row: the user decides
    assert s.last_deny[1] == "you declined it" and not s.sent_back


def test_allowed_step_resets_the_refusal_count(monkeypatch):
    me, params, _ = _setup(monkeypatch, "gray", "refuse")
    s = FakeS()
    s.last_request, s.refused = ASKED, 1
    monkeypatch.setattr(daemon, "decide_tool", lambda ctx, tc: Decision("allow", "read", "shell in /p: ls"))
    assert _gateway(me, s, params) == ("y", False) and s.refused == 0


def test_refusal_asks_user_on_bare_go_ahead_or_no_follow_up_left(monkeypatch):
    me, params, _ = _setup(monkeypatch, "gray", "refuse")
    s = FakeS()
    s.last_request = "yes, go ahead"
    assert _gateway(me, s, params, "approve") == ("y", True)
    s = FakeS()
    s.last_request, s.follow_ups = ASKED, daemon.MAX_FOLLOW_UPS
    assert _gateway(me, s, params, "approve") == ("y", True)


def test_daemon_deny_never_reviewed(monkeypatch):
    me, params, calls = _setup(monkeypatch, "deny", "approve")
    s = FakeS()
    out = asyncio.run(daemon.Daemon.gateway(me, s, params))
    assert calls == [] and out["outcome"]["optionId"] == "n"


# ---- live --------------------------------------------------------------------
def _splash_up():
    try:
        urllib.request.urlopen("http://127.0.0.1:8002/v1/models", timeout=2)
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _splash_up(), reason="Splash not answering on 127.0.0.1:8002")
def test_live_reviewer_approves_du():
    r = asyncio.run(reviewer.review("shell in /p: du -sh /p/imgs", "make study notes from these photos", "/p", CFG))
    print(f"\nLIVE reviewer: {r}")
    assert r["decision"] == "approve", r


def test_clip_keeps_head_and_tail():
    from lumacode.reviewer import clip
    assert clip("short") == "short"
    s = "H" * 7000 + "M" * 5000 + "T" * 7000
    c = clip(s)
    assert c.startswith("H" * 6000) and c.endswith("T" * 6000) and "[harness omitted 7000 chars]" in c
