"""Goal and loop in the chat (lumacode/pursue.py), with a fake model and a fake judge."""
import asyncio
import json
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from lumacode import checks, cli, daemon, memory, pursue
from lumacode.config import PORT

TOKEN = "t"
H = {"Host": f"127.0.0.1:{PORT}", "X-Luma-Token": TOKEN}


class Agent:
    """Stands in for Qwen Code: each turn runs the next step, which edits the project and returns the reply."""
    alive = True

    def __init__(self, sess, steps):
        self.s, self.steps, self.sent, self.cancelled = sess, list(steps), [], asyncio.Event()

    async def request(self, method, params):
        self.sent.append(params["prompt"][0]["text"])
        self.cancelled.clear()
        step = self.steps.pop(0) if self.steps else (lambda: "nothing changed")
        r = step()
        if asyncio.iscoroutine(r):
            r = await r
        if self.cancelled.is_set():
            return {"stopReason": "cancelled"}
        self.s.reply = r or ""
        return {"stopReason": "end_turn"}

    async def close(self):
        pass

    async def notify(self, method, params):
        assert method == "session/cancel"
        self.cancelled.set()


class Judge:
    """Says what the next verdict in the list says; the last one repeats."""
    def __init__(self, *verdicts):
        self.v, self.calls = list(verdicts), []

    async def __call__(self, run, items, v, said, model=None):
        self.calls.append({"items": list(items), "said": said})
        r = self.last = self.v.pop(0) if len(self.v) > 1 else self.v[0]
        if isinstance(r, Exception):
            raise r
        return {"unmet": [], "broken": [], "landed": [], **r}


def miss(*n):
    return {"unmet": [{"check": i, "text": f"add part {i}", "why": "not there"} for i in n]}


def idea(t):
    return {"better": [{"text": t, "why": ""}]}


@pytest.fixture
def kit(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "SESSIONS", tmp_path / "sessions")
    monkeypatch.setattr(daemon, "DATA", tmp_path)
    monkeypatch.setattr(memory, "log", lambda *a, **k: None)
    monkeypatch.setattr(pursue, "CRASH_WAIT", 0)
    monkeypatch.setattr(pursue, "awake", lambda s, on: None)

    def make(steps, judge, checks=("part 1", "part 2", "part 3"), works=lambda: True):
        proj = tmp_path / "proj"
        proj.mkdir(exist_ok=True)
        (tmp_path / "sessions" / "s1").mkdir(parents=True, exist_ok=True)
        d = daemon.Daemon(token=TOKEN)
        d.schedule_standby = lambda *a: None
        s = daemon.Session(d, {"id": "s1", "dir": str(proj), "kind": "build", "created": "2020-01-01T00:00:00"})
        d.sessions["s1"] = s

        async def noop(*a, **k):
            return None

        async def look(sess, run, tag):
            ok = works()
            return {"ok": ok, "how": "used", "problems": [] if ok else ["the page is blank"], "facts": {}, "sheet": None,
                    "folder": str(proj), "pictures": [], "code": "x"}

        async def checklist(items, model=None):
            return list(checks)

        async def no_power_trouble():
            return False
        async def ideas(run, items, v, n, model=None):
            return d.run_opts["judge"].last.get("better", [])
        d.run_opts = {"ideas": ideas, "look": look, "judge": judge, "checklist": checklist, "power": no_power_trouble}
        s.ensure_acp = s.wait_mcp = noop
        s.acp, s.acp_sid = Agent(s, steps), "a1"
        return s, proj
    return make


def write(proj, text, reply=""):
    def step():
        (proj / "index.js").write_text(text)
        return reply
    return step


async def settle(s):
    while s.worker and not s.worker.done():
        await asyncio.sleep(0.01)


def go(s, text="Build it", **opts):
    async def run():
        await s.submit(text, None, pursue.options(opts))
        await settle(s)
    asyncio.run(asyncio.wait_for(run(), 20))
    return s.meta["run"]


def events(s, kind):
    return [e for e in map(json.loads, s.events.read_text().splitlines()) if e["type"] == kind]


# ---- switches ------------------------------------------------------------------
def test_options():
    assert pursue.options({"text": "hi"}) is None
    assert pursue.options({"goal": True}) == {"goal": True, "minutes": None}
    assert pursue.options({"loop": True, "minutes": 30}) == {"goal": False, "minutes": 30}
    for bad in ({"loop": True}, {"loop": True, "minutes": 2}, {"loop": True, "minutes": "soon"}, {"minutes": 30}):
        with pytest.raises(ValueError):
            pursue.options(bad)


