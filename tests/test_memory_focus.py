import asyncio
import json

import pytest

from lumacode import memory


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
    memory.resolve(None, r["id"], False)
    assert "short answers" not in memory.PROFILE.read_text()


def test_context_order(proj):
    ctx = memory.build_context(proj)
    assert ctx.index("User profile") < ctx.index("Project card") < ctx.index("Task state")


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
    d.policy["reviewer"] = {"enabled": False}  # or it asks the live model, and fails whenever that's busy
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


# ---- what it says it saved is what it saved -----------------------------------------------
def test_a_chat_without_a_folder_notes_facts_about_you(proj):
    for section in ("Gotchas", "Decisions", "preferences"):
        r = memory.propose(proj, section, f"Budget is 40k, {section}", chat=True)
        assert (r["section"], r["status"], r["where"]) == ("profile", "needs-approval", "everywhere") and r["message"].startswith("not saved yet")
    assert memory.read_proposals(proj) == [] and memory.promote_auto(proj) == 0
    assert "hasn't answered" in memory.propose(proj, "Gotchas", "Budget is 40k, Gotchas", chat=True)["message"]
    memory.resolve(None, r["id"], True)
    assert "Budget is 40k, preferences" in memory.build_context(proj) and "Budget is 40k, Gotchas" not in memory.build_context(proj)
    assert memory.propose(proj, "Next", "Finish it", chat=True)["where"] == "chat"
    assert memory.propose(proj, "Gotchas", "Port 80 is taken")["message"] == "saved for later chats in this folder"


def test_no_is_remembered_and_forgotten_lines_can_come_back(proj):
    r = memory.propose(proj, "profile", "Has a cat.")
    memory.resolve(None, r["id"], False)
    assert "said no" in memory.propose(proj, "profile", "Has a cat.")["message"]
    r = memory.propose(proj, "profile", "Has a dog.")
    memory.resolve(None, r["id"], True)
    assert memory.propose(proj, "profile", "has a dog")["message"] == "already saved"
    memory.forget(None, "Remembered", "Has a dog.")
    assert "dog" not in memory.PROFILE.read_text() and "Likes plain prose." in memory.PROFILE.read_text()
    assert memory.propose(proj, "profile", "Has a dog.")["status"] == "needs-approval"
    with pytest.raises(memory.MemoryError_):
        memory.forget(None, "Remembered", "Has a dog.")


def test_remembered_lines_keep_their_own_heading(proj):
    memory.PROFILE.write_text("# Profile\n\n## Remembered\n- One\n\n## This Mac\n- M5\n")
    memory.add_to_profile("Two")
    assert memory.about() == [{"section": "Remembered", "line": "One"}, {"section": "Remembered", "line": "Two"}, {"section": "This Mac", "line": "M5"}]
