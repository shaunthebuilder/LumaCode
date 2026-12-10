"""LumaCode writes Goal, Now and Next itself at the end of each turn."""
import time

from lumacode import memory


def _state(p):
    return (p / ".luma" / "state.md").read_text()


def test_turn_state_goal_now_next(tmp_path):
    memory.ensure_project(tmp_path, "news")
    memory.propose(tmp_path, "Next", "check the Screen section by hand")
    memory.promote_auto(tmp_path)
    t0 = time.time() - 1
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "The-Context.html").write_text("x")
    plan = [{"content": "Gather news", "status": "completed"}, {"content": "Send to Telegram", "status": "pending"}]
    memory.write_turn_state(tmp_path, "Get me the /news", "end_turn",
                            "Here's today's edition: [The Context](/x/y.html). Six stories lead.",
                            [str(tmp_path / "edition.md")], plan, since=t0)
    s = _state(tmp_path)
    assert "## Goal\n- Get me the /news\n" in s
    now = memory.section_first(tmp_path, "Now")
    assert "Finished. Files: out/The-Context.html, edition.md." in now
    assert "Said: Here's today's edition: The Context." in now
    assert "- check the Screen section by hand" in s and "- plan: Send to Telegram" in s
    assert "Gather news" not in s

    # next turn: Goal stays, Now is replaced, finished plan lines go, the model's own Next line stays
    memory.write_turn_state(tmp_path, "something else", "cancelled", "", [], [])
    s = _state(tmp_path)
    assert "- Get me the /news" in s and "something else" not in s
    assert memory.section_first(tmp_path, "Now").endswith("Stopped by the user.")
    assert s.count("## Now\n- ") == 1
    assert "plan: Send to Telegram" not in s and "- check the Screen section by hand" in s
    assert all(len(l) < memory.MAX_LINE + 2 for l in s.splitlines())