def test_prompt_endpoint_refuses_a_loop_without_a_time(kit):
    s, _ = kit([], Judge({}))

    async def fn():
        async with TestClient(TestServer(s.d.app())) as c:
            r = await c.post("/sessions/s1/prompt", json={"text": "go", "loop": True}, headers=H)
            return r.status, (await r.json())["error"]
    assert asyncio.run(fn()) == (400, "a loop needs a time")


# ---- a goal ----------------------------------------------------------------------
def test_goal_sends_back_what_is_missing_until_met(kit):
    j = Judge(miss(2, 3), miss(3), {})
    s, proj = kit([], j)
    s.acp.steps = [write(proj, "1"), write(proj, "12"), write(proj, "123")]
    run = go(s, goal=True)
    assert run["status"] == "done" and run["pass"] == 3
    first, second, third = s.acp.sent
    assert "1. part 1" in first and "switched on Goal" in first
    assert "1 of 3 checks are met" in second and "add part 2 (not there)" in second
    assert "add part 3" in third and "add part 2" not in third
    assert [e["text"] for e in events(s, "pass")][0] == "Used it: 1 of 3 checks met."
    assert events(s, "run_end")[-1]["open"] == []


def test_plain_message_stays_one_turn(kit):
    s, proj = kit([], Judge(miss(1)))
    go_plain = s.submit("just this")

    async def run():
        await go_plain
        await settle(s)
    asyncio.run(run())
    assert len(s.acp.sent) == 1 and "run" not in s.meta


def test_goal_stops_after_three_passes_without_progress(kit):
    s, proj = kit([], Judge(miss(1)))
    n = iter(range(99))
    s.acp.steps = [lambda: write(proj, str(next(n)))()] * 9
    run = go(s, goal=True)
    assert run["status"] == "stuck" and len(s.acp.sent) == 4  # one that got somewhere, then three that didn't
    assert events(s, "run_end")[-1]["open"] == ["part 1"]


def test_a_fault_the_builder_disproved_twice_is_dropped(kit):
    s, proj = kit([], Judge(miss(2)))
    s.acp.steps = [write(proj, "1"), lambda: "ALREADY THERE 1: the sound plays, I heard it",
                   lambda: "ALREADY THERE 1: still plays"]
    run = go(s, goal=True)
    assert run["status"] == "done" and len(s.acp.sent) == 3


def test_fault_outside_the_checklist_is_dropped_after_one_look(kit):
    s, proj = kit([], Judge({"broken": [{"text": "the button is dead", "why": "", "check": None}]}))
    s.acp.steps = [write(proj, "1"), lambda: "ALREADY THERE 1: it works when clicked"]
    assert go(s, goal=True)["status"] == "done"
    assert len(s.acp.sent) == 2


def test_check_that_fails_twice_ends_the_run(kit):
    s, proj = kit([], Judge(RuntimeError("no answer")))
    s.acp.steps = [write(proj, "1"), write(proj, "2")]
    run = go(s, goal=True)
    assert run["status"] == "failed" and "no answer" in run["why"]


# ---- a loop ------------------------------------------------------------------------
def test_loop_improves_once_everything_is_there_and_ends_on_time(kit):
    s, proj = kit([], Judge({}, {}))
    s.d.run_opts["judge"] = Judge(idea("add music"), {"landed": [1], **idea("add a menu")}, idea("add a third"))

    def late():
        s.meta["run"]["deadline"] = time.time() + 30
        return write(proj, "3")()
    s.acp.steps = [write(proj, "1"), write(proj, "2"), late]
    run = go(s, loop=True, minutes=30)
    assert "add music" in s.acp.sent[1] and "add a menu" in s.acp.sent[2]
    assert run["status"] == "done" and run["why"] == "Time is up."
    assert run["improved"] == ["add music"] and run["dropped"] == ["add a menu"]


def test_goal_and_loop_stop_when_the_goal_is_met(kit):
    s, proj = kit([write], Judge(idea("more")))
    s.acp.steps = [write(proj, "1")]
    assert go(s, goal=True, loop=True, minutes=30)["status"] == "done"
    assert len(s.acp.sent) == 1


