import asyncio
import json

import pytest

from lumacode import focus, memory


@pytest.fixture
def proj(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "PROFILE", tmp_path / "profile.md")
    (tmp_path / "profile.md").write_text("# Profile\n- Likes plain prose.\n")
    p = tmp_path / "p"
    p.mkdir()
    memory.ensure_project(p, "Test goal")
    return p


def test_validation(proj):
    with pytest.raises(memory.MemoryError_):
        memory.propose(proj, "Bogus", "x")
    with pytest.raises(memory.MemoryError_):
        memory.propose(proj, "Now", "two\nlines")
    with pytest.raises(memory.MemoryError_):
        memory.propose(proj, "Now", "x" * 300)
    with pytest.raises(memory.MemoryError_):
        memory.propose(proj, "Now", "   ")
    assert memory.propose(proj, "now", "y" * 299)["ok"]


def test_dedupe_and_approval(proj):
    a = memory.propose(proj, "Gotchas", "Splash idles after 5 minutes.")
    b = memory.propose(proj, "Gotchas", "splash idles after 5 minutes")
    assert a["status"] == "pending" and b.get("duplicate")
    d = memory.propose(proj, "Decisions", "Use python-pptx for decks.")
    assert d["status"] == "needs-approval"
    assert memory.promote_auto(proj) == 1          # Gotchas promoted, Decision waits
    state = (proj / ".luma/state.md").read_text()
    assert "Splash idles" in state and "python-pptx" not in state
    memory.resolve(proj, d["id"], True)
    assert "python-pptx" in (proj / ".luma/state.md").read_text()
    assert memory.propose(proj, "Decisions", "Use python-pptx for decks.").get("duplicate")


def test_profile_needs_approval(proj):
    r = memory.propose(proj, "profile", "Prefers short answers.")
    assert r["status"] == "needs-approval"
    memory.resolve(proj, r["id"], False)
    assert "short answers" not in memory.PROFILE.read_text()


def test_context_order(proj):
    ctx = memory.build_context(proj)
    assert ctx.index("User profile") < ctx.index("Project card") < ctx.index("Task state")


@pytest.mark.parametrize("goal,step", [
    ("Create app.py printing 2+2 and run it", "write app.py"),
    ("x" * 2000, "y" * 1000),
    ("short", "x"),
    ("a very long goal " * 40, "an equally long current step description " * 20),
    ("", ""),
])
def test_focus_card_length(goal, step):
    card = focus.focus_card(goal, step, None, "turn 3/50, context 14K of 128K")
    assert focus.est_tokens(card) < focus.MAX_TOKENS
    assert "em dashes" in card and "Goal:" in card and "Budget:" in card


def test_focus_card_forces_em_dash_rule():
    card = focus.focus_card("g", "s", ["Rule A.", "Rule B.", "Rule C."], "b")
    assert "No em dashes" in card


def test_gateway_parks_and_resumes(tmp_path, monkeypatch):
    """Judge unreachable -> fail closed -> parked; approve via the daemon resolves it."""
    from lumacode import config, daemon
    monkeypatch.setattr(daemon, "APPROVALS", tmp_path / "approvals.jsonl")
    monkeypatch.setattr(daemon, "AUDIT", tmp_path / "audit.log")
    monkeypatch.setattr(daemon.subprocess, "run", lambda *a, **k: None)  # no uappnd on tmp files
    monkeypatch.setattr(daemon, "SESSIONS", tmp_path / "sessions")
    monkeypatch.setattr(memory, "PROFILE", tmp_path / "profile.md")
    d = daemon.Daemon()
    d.policy["judge"]["url"] = "http://127.0.0.1:9/v1/judgments"   # nothing listens: judge fails
    (tmp_path / "sessions").mkdir()
    s = d.create(str(tmp_path / "proj"), "t")
    params = {"toolCall": {"kind": "execute", "_meta": {"toolName": "run_shell_command"},
                           "rawInput": {"command": "npm install left-pad"}},
              "options": [{"optionId": "proceed_once", "kind": "allow_once"},
                          {"optionId": "cancel", "kind": "reject_once"}]}

    async def run():
        t = asyncio.create_task(d.gateway(s, params))
        for _ in range(100):
            await asyncio.sleep(0.05)
            pend = [a for a in daemon.approvals_state().values() if a["status"] == "pending"]
            if pend:
                break
        assert pend, "action was not parked"
        d.resolve_approval(pend[0]["id"], "approve")
        return await asyncio.wait_for(t, 5)

    res = asyncio.run(run())
    assert res["outcome"]["optionId"] == "proceed_once"
    lines = [json.loads(l) for l in (tmp_path / "audit.log").read_text().splitlines()]
    assert [l["final"] for l in lines] == ["park", "allow"]
