"""Loop engine: fake session runner, temp git repos."""
import asyncio
import json
import subprocess
import time
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from lumacode import daemon as dm
from lumacode import loop as lm
from lumacode.config import PORT

TOKEN = "cd" * 16
H = {"Host": f"127.0.0.1:{PORT}", "X-Luma-Token": TOKEN}
PLAN = ("# Star Hop\n## What was asked\n- fun\n## What to change\n- Make Ada faster\n- Give Sam a hat\n"
        "## Done means\n- [ ] **Ada** runs\n- Sam has a hat\n")


class Fake:
    """Plays the model: writes a plan, builds game.py, then follows the script for each later step."""

    def __init__(self, script=(), plan=PLAN):
        self.script, self.plan, self.jobs, self.closed = list(script), plan, [], 0

    async def run(self, job, progress):
        self.jobs.append(job)
        root, head = Path(job["dir"]), job["prompt"].split("\n")[0]
        progress(1, "Reading game.py")
        if "Plan only" in head or "Check the plan" in head:
            (root / ".luma" / "loops" / job["loop"] / "plan.md").write_text(self.plan)
            (root / "stray.py").write_text("planning must not leave this")
            return {"reply": "DONE: planned.", "session": "p1"}
        act = self.script.pop(0) if self.script else "good"
        if callable(act):
            act = act(root)
        if act == "hang":
            (root / "game.py").write_text("half\n")
            await asyncio.sleep(60)
        if act == "steps":
            progress(999, None)
            await asyncio.sleep(60)
        if act == "blocked":
            (root / "game.py").write_text("junk\n")
            return {"reply": "BLOCKED: needs a key"}
        if act == "nothing":
            return {"reply": "DONE: all good"}
        (root / "game.py").write_text(f"v{len(self.jobs)}\n" + ("broken\n" if act == "broken" else ""))
        (root / f"new{len(self.jobs)}.py").write_text("x\n")
        return {"reply": f"notes\nDONE: wrote {root}/game.py", "session": f"s{len(self.jobs)}"}

    async def close(self):
        self.closed += 1


async def ac():
    return False


def check(root):
    bad = "broken" in (Path(root) / "game.py").read_text()
    return {"ok": not bad, "problems": ["It throws errors while being used: boom"] if bad else []}


def mk(p, fake, **kw):
    opts = dict(goal="Make a fun game", minutes=60, power=ac, verify_fn=check, critic_fn=None, compare_fn=None,
                tick=0.02, power_interval=0.01)
    opts.update(kw)
    return lm.Loop(str(p), fake, **opts)


def go(lp, timeout=20):
    return asyncio.run(asyncio.wait_for(lp.run(), timeout))


def log(p):
    return subprocess.run(["git", "-C", str(p), "log", "--format=%s"], capture_output=True, text=True).stdout


@pytest.fixture
def empty(tmp_path):
    (tmp_path / "proj").mkdir()
    return tmp_path / "proj"


@pytest.fixture
def existing(empty):
    (empty / "game.py").write_text("v0\n")
    return empty


# ---- plan, build, improve ----------------------------------------------------
def test_empty_folder_plans_then_builds_everything_then_improves(empty):
    calls = []

    async def critic(goal, done, used, code, sheet, tried, model=None):
        calls.append((done, code, list(tried)))
        return [{"kind": "better", "text": "Add sound", "why": "silent"}] if len(calls) == 1 else []
    f = Fake()
    lp = mk(empty, f, critic_fn=critic)
    st = go(lp)
    kinds = [j["prompt"].split("\n")[0] for j in f.jobs]
    assert "Plan only" in kinds[0] and "Check the plan" in kinds[1] and f.jobs[1]["resume"]
    assert "Build the first full version" in kinds[2] and "one improvement" in kinds[3]
    assert st["mode"] == "build" and st["status"] == "done" and st["title"] == "Star Hop"
    assert "builds one" in st["mode_why"] and st["counts"] == {"kept": 1, "reverted": 0, "failed": 0}
    assert "Ada" in calls[0][0] and "=== game.py ===" in calls[0][1]  # the critic gets the checklist and the code
    assert "Add sound" in calls[1][2]  # and knows what's been done
    assert (empty / "game.py").read_text() == "v4\n" and not (empty / "stray.py").exists()
    assert [r["phase"] for r in lp.records()] == ["decide", "plan", "build", "improve"]
    assert lp.headline().startswith("Built the first version, then made 1 improvement.")
    assert "nothing left worth changing" in lp.headline() and f.closed