def test_loop_leaves_what_it_cannot_crack_and_moves_on(kit):
    j = Judge(miss(1), miss(1), miss(1), {**miss(1), **idea("add music")}, idea("add music"))
    s, proj = kit([], j)
    n = iter(range(99))

    def end():
        s.meta["run"]["deadline"] = time.time()
        return ""
    s.acp.steps = [lambda: write(proj, str(next(n)))()] * 4 + [end]
    go(s, loop=True, minutes=30)
    assert "add music" in s.acp.sent[4] and "add part 1" not in s.acp.sent[4]


def test_model_hears_about_time_only_near_the_end(kit):
    s, _ = kit([], Judge({}))
    t = time.time()
    s.meta["run"] = {"status": "running", "minutes": 30, "deadline": t + 600}
    assert pursue.card_line(s) == ""
    s.meta["run"]["deadline"] = t + 100
    assert "nearly up" in pursue.card_line(s)


def test_turn_that_runs_past_the_end_is_cut_off_and_checked(kit, monkeypatch):
    monkeypatch.setattr(pursue, "GRACE", 0)
    s, proj = kit([], Judge(miss(1)))

    async def hang():
        s.meta["run"]["deadline"] = time.time() - 1
        clock = asyncio.create_task(pursue.watch_clock(s))
        await s.acp.cancelled.wait()
        await clock
    s.acp.steps = [hang]
    run = go(s, loop=True, minutes=5)
    assert run["status"] == "done" and run["why"] == "Time is up." and len(s.d.run_opts["judge"].calls) == 1


def test_an_unusable_result_gets_extra_time(kit):
    dead = {"usable": False, "broken": [{"text": "the ball never moves", "why": "", "check": None}]}

    def late(text):
        def step():
            s.meta["run"]["deadline"] = time.time()
            return write(proj, text)()
        return step
    s, proj = kit([], Judge(dead, idea("add music")))
    s.acp.steps = [late("1"), write(proj, "2")]
    run = go(s, loop=True, minutes=10)
    assert "Fix only this" in s.acp.sent[1] and "the ball never moves" in s.acp.sent[1]
    assert len(s.acp.sent) == 2 and run["why"] == "Time is up." and run["good"]
    assert 295 < run["deadline"] - time.time() <= 300  # half of ten minutes

    # it stays broken: say so, and keep no copy of it as a working version
    s.d.run_opts["judge"], s.acp.steps = Judge(dead), [late("3"), late("4")]
    run = go(s, "again", loop=True, minutes=10)
    assert len(s.acp.sent) == 4 and "still can't be used: the ball never moves" in run["why"] and not run["good"]


def test_improvements_move_on_to_other_areas():
    run = {"dropped": ["a boss"], "improved": [], "areas": ["feel"]}
    got = [{"text": "more sparks", "area": "feel"}, {"text": "a boss", "area": "variety"}, {"text": "three music tracks", "area": "sound"}]
    assert [x["text"] for x in pursue.fresh_ideas(run, got, 3)] == ["three music tracks"]
    assert [x["text"] for x in pursue.fresh_ideas(run, got[:2], 3)] == ["more sparks"]  # nothing else left


# ---- safe copies -----------------------------------------------------------------
def test_goes_back_to_the_last_version_that_works(kit):
    state = {}
    s, proj = kit([], Judge(miss(1)), works=lambda: (proj / "index.js").read_text() != "broken")
    (proj / "notes.txt").write_text("mine")

    def ruin():
        s.meta["run"]["deadline"] = time.time()
        (proj / "extra.js").write_text("x")
        return write(proj, "broken")()
    s.acp.steps = [write(proj, "good"), ruin]
    run = go(s, loop=True, minutes=30)
    assert (proj / "index.js").read_text() == "good" and not (proj / "extra.js").exists()
    assert (proj / "notes.txt").read_text() == "mine" and not (proj / ".git").exists()
    assert "back at the last version that works" in run["why"] and events(s, "run_end")[-1]["restored"]


