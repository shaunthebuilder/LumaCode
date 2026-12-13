"""Every chat can do everything; its kind only changes the guidance. And no chat runs on a step it finished long ago."""
import asyncio

import pytest

from lumacode import config, daemon, mcp_http, memory, pursue, skills as sk


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(daemon, "SESSIONS", tmp_path / "s")
    monkeypatch.setattr(memory, "PROFILE", tmp_path / "profile.md")
    (tmp_path / "s").mkdir()
    return tmp_path


@pytest.mark.parametrize("kind", mcp_http.KINDS)
def test_no_kind_lacks_a_tool(kind):
    assert "run_shell_command" not in mcp_http.excluded(kind) and mcp_http.core(kind) == mcp_http.core("write")
    assert sk.kind_refusal(["Bash", "Read", "Write"], kind) is None


@pytest.mark.parametrize("stuck, status", [(True, "stuck"), (False, "stopped")])
def test_a_goal_or_loop_that_went_round_in_circles_says_so(home, monkeypatch, stuck, status):
    s, ended = daemon.Daemon().create(str(home / "p"), "t", "research"), []

    async def prompt(*a):
        s.meta["run"], s.stuck, s.stop_asked = {"status": "running"}, stuck, True
        raise pursue.Stopped

    async def finish(sess, how, why):
        ended.append((how, why))
    monkeypatch.setattr(s, "_run_prompt", prompt)
    monkeypatch.setattr(pursue, "finish", finish)

    async def go():
        await s.submit("go")
        await s.worker
    asyncio.run(go())
    assert ended[0][0] == status and ("repeating" in ended[0][1]) is stuck


def test_an_old_plan_step_stops_being_called_now(home):
    s = daemon.Daemon().create(str(home / "p"), "t")
    s.plan, s.plan_call, s.calls_this_turn = [{"content": "Gather candidates from every source there is today", "status": "in_progress"}], 1, 5
    assert "Now: Gather candidates" in s.gateway_card()
    s.calls_this_turn = 2 + daemon.PLAN_STALE
    assert "if it's done, update the plan and move on)" in s.gateway_card()  # whole, not clipped