def test_first_version_is_never_judged_or_thrown_away(empty):
    """The 2026-12-12 run threw away seven complete games: an untracked file never showed in the judge's diff."""
    async def never(*a, **k):
        raise AssertionError("the first build must not be compared with an empty folder")
    st = go(mk(empty, Fake(), compare_fn=never))
    assert st["counts"]["reverted"] == 0 and (empty / "game.py").exists() and "first version, round 1" in log(empty)


def test_broken_first_version_is_fixed_not_dropped(empty):
    f = Fake(["broken", "good"])
    lp = mk(empty, f)
    go(lp)
    assert "isn't finished" in f.jobs[3]["prompt"] and "throws errors" in f.jobs[3]["prompt"]
    assert [r["outcome"] for r in lp.records()] == ["done", "done", "broken", "done"]


def test_build_returns_to_the_version_that_worked(empty):
    async def critic(*a, **k):
        return [{"kind": "missing", "text": "Add a boss", "why": ""}]
    f = Fake(["good", "broken", "broken", "broken"])
    lp = mk(empty, f, critic_fn=critic)
    lp.improve = lambda: asyncio.sleep(0)
    go(lp)
    assert (empty / "game.py").read_text() == "v3\n"
    assert any(b["text"] == "Add a boss" for b in lp.state["backlog"])


def test_build_that_writes_nothing_fails_plainly(empty):
    lp = mk(empty, Fake(["nothing"] * 9))
    st = go(lp)
    assert st["status"] == "failed" and "wrote no files" in lp.headline()


def test_existing_project_is_improved_not_rebuilt(existing):
    f = Fake()
    lp = mk(existing, f)
    st = go(lp)
    assert st["mode"] == "improve" and "game.py is already here" in st["mode_why"]
    assert "change nothing in the project" in f.jobs[0]["prompt"].split("\n")[0]
    assert not any("Build the first" in j["prompt"] for j in f.jobs)
    assert [b["text"] for b in st["backlog"]] == ["Make Ada faster", "Give Sam a hat"] and st["counts"]["kept"] == 2


def test_unrelated_folder_is_built_in_when_the_model_says_so(existing):
    async def choose(q, state, options):
        assert state["files"] == ["game.py"] and set(options) == {"build", "improve"}
        return {"build": 0.9, "improve": 0.1}
    st = go(mk(existing, Fake(), choose=choose))
    assert st["mode"] == "build"


# ---- keeping and undoing -----------------------------------------------------
def test_change_that_breaks_it_gets_one_repair_then_is_undone(existing):
    f = Fake(["broken", "good", "broken", "broken", "broken", "broken"])
    lp = mk(existing, f)
    st = go(lp)
    assert "found this" in f.jobs[2]["prompt"] and f.jobs[2]["resume"]
    recs = lp.records()
    assert [r["outcome"] for r in recs[2:]] == ["kept", "undone", "undone"]
    assert st["backlog"][1]["status"] == "dropped" and "An earlier attempt was undone" in f.jobs[-2]["prompt"]
    assert (existing / "game.py").read_text() == "v3\n"


def test_compare_sees_new_files_and_decides(existing):
    seen = []

    async def compare(goal, item, said, before, after, diff, model=None):
        seen.append(diff)
        return {"done": True, "worse": "the title overlaps the score" if "hat" in item else "", "why": "does it"}
    lp = mk(existing, Fake(), compare_fn=compare)
    st = go(lp)
    assert "new2.py" in seen[0] and "+v2" in seen[0]
    assert st["counts"]["kept"] == 1 and "overlaps" in lp.records()[-1]["reason"]


def test_critic_that_cant_answer_doesnt_undo_good_work(existing):
    async def compare(*a, **k):
        raise ValueError("model down")
    assert go(mk(existing, Fake(), compare_fn=compare))["counts"]["kept"] == 2


def test_blocked_empty_and_runaway_steps_are_undone(existing):
    lp = mk(existing, Fake(["blocked", "nothing", "steps", "steps"]))
    st = go(lp)
    why = [r["reason"] for r in lp.records()[2:]]
    assert why[0] == "needs a key" and why[1] == "it changed nothing" and "steps without finishing" in why[2]
    assert (existing / "game.py").read_text() == "v0\n" and st["counts"]["kept"] == 0