def test_copies_leave_the_projects_own_git_alone(kit):
    import subprocess
    s, proj = kit([], Judge({}))
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    (proj / "a.js").write_text("1")
    before = subprocess.run(["git", "status", "--porcelain"], cwd=proj, capture_output=True, text=True).stdout
    sha = pursue.keep_copy(s, "one")
    (proj / "a.js").write_text("2")
    assert pursue.restore(s, sha) and (proj / "a.js").read_text() == "1"
    after = subprocess.run(["git", "status", "--porcelain"], cwd=proj, capture_output=True, text=True).stdout
    assert before == after == "?? a.js\n"


# ---- the user steps in -------------------------------------------------------------
def test_stop_during_a_turn_and_during_the_check(kit):
    s, proj = kit([], Judge(miss(1)))

    async def stopped():
        await s.stop()
        return ""
    s.acp.steps = [stopped]
    assert go(s, loop=True, minutes=30)["status"] == "stopped" and len(s.acp.sent) == 1

    async def slow(*a):
        asyncio.get_running_loop().call_later(0.05, lambda: asyncio.ensure_future(s.stop()))
        await asyncio.sleep(30)
    s.d.run_opts["judge"], s.acp.steps = slow, [write(proj, "1")]
    assert go(s, "again", loop=True, minutes=30)["status"] == "stopped" and len(s.acp.sent) == 2


def test_message_typed_mid_run_reaches_the_model_and_the_check(kit):
    j = Judge(miss(1), {})
    s, proj = kit([], j)

    async def typed():
        await s.submit("also make it blue")
        got = await s.on_request("craft/drainMidTurnQueue", {"sessionId": "a1"})
        assert "also make it blue" in got["messages"][0]
        return write(proj, "1")()
    s.acp.steps = [typed, write(proj, "2")]
    run = go(s, goal=True)
    assert run["status"] == "done" and len(s.acp.sent) == 2
    assert j.calls[0]["items"] == ["Build it", "also make it blue"] and s.meta["latest"] == "also make it blue"


def test_message_typed_during_the_check_is_the_next_pass(kit):
    s, proj = kit([], None)
    calls = []

    async def judge(run, items, v, said, model=None):
        calls.append(items)
        if len(calls) == 1:
            await s.submit("use red")
            return {"unmet": [], "broken": [], "landed": []} | miss(1)
        return {"unmet": [], "broken": [], "landed": []}
    s.d.run_opts["judge"] = judge
    s.acp.steps = [write(proj, "1"), write(proj, "2"), write(proj, "3")]
    run = go(s, goal=True)
    assert run["status"] == "done" and any(t.startswith("use red") for t in s.acp.sent) and calls[-1][-1] == "use red"


def test_message_typed_while_the_last_check_runs_keeps_the_goal_open(kit):
    s, proj = kit([], None)
    calls = []

    async def judge(run, items, v, said, model=None):
        calls.append(list(items))
        if len(calls) == 1:
            await s.submit("use red")
        return {"unmet": [], "broken": [], "landed": []}
    s.d.run_opts["judge"] = judge
    s.acp.steps = [write(proj, "1"), write(proj, "2")]
    run = go(s, goal=True)
    assert run["status"] == "done" and calls == [["Build it"], ["Build it", "use red"]]
    assert len(events(s, "run_end")) == 1


# ---- restarts ------------------------------------------------------------------------
def test_run_carries_on_after_a_short_restart_and_waits_after_a_long_one(kit, tmp_path):
    s, proj = kit([], Judge({}))
    s.events.write_text(json.dumps({"ts": daemon.now(), "type": "user", "text": "Build it"}) + "\n")
    t = time.time()
    base = {"id": "r", "status": "running", "phase": "working", "goal": True, "minutes": 30, "started": t - 60, "since": 0,
            "pass": 2, "checks": [], "asked": 0, "stale": 0, "low": None, "sent": [], "claims": {}, "improved": [],
            "dropped": [], "print": "", "good": None, "last": None, "blind": 0, "why": ""}

    async def back(beat, ts):
        s.meta["run"] = {**base, "beat": beat, "deadline": beat + 600}
        s.events.write_text(json.dumps({"ts": ts, "type": "user", "text": "Build it"}) + "\n"
                            + json.dumps({"ts": daemon.now(), "type": "acp_ended"}) + "\n")
        return await pursue.after_restart(s)
    assert asyncio.run(back(t - 5, daemon.now())) is True
    assert asyncio.run(back(t - 3600, "2020-01-01T00:00:00")) is False
    assert s.meta["run"]["status"] == "interrupted" and 590 <= s.meta["run"]["left"] <= 601

    s.acp, s.acp_sid = None, None  # the old process is gone
    s.meta["acp_sessions"] = [{"id": "old"}]

    async def ensure():
        if not s.acp:
            s.acp, s.acp_sid = Agent(s, [write(proj, "1"), write(proj, "2")]), "a2"
    s.ensure_acp = ensure
    s.d.run_opts["judge"] = Judge(miss(1), {})

    async def resume():
        await pursue.resume(s)
        await s.submit(None, run={"resume": True})
        await settle(s)
        return s.acp
    agent = asyncio.run(resume())
    assert s.meta["run"]["status"] == "done"
    assert "carries on after a restart" in agent.sent[0] and "User: Build it" in agent.sent[0] and "add part 1" in agent.sent[0]


def test_plain_chat_after_a_restart_knows_what_was_asked(kit):
    s, proj = kit([], Judge({}))
    s.events.write_text("".join(json.dumps({"ts": daemon.now(), "type": "user", "text": t}) + "\n"
                                for t in ("one file game", "any framework is fine")))
    agent, s.acp, s.acp_sid = s.acp, None, None
    s.meta.update(goal="one file game", acp_sessions=[{"id": "old"}])

    async def ensure():
        s.acp, s.acp_sid = agent, "a2"
    s.ensure_acp = ensure
    asyncio.run(s._run_prompt("go ahead"))
    assert "User: one file game\n\nUser: any framework is fine" in agent.sent[0] and agent.sent[0].endswith("go ahead")
    assert s.meta["latest"] == "any framework is fine"


def test_crashed_turn_is_tried_again(kit):
    s, proj = kit([], Judge(miss(1), miss(1), {}))

    def crash():
        raise RuntimeError("agent exited")
    s.acp.steps = [write(proj, "1"), crash, write(proj, "2")]
    assert go(s, goal=True)["status"] == "done"
    s.d.run_opts["judge"], s.acp.steps = Judge(miss(1)), [write(proj, "1")] + [crash] * 9
    run = go(s, "more", goal=True)
    assert run["status"] in ("failed", "stuck")


def test_extend_resume_and_restore_endpoints(kit):
    s, proj = kit([], Judge({}))
    t = time.time()

    async def fn():
        async with TestClient(TestServer(s.d.app())) as c:
            async def act(**b):
                r = await c.post("/sessions/s1/run", json=b, headers=H)
                return r.status
            out = [await act(action="resume")]
            s.meta["run"] = {"status": "running", "minutes": 30, "deadline": t + 60, "started": t, "goal": False, "pass": 1,
                             "checks": [], "phase": "working"}
            out += [await act(action="extend", minutes=15), await act(action="extend", minutes=1), await act(action="resume"),
                    await act(action="restore")]
            loops = await (await c.get("/loops", headers=H)).json()
            # the Mac app's Stop, by the id it was given, and an id from before 0.4
            stops = [(await c.post(f"/loops/{i}/stop", headers=H)).status for i in ("run-s1", "1212-0800-aaaa")]
            return out, loops, stops
    out, loops, stops = asyncio.run(fn())
    assert stops == [200, 404]
    assert out == [404, 200, 400, 409, 409]
    assert s.meta["run"]["minutes"] == 45 and s.meta["run"]["deadline"] == t + 60 + 900
    assert loops[0]["id"] == "run-s1" and loops[0]["status"] == "running"


# ---- what the user asked for ------------------------------------------------------------
def test_asks_skip_go_aheads_and_long_histories_keep_the_newest(kit):
    s, _ = kit([], Judge({}))
    s.events.write_text("".join(json.dumps({"ts": "t", "type": "user", "text": t}) + "\n"
                                for t in ("make a game", "go ahead", "make it blue")))
    assert pursue.asks(s) == ["make a game", "make it blue"]
    t = pursue.asks_text(["a" * 9000, "the newest ask"], 1000)
    assert t.endswith("2. the newest ask") and len(t) < 1100


# ---- small parts ------------------------------------------------------------------------
def test_regressions_are_measured():
    a = {"ok": True, "problems": [], "facts": {"canvas_share": 1.0, "fps": 60}}
    assert checks.regressions(a, {"ok": True, "problems": [], "facts": {"canvas_share": 0.35, "fps": 60}}) == ["The canvas went from 100% of the window to 35%."]
    assert "slowed from 60 to 20" in checks.regressions(a, {"ok": True, "problems": ["It runs at 20"], "facts": {"canvas_share": 1.0, "fps": 20}})[0]
    assert checks.regressions(a, a) == []