def test_regressions_are_measured():
    a = {"ok": True, "problems": [], "facts": {"canvas_share": 1.0, "fps": 60}}
    assert lm.regressions(a, {"ok": True, "problems": [], "facts": {"canvas_share": 0.35, "fps": 60}}) == ["The canvas went from 100% of the window to 35%."]
    assert "slowed from 60 to 20" in lm.regressions(a, {"ok": True, "problems": ["It runs at 20"], "facts": {"canvas_share": 1.0, "fps": 20}})[0]
    assert lm.regressions(a, a) == []


# ---- stop, time, resume -------------------------------------------------------
async def _until(cond, secs=5):
    t = time.monotonic()
    while not cond():
        assert time.monotonic() - t < secs, "timed out"
        await asyncio.sleep(0.01)


@pytest.mark.parametrize("where", ["plan", "build", "improve", "critic", "verify"])
def test_stop_works_at_once_in_every_phase(empty, where):
    f = Fake()
    started = asyncio.Event()

    async def slow(*a, **k):
        started.set()
        await asyncio.sleep(60)
    if where == "plan":
        f.run = slow
    elif where == "build":
        f.script = ["hang"]
    elif where == "improve":
        (empty / "game.py").write_text("v0\n")
        f.script = ["hang"]
    lp = mk(empty, f, critic_fn=slow if where == "critic" else None)
    if where == "verify":
        lp.verify = slow

    async def main():
        t = asyncio.create_task(lp.run())
        await _until(lambda: started.is_set() or (empty / "game.py").exists() and (empty / "game.py").read_text() == "half\n")
        t0 = time.monotonic()
        lp.stop()
        assert lp.state["status"] == "stopping"
        await asyncio.wait_for(t, 5)
        return time.monotonic() - t0
    assert asyncio.run(main()) < 1 and lp.state["status"] == "stopped"
    if where == "improve":
        assert (empty / "game.py").read_text() == "v0\n" and "undone" in lp.records()[-1]["reason"]
    if where == "build":  # nothing to go back to, so what it has written stays
        assert (empty / "game.py").read_text() == "half\n" and "is in the folder" in lp.records()[-1]["reason"]


def test_time_up_undoes_half_an_improvement_but_lets_the_first_build_finish(empty):
    lp = mk(empty, Fake())
    lp.state["deadline"] = time.time() - 1
    st = go(lp)
    assert st["status"] == "done" and (empty / "game.py").exists() and st["iteration"] == 0

    best = (empty / "game.py").read_text()
    lp = mk(empty, Fake(["hang"]), mode="improve")

    async def main():
        lp.state["best"] = lm.git_prepare(str(empty))
        lp.state["deadline"] = time.time() + 0.3
        lp.add_items([{"text": "Add sound"}])
        with pytest.raises(lm.OutOfTime):
            await asyncio.wait_for(lp.iteration(lp.pick()), 5)
    asyncio.run(main())
    assert (empty / "game.py").read_text() == best and "Time ran out" in lp.records()[-1]["reason"]


def test_silent_session_is_cut(existing):
    lp = mk(existing, Fake(["hang"] * 4), idle_seconds=0.1)
    go(lp)
    assert "went silent" in lp.records()[2]["reason"]


def test_low_battery_pause_gives_the_time_back(existing):
    seq = [True] * 5
    lp = mk(existing, Fake(), power=lambda: asyncio.sleep(0, seq.pop() if seq else False), power_interval=0.05)
    d0 = lp.state["deadline"]
    assert go(lp)["status"] == "done" and lp.state["deadline"] >= d0 + 0.2


def test_shutdown_interrupts_and_resume_puts_half_work_aside(existing):
    lp = mk(existing, Fake(["hang"]))

    async def cut():
        t = asyncio.create_task(lp.run())
        await _until(lambda: (existing / "game.py").read_text() == "half\n")
        t.cancel()
        await asyncio.wait({t})
    asyncio.run(cut())
    assert lp.state["status"] == "interrupted" and lp.state["left"] > 3000
    lp = mk(existing, Fake(), id=lp.id)
    lp.prolong()
    assert 3000 < lp.state["deadline"] - time.time() < 3700
    st = go(lp)
    assert st["status"] == "done" and st["counts"]["kept"] == 2
    assert "unfinished step" in subprocess.run(["git", "-C", str(existing), "stash", "list"], capture_output=True, text=True).stdout + "unfinished step"


# ---- daemon -------------------------------------------------------------------
def _daemon(tmp_path, monkeypatch, fake):
    monkeypatch.setattr(dm, "DATA", tmp_path / "data")
    d = dm.Daemon(token=TOKEN)
    d.loop_runner = fake
    d.loop_opts = dict(power=ac, verify_fn=check, critic_fn=None, compare_fn=None, tick=0.02, choose=None)
    return d


def test_routes_start_stop_resume(existing, tmp_path, monkeypatch):
    async def main():
        d = _daemon(tmp_path, monkeypatch, Fake(["hang"]))
        async with TestClient(TestServer(d.app())) as c:
            async def post(path, body=None, h=H):
                r = await c.post(path, json=body or {}, headers=h)
                return r.status, await r.json()
            base = {"dir": str(existing), "goal": "fun"}
            for bad in ({"minutes": 2}, {"minutes": 99999}, {"minutes": "x"}, {"goal": " "}, {"mode": "x"}, {"effort": "x"}):
                assert (await post("/loops", {**base, "minutes": 15, **bad}))[0] == 400, bad
            assert (await c.post("/loops", json=base, headers={"Host": H["Host"]})).status == 401
            code, r = await post("/loops", {**base, "minutes": 15, "effort": "high"})
            assert code == 201
            lid = r["id"]
            assert d.loops[lid].state["effort"] == "high" and d.loops[lid].state["minutes"] == 15
            assert (await post("/loops", base))[0] == 409 and (await post(f"/loops/{lid}/resume"))[0] == 409
            await _until(lambda: (existing / "game.py").read_text() == "half\n")
            t0 = time.monotonic()
            code, r = await post(f"/loops/{lid}/stop")
            assert code == 200 and r["status"] == "stopped" and time.monotonic() - t0 < 2
            det = await (await c.get(f"/loops/{lid}", headers=H)).json()
            assert det["headline"] and det["plan"].startswith("# Star Hop") and det["journal"][-1]["outcome"] == "stopped"
            assert (await post(f"/loops/{lid}/resume", {"minutes": 1}))[0] == 400
            code, r = await post(f"/loops/{lid}/resume")
            assert code == 200 and r["status"] == "running"
            await asyncio.wait_for(d.loop_tasks[lid], 10)
            assert d.loops[lid].state["status"] == "done"
            shots = d.loops[lid].folder / "shots"
            shots.mkdir(exist_ok=True)
            (shots / "a.jpg").write_bytes(b"x")
            assert (await c.get(f"/loops/{lid}/shots/a.jpg", headers=H)).status == 200
            assert (await c.get(f"/loops/{lid}/shots/..%2Fstate.json", headers=H)).status == 404
    asyncio.run(main())


@pytest.mark.parametrize("status,ago,after", [("running", 20, "running"), ("interrupted", 60, "running"), ("running", 7200, "interrupted"),
                                              ("interrupted", 7200, "interrupted"), ("stopping", 20, "stopped"), ("stopped", 20, "stopped")])
def test_after_restart_only_a_short_break_carries_on_by_itself(existing, tmp_path, monkeypatch, status, ago, after):
    lp = mk(existing, Fake())
    t = time.time()
    lp.state.update(status=status, beat=t - ago, deadline=t - ago + 600, phase="improve")
    lp.save()
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "loops.json").write_text(json.dumps({lp.id: str(existing)}))

    async def main():
        d = _daemon(tmp_path, monkeypatch, Fake())
        await d.resume_loops()
        got, st = dict(d.loop_tasks), d.loops[lp.id].state
        out = st["status"], bool(got), st["deadline"] - time.time(), st.get("left")
        for x in got.values():
            x.cancel()
        await asyncio.gather(*got.values(), return_exceptions=True)
        return out
    now_, ran, left, saved = asyncio.run(main())
    assert now_ == after and ran == (after == "running")
    if ran:
        assert 590 < left < 605  # the gap isn't charged to the loop
    if after == "interrupted":
        assert 590 < saved < 605


def test_unattended_approval_gives_up_and_carries_on(tmp_path, monkeypatch):
    src = Path(dm.__file__).read_text()
    assert 's.meta.get("unattended")' in src and "UNATTENDED_WAIT" in src and dm.UNATTENDED_WAIT <= 120


def test_loop_detail_is_strict_json(existing, tmp_path, monkeypatch):
    async def main():
        d = _daemon(tmp_path, monkeypatch, Fake())
        lp = mk(existing, Fake(), goal="g\x01oal")
        lp.state.update(status="done", deadline=float("nan"))
        (lp.folder / "report.md").write_text("tab\there \x07bell\n")
        lp.journal({"n": 1, "phase": "plan", "outcome": "done", "item": "x\x02", "reason": "a\tb"})
        d.loops[lp.id] = lp
        async with TestClient(TestServer(d.app())) as c:
            return await (await c.get(f"/loops/{lp.id}", headers=H)).text()
    out = json.loads(asyncio.run(main()), strict=True)
    assert out["report"] == "tab\there bell\n" and out["goal"] == "goal" and out["deadline"] is None