def test_json_is_found_in_prose():
    assert checks.parse_json('Sure:\n```json\n{"items": [1]}\n```')["items"] == [1]
    with pytest.raises(ValueError):
        checks.parse_json("no")


def test_a_loop_does_not_wait_forever_for_an_approval(kit, tmp_path, monkeypatch):
    s, _ = kit([], Judge({}))
    monkeypatch.setattr(daemon, "APPROVALS", tmp_path / "approvals.jsonl")
    monkeypatch.setattr(daemon, "AUDIT", tmp_path / "audit.log")
    monkeypatch.setattr(daemon.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(daemon, "RUN_WAIT", 0.1)
    s.d.policy["judge"]["url"] = "http://127.0.0.1:9/v1/judgments"  # nothing listens, so it goes to the user
    s.d.policy["reviewer"] = {"enabled": False}
    s.meta["run"] = {"status": "running", "checks": []}
    params = {"toolCall": {"kind": "execute", "_meta": {"toolName": "run_shell_command"}, "rawInput": {"command": "npm install left-pad"}},
              "options": [{"optionId": "proceed_once", "kind": "allow_once"}, {"optionId": "cancel", "kind": "reject_once"}]}
    res = asyncio.run(asyncio.wait_for(s.d.gateway(s, params), 20))
    assert res["outcome"].get("optionId") != "proceed_once"
    # it carries on without an answer, but the question stays open: a late yes reaches the chat and covers that one action
    (aid, a), = daemon.approvals_state().items()
    assert a["status"] == "pending"
    said = []

    async def submit(text):
        said.append(text)
    monkeypatch.setattr(s, "submit", submit)

    async def late():
        s.d.resolve_approval(aid, "approve")
        await asyncio.sleep(0)
        first = await s.d.gateway(s, params)
        return first, await s.d.gateway(s, params)
    first, again = asyncio.run(asyncio.wait_for(late(), 20))
    assert "npm install left-pad" in said[0] and first["outcome"]["optionId"] == "proceed_once" and again["outcome"]["optionId"] != "proceed_once"


def test_cli_loop_commands(tmp_path, monkeypatch, capsys):
    calls, here = [], []
    run = {"status": "running", "pass": 2, "deadline": time.time() + 600, "why": "",
           "checks": [{"text": "It has a score", "met": True}, {"text": "It has sound", "met": False}]}
    chat = {"id": "s1", "dir": "/d", "title": "", "goal": "a game", "run": run}

    def call(method, path, body=None):
        calls.append((method, path, body))
        if path == "/loops":
            return here
        if path == "/sessions":
            return {"id": "s1"} if method == "POST" else [chat, {**chat, "id": "s2", "run": None}]
        return {"status": "stopped"} if path.endswith("/stop") else chat
    monkeypatch.setattr(cli, "call", call)

    def luma(*argv):
        calls.clear()
        monkeypatch.setattr("sys.argv", ["luma", "loop", *argv])
        cli.main()
        return capsys.readouterr().out
    assert luma("start", str(tmp_path), "--goal", "fun", "--time", "1h15m", "--check", "make") == "s1\n"
    assert calls[-1] == ("POST", "/sessions/s1/prompt", {"text": "fun", "loop": True, "minutes": 75, "check": "make"})
    luma("start", str(tmp_path), "--goal", "fun")
    assert calls[-1][2]["minutes"] == 30
    # a loop that can't start leaves no empty chat behind
    here.append({"dir": str(tmp_path)})
    for argv in (["--time", "2m"], []):
        with pytest.raises(SystemExit):
            luma("start", str(tmp_path), "--goal", "fun", *argv)
        assert not any(c[0] == "POST" for c in calls)
    out = luma("ls")
    assert "s1  running, pass 2, 1 of 2 checks, 10 min left" in out and "s2" not in out
    out = luma("status", "s1")
    assert "[x] It has a score" in out and "[ ] It has sound" in out
    luma("resume", "s1")
    assert calls == [("POST", "/sessions/s1/run", {"action": "resume"})]
    assert luma("stop", "s1") == "stopped\n" and calls == [("POST", "/loops/s1/stop", None)]