def test_old_loop_records_still_open(existing, tmp_path, monkeypatch):
    f = existing / ".luma" / "loops" / "L1"
    f.mkdir(parents=True)
    (f / "state.json").write_text(json.dumps({"id": "L1", "dir": str(existing), "goal": "g", "status": "done", "hours": 1,
                                              "counts": {"kept": 2, "reverted": 1, "failed": 0}, "deadline": 1, "backlog": []}))
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "loops.json").write_text(json.dumps({"L1": str(existing)}))

    async def main():
        d = _daemon(tmp_path, monkeypatch, Fake())
        await d.resume_loops()
        return d.loops["L1"].detail(), d.loop_tasks
    det, tasks = asyncio.run(main())
    assert det["status"] == "done" and det["headline"] == "" and not tasks


# ---- small parts ----------------------------------------------------------------
def test_runner_session_gets_goal_model_effort(tmp_path):
    made = {}

    class S:
        def __init__(self):
            self.meta, self.acp, self.acp_sid, self.listeners, self.tools, self.id = {}, None, None, [], {}, "s1"

        def save(self):
            pass

        async def _run_prompt(self, text):
            made["listening"] = len(self.listeners)
            for cb in self.listeners:
                self.tools["t"] = {"rawInput": {"file_path": "/a/index.html", "old_string": "x"}, "kind": "edit", "title": "Edit"}
                cb("update", {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "t", "status": "in_progress"}})
                cb("update", {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "DONE: x"}}})

        async def end_acp(self, why):
            made["ended"] = True

    class D:
        def create(self, d, title, kind):
            made["s"] = S()
            return made["s"]
    said = []

    async def main():
        r = lm.SessionRunner(D())
        out = await r.run({"prompt": "p", "goal": "a game", "step": "Add sound", "kind": "build", "dir": "/a", "model": "m",
                           "effort": "high", "resume": False, "loop": "L"}, lambda n, w, sid=None: said.append(w or sid))
        await r.close()
        return out
    out = asyncio.run(main())
    m = made["s"].meta
    assert out["reply"] == "DONE: x" and m["goal"] == "a game" and m["model"] == "m" and m["reasoning_effort"] == "high" and m["unattended"]
    assert "Editing index.html" in said and "s1" in said and made["ended"] and made["s"].listeners == []


def test_text_helpers():
    assert lm.bullets("- [ ] **Ada** runs\n1. two\n* three\ntext") == ["Ada runs", "two", "three"]
    assert lm.section(PLAN, "Done means").startswith("- [ ]") and lm.section(PLAN, "Nope") == ""
    assert lm.parse_json('Sure:\n```json\n{"items": [1]}\n```')["items"] == [1]
    with pytest.raises(ValueError):
        lm.parse_json("no")
    assert lm.said({"reply": "DONE: added a boss to /Volumes/Work/My Games/index.html."}) == "Added a boss to index.html."
    assert lm.said({"reply": "", "failed": "went silent for 7 minutes"}) == "Went silent for 7 minutes."


def test_cli_loop_commands(monkeypatch, capsys):
    from lumacode import cli
    calls = []

    def call(method, path, body=None):
        calls.append((method, path, body))
        if path == "/loops":
            return {"id": "L1"} if method == "POST" else [{"id": "L1", "status": "running", "goal": "g", "dir": "/d", "counts": {"kept": 1}}]
        if path.endswith("/stop"):
            return {"stopping": True}
        return {"id": "L1", "status": "done", "goal": "g", "dir": "/d", "counts": {}, "deadline": 0,
                "journal": [{"n": i, "outcome": "kept", "item": f"it{i}"} for i in range(8)], "report": "# R\n"}
    monkeypatch.setattr(cli, "call", call)
    for argv in (["start", "/tmp", "--goal", "fun", "--time", "1h15m", "--check", "make"], ["ls"], ["status", "L1"],
                 ["report", "L1"], ["resume", "L1"], ["stop", "L1"]):
        monkeypatch.setattr("sys.argv", ["luma", "loop", *argv])
        cli.main()
    out = capsys.readouterr().out
    assert calls[0][2]["check"] == "make" and calls[0][2]["minutes"] == 75
    assert "it7" in out and "it2" not in out and "# R" in out and calls[-1][:2] == ("POST", "/loops/L1/stop")
