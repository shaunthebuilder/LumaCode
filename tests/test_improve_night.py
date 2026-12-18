"""Whole nights with a made-up model on a small repository: what's kept, asked and dropped, and what a person's answer does."""
import asyncio
import json
import re
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from lumacode import checks, config, crafts, daemon as dm, mcp_http, models
from lumacode.improve import api, live, store, trial, when, work

PLAN = {"already_there": "", "files": ["scripts/count.py"], "change": "count() skips empty rows.", "proof": "test", "test": "tests/test_count.py", "ask_owner": "", "if_yes": ""}


def git(d, *a):
    return subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True, text=True).stdout.strip()


class Chat:
    """A chat whose model does what the test says: a list of replies, each a text or a function of the folder that returns one."""

    def __init__(self, d, sid, folder, title, script):
        self.d, self.id, self.meta, self.script, self.heard = d, sid, {"dir": folder, "title": title}, script, []
        self.dir = Path(d.home) / sid
        self.dir.mkdir(parents=True)
        self.events, self.busy, self.worker, self.reply, self.stopped = self.dir / "events.jsonl", False, None, "", False
        self.save()

    def save(self):
        (self.dir / "meta.json").write_text(json.dumps(self.meta))

    async def submit(self, text):
        self.heard.append(text)

        async def turn():
            self.busy = True
            try:
                step = self.script.pop(0)
                r = step(Path(self.meta["dir"])) if callable(step) else step
                self.reply = await r if asyncio.iscoroutine(r) else r
            finally:
                self.busy = False
        self.worker = asyncio.create_task(turn())

    async def stop(self):
        self.stopped = True
        self.worker.cancel()


class Home:
    """As much of the daemon as the night needs."""

    def __init__(self, home):
        self.home, self.sessions, self.scripts, self.standby = home, {}, [], 0

    def create(self, folder, title=""):
        s = Chat(self, f"c{len(self.sessions)}", folder, title, self.scripts.pop(0))
        self.sessions[s.id] = s
        return s

    def schedule_standby(self, after=None):
        self.standby += 1

    def keep_awake(self):
        self.kept = getattr(self, "kept", 0) + 1


@pytest.fixture
def me(tmp_path, monkeypatch):
    """An engine on a small repository, with one idea, at night."""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "scripts" / "count.py").write_text("def count(rows):\n    return len(rows)\n")
    (repo / "tests" / "test_count.py").write_text("def test_count():\n    assert True\n")
    git(repo, "init", "-q", "-b", "main")
    for k, v in (("user.name", "T"), ("user.email", "t@example.com")):
        git(repo, "config", k, v)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "first")

    async def tests(code, files=None):
        return {"failed": [], "passed": 1, "broken": "", "tails": {}, "seconds": 0}

    async def flips(base, code, files):
        return ["tests.test_count::test_empty"] if files else []
    monkeypatch.setattr(trial, "tests", tests)
    monkeypatch.setattr(trial, "flips", flips)
    monkeypatch.setattr(trial, "affected", lambda code, files: [])
    async def nobody(*a, **k):
        return "no advice"
    monkeypatch.setattr(checks, "ask", nobody)
    monkeypatch.setattr(live, "LANDING", tmp_path / "landing.json")
    monkeypatch.setattr(work.signals, "real_use", lambda: {})
    monkeypatch.setattr(work.signals, "told", lambda *a: "")
    monkeypatch.setattr(work, "START_LEFT", 0)
    monkeypatch.setattr(when, "minutes_left", lambda now=None: 300)
    held = when.held_back
    monkeypatch.setattr(when, "held_back", lambda started, chat_busy, mode="nights": "a chat" if chat_busy else "")
    monkeypatch.setattr(when, "plugged_in", lambda: True)
    monkeypatch.setattr(when.Awake, "keep", lambda self, on: None)
    monkeypatch.setattr(store.Book, "set_up", lambda self: ((self.root / "learned").mkdir(parents=True, exist_ok=True), self.shots.mkdir(parents=True, exist_ok=True), self.save()))
    m = work.Improver(Home(tmp_path / "chats"), tmp_path / "project", repo)
    m.book.set_up()
    m.held = held
    m.book.d.update(mode="nights", studied={a: time.time() for a in store.areas()})
    m.idea = m.book.add_idea("Count skips empty rows", "fixes", "Reports were off by one.", "count() skips empty rows.")
    return m


def change(d):
    (d / "scripts" / "count.py").write_text("def count(rows):\n    return sum(1 for r in rows if r)\n")
    (d / "tests" / "test_count.py").write_text("from scripts.count import count\n\n\ndef test_count():\n    assert True\n\n\ndef test_empty():\n    assert count(['a', '']) == 1\n")
    return "Empty rows aren't counted any more."


def one(me):
    """One attempt, as the night would do it."""
    async def go():
        me.book.d["tonight"] = {"started": time.time(), "tried": 0, "landed": 0, "asked": 0, "dropped": 0, "lines": []}
        await me.prepare()
        if await me.approved():
            return
        a = me.book.d["attempt"] or me.begin(me.book.open_ideas()[0])
        await me.attempt(a)
    asyncio.run(go())


def plan(**kw):
    return json.dumps({**PLAN, **kw})


def test_a_proven_change_goes_live_as_one_commit_and_can_be_undone(me):
    me.d.scripts = [[plan(), change]]
    one(me)
    c = me.book.d["changes"][0]
    assert c["state"] == "live" and me.idea["status"] == "live" and me.book.d["attempt"] is None
    assert "if r" in (me.repo / "scripts" / "count.py").read_text()
    said = git(me.repo, "log", "-1", "--format=%an|%s|%b")
    assert said.startswith("LumaCode|self: count skips empty rows") and f"Self-Improvement: {me.idea['id']}" in said
    assert all(s.meta["self"] for s in me.d.sessions.values())
    asyncio.run(me.undo(c))
    assert "len(rows)" in (me.repo / "scripts" / "count.py").read_text() and c["state"] == "undone" and me.idea["status"] == "undone"
    assert git(me.repo, "rev-list", "--count", "HEAD") == "3"  # nothing is rewritten: first, the change, its undo
    with pytest.raises(live.CantNow):
        asyncio.run(me.undo(c))


def test_what_the_owner_typed_stays_out_of_the_commit(me):
    me.idea.update(source="you", title="Count Maya's invoices without empty rows")
    me.d.scripts = [[plan(), change]]
    one(me)
    said = git(me.repo, "log", "-1", "--format=%s%b")
    assert "Maya" not in said and "owner asked for" in said and me.book.d["changes"][0]["title"].startswith("Count Maya")


def test_a_plan_for_a_protected_file_says_it_comes_back_before_it_goes_live(me):
    me.d.scripts = [[plan(files=["policy.toml"])]]
    one(me)
    q = me.book.d["questions"][0]
    assert "safety rules" in q["text"] and "comes back to you before it goes live" in q["yes"]


def test_a_controversial_plan_becomes_a_question_and_the_yes_is_built(me):
    me.d.scripts = [[plan(ask_owner="Should blank rows be dropped for good?")], [plan(ask_owner="Should blank rows be dropped for good?"), change]]
    one(me)
    q = me.book.d["questions"][0]
    assert not q["made"] and "blank rows" in q["text"] and me.idea["status"] == "waiting"
    assert git(me.repo, "rev-list", "--count", "HEAD") == "1"
    asyncio.run(me.answer(q, True, "Yes, but keep the header."))
    assert not me.book.d["questions"] and me.idea["next"]
    one(me)
    assert me.book.d["changes"][0]["state"] == "live"
    assert "keep the header" in me.d.sessions["c1"].heard[1]


def test_a_no_is_remembered_as_taste(me):
    me.d.scripts = [[plan(ask_owner="Drop blank rows?")]]
    one(me)
    asyncio.run(me.answer(me.book.d["questions"][0], False, "I count them on purpose."))
    assert me.idea["status"] == "declined" and "on purpose" in me.book.taste()[0]
    assert me.book.add_idea("Count skips the empty rows", "fixes") is None  # not suggested again


def test_a_finished_change_that_takes_something_away_waits_for_a_yes(me):
    def removes(d):
        (d / "tests" / "test_count.py").unlink()
        (d / "tests" / "test_rows.py").write_text("def test_empty():\n    assert True\n")
        (d / "scripts" / "count.py").write_text("def count(rows):\n    return sum(1 for r in rows if r)\n")
        return "Done."
    me.d.scripts = [[plan(), removes]]
    one(me)
    q, c = me.book.d["questions"][0], me.book.d["changes"][0]
    assert q["made"] and c["state"] == "waiting" and "len(rows)" in (me.repo / "scripts" / "count.py").read_text()

    async def yes():
        await me.answer(q, True, "")
        await me.landing
    asyncio.run(yes())
    assert c["state"] == "live" and "if r" in (me.repo / "scripts" / "count.py").read_text()


def test_a_yes_after_lumacode_moved_on_is_tested_again_first(me):
    def removes(d):
        (d / "tests" / "test_count.py").unlink()
        change(d) and (d / "tests" / "test_count.py").rename(d / "tests" / "test_rows.py")
        return "Done."
    me.d.scripts = [[plan(), removes]]
    one(me)
    (me.repo / "other.txt").write_text("the owner's own work\n")
    git(me.repo, "add", "-A")
    git(me.repo, "commit", "-q", "-m", "mine")

    async def yes():
        await me.answer(me.book.d["questions"][0], True, "")
        await me.landing
    asyncio.run(yes())
    c = me.book.d["changes"][0]
    assert c["state"] == "waiting"  # by day nothing is tested, so it waits for the night
    one(me)
    assert c["state"] == "live" and (me.repo / "other.txt").exists() and git(me.repo, "rev-list", "--count", "HEAD") == "3"


def test_failing_checks_go_back_three_times_then_the_idea_waits_for_another_night(me, monkeypatch):
    async def tests(code, files=None):
        bad = code == me.book.work
        return {"failed": ["tests.test_count::test_count"] if bad else [], "passed": 0, "broken": "", "tails": {"tests.test_count::test_count": "assert 1 == 2"}, "seconds": 0}
    monkeypatch.setattr(trial, "tests", tests)
    me.d.scripts = [[plan(), change, "fixed", "fixed", "fixed"]]
    one(me)
    heard = me.d.sessions["c0"].heard
    assert len(heard) == 5 and "assert 1 == 2" in heard[2] and "round 1 of 3" in heard[2]
    assert me.idea["status"] == "open" and me.idea["tries"] == 1 and git(me.repo, "rev-list", "--count", "HEAD") == "1"


def test_tests_that_fail_without_the_change_too_are_not_held_against_it(me, monkeypatch):
    async def tests(code, files=None):
        return {"failed": ["tests.test_old::test_chrome"], "passed": 5, "broken": "", "tails": {}, "seconds": 0}
    monkeypatch.setattr(trial, "tests", tests)
    me.d.scripts = [[plan(), change]]
    one(me)
    assert me.book.d["changes"][0]["state"] == "live"


def test_it_steps_aside_and_carries_on_where_it_was(me):
    async def slow(d):
        change(d)
        await asyncio.sleep(60)

    async def go():
        me.d.scripts = [[plan(), slow, "Finished it."]]
        await me.tick()
        for _ in range(200):
            await asyncio.sleep(0.02)
            if me.d.sessions and len(me.d.sessions["c0"].heard) == 2:
                break
        assert me.state()["state"] == "working" and me.now()["stage"] == "Building"
        mine = Chat(me.d, "yours", "/tmp", "Yours", [])
        mine.busy, me.d.sessions["yours"] = True, mine
        t0 = time.monotonic()
        await me.tick()
        assert not me.working and time.monotonic() - t0 < 2 and me.d.sessions["c0"].stopped and me.d.standby
        assert me.state()["state"] == "paused" and me.book.d["attempt"]["stage"] == "build"
        mine.busy = False
        me.left = lambda: 300 if not me.book.d["changes"] else 0
        await me.tick()
        await me.job
        assert "carry on" in me.d.sessions["c0"].heard[2]
        assert me.book.d["changes"][0]["state"] == "live"
    asyncio.run(go())


def test_an_attempt_survives_the_owners_own_commit(me):
    async def go():
        await me.prepare()
        a = me.begin(me.idea)
        a.update(stage="prove", plan=PLAN)
        change(me.book.work)
        (me.repo / "other.txt").write_text("mine\n")
        git(me.repo, "add", "-A")
        git(me.repo, "commit", "-q", "-m", "mine")
        await me.prepare()
        a = me.book.d["attempt"]
        assert a["stage"] == "check" and a["base"] == git(me.repo, "rev-parse", "HEAD")
        assert (me.book.work / "other.txt").exists() and "if r" in (me.book.work / "scripts" / "count.py").read_text()
    asyncio.run(go())


def test_an_outage_of_the_model_costs_no_idea(me, monkeypatch):
    up = [False, False, True, True, True]

    async def answers(m):
        return up.pop(0)

    async def fails(d):
        raise RuntimeError("no answer")

    async def soon(s):
        pass
    monkeypatch.setattr(models, "answers", answers)
    monkeypatch.setattr(work.asyncio, "sleep", soon)
    monkeypatch.setattr(me, "attempt", lambda a: fails(None))
    asyncio.run(me.night())
    t = me.book.d["tonight"]
    assert t["finished"] and t["lines"][:2] == ["The model server didn't answer."] * 2 and "three errors" in t["lines"][-1]
    assert me.idea["tries"] == 1 and me.idea["status"] == "open"  # only the failure while the model was up counts


def test_the_report_of_a_night(me):
    me.d.scripts = [[plan(already_there="scripts/count.py, count()")]]
    one(me)
    me.end_night()
    assert me.book.d["nights"][0]["line"] == "Nothing went live, 1 tried and not kept." and me.book.d["tonight"] is None
    assert "already there" in (me.book.root / "JOURNAL.md").read_text()


# ---- better or not ------------------------------------------------------------------------------
def compared(me, monkeypatch, votes, lost=0):
    async def one_run(a, task, n, side, **kw):
        return {"task_text": "x", "text": side, "checks": [{"ok": side == "before" or n >= lost}]}

    async def which(*a, **k):
        return votes.pop(0), "It's clearer."

    async def picture(r):
        return None
    me.one_run, me.which = one_run, which
    monkeypatch.setattr(work, "picture", picture)
    a = {"area": "output", "files": ["prompts/task.md"], "idea": "x"}
    asyncio.run(me.by_work(a, {}))
    return a["proof"]


def test_real_work_has_to_be_better_several_times(me, monkeypatch):
    assert "ahead by 4 after 4" in compared(me, monkeypatch, [1, 1, 1, 1])
    assert "ahead by 4 after 6" in compared(me, monkeypatch, [1, 0, 1, 0, 1, 1])
    for votes in ([-1], [0] * 8, [1, 0, -1, -1], [1, 1, 0, 0, 0, 0, 0, 0]):
        with pytest.raises(work.Drop):
            compared(me, monkeypatch, list(votes))
    with pytest.raises(work.Drop, match="fail more checks"):
        compared(me, monkeypatch, [1] * 8, lost=2)


def test_time_must_fall_by_more_than_the_usual_spread():
    r = lambda *t: [{"wall_s": x, "read_tokens": 100, "checks_passed": 5} for x in t]
    good = lambda old, new, proof="speed": work.better_by({"before": r(*old), "after": r(*new)}, proof, work.FASTER)
    assert good((100, 104, 98), (80, 85, 82))
    assert not good((100, 104, 98), (96, 95, 97))      # 5%: too little
    assert not good((100, 140, 98), (60, 70, 125))     # one run as slow as before
    assert not good((100, 104, 98), (80, 85, 82), "tokens")


def test_an_answer_that_changes_with_the_order_counts_for_nothing(me, monkeypatch):
    def says(*answers):
        left = list(answers)

        async def ask(prompt, images=(), **k):
            return json.dumps({"why": "w", "better": left.pop(0)})
        monkeypatch.setattr(checks, "ask", ask)
        return asyncio.run(me.which("job", None, None, "old", "new"))[0]
    assert says("second", "first") == 1      # the new one, wherever it stands
    assert says("first", "second") == -1
    assert says("first", "first") == 0       # always the first: no opinion
    assert says("same", "first") == 0


def test_a_setting_is_tried_and_put_in_settings(me, monkeypatch):
    kept = {"models": [{"id": "m", "sampling": {"temperature": 0.7, "top_p": 0.9}}]}
    monkeypatch.setattr(crafts, "load_settings", lambda: json.loads(json.dumps(kept)))
    monkeypatch.setattr(crafts, "save_settings", kept.update)
    monkeypatch.setattr(models, "listed", lambda: kept["models"])
    ran = []

    async def one_run(a, task, n, side, fresh=False, setting=None):
        ran.append((side, setting))
        return {"side": side, "task_text": "", "checks": []}

    async def which(*a):
        return 0, ""

    async def picture(r):
        return None
    me.one_run, me.which = one_run, which
    monkeypatch.setattr(work, "picture", picture)
    monkeypatch.setattr(trial, "measures", lambda rows: {"wall_s": 100 if rows[0]["side"] == "before" else 80, "first_word_s": 1, "read_tokens": 1, "out_tokens": 1, "checks_passed": 5})
    for x in me.book.d["ideas"]:
        x["status"] = "dropped"
    me.book.add_idea("Cooler sampling", "models", setting={"id": "m", "sampling": {"temperature": 0.5}})
    one(me)
    c = me.book.d["changes"][0]
    assert c["state"] == "live" and kept["models"][0]["sampling"] == {"temperature": 0.5, "top_p": 0.9}
    assert ran[0] == ("before", {"id": "m", "sampling": {"temperature": 0.5}})
    asyncio.run(me.undo(c))
    assert kept["models"][0]["sampling"] == {"temperature": 0.7, "top_p": 0.9}


# ---- reading the web -------------------------------------------------------------------------------
def test_lessons_from_pages_it_never_opened_are_thrown_out(me):
    def read(d):
        s = me.d.sessions["c0"]
        s.events.write_text(json.dumps({"type": "tool_call", "update": {"rawInput": {"url": "https://www.example.com/guide/"}, "status": "completed"}}) + "\nnot json\n")
        return json.dumps({"lessons": [{"lesson": "Body text of 16 to 18 px reads best", "here": "Use 17", "source": "https://example.com/guide#type"},
                                       {"lesson": "Made up from memory entirely", "here": "x", "source": "https://nowhere.example/"}],
                           "ideas": [{"title": "Larger body text in pages", "why": "w", "what": "x", "link": "https://example.com/guide", "gain": 4, "sure": 4, "effort": 1},
                                     {"title": "Something from nowhere at all", "why": "w", "what": "x", "link": "https://nowhere.example/a"}]})
    me.d.scripts = [[read]]

    async def go():
        await me.prepare()
        await me.study("design")
    asyncio.run(go())
    assert "16 to 18 px" in me.book.lessons("design") and "Made up" not in me.book.lessons("design")
    assert [x["title"] for x in me.book.open_ideas("design")] == ["Larger body text in pages"]


# ---- the page's routes --------------------------------------------------------------------------------
def test_the_routes(me):
    token = "ab" * 16
    d = dm.Daemon(token=token)
    d.self_work, me.d = me, d
    head = {"Host": f"127.0.0.1:{config.PORT}", "X-Luma-Token": token}

    async def go():
        c = TestClient(TestServer(d.app()))
        await c.start_server()

        async def ask(method, path, body=None, headers=head):
            r = await c.request(method, path, json=body, headers=headers)
            return r.status, await r.json()
        try:
            assert (await ask("GET", "/self", headers={"Host": head["Host"]}))[0] == 401
            s, v = await ask("GET", "/self")
            assert s == 200 and v["on"] and v["ideas"][0]["title"] == "Count skips empty rows" and len(v["areas"]) == 8
            assert (await ask("POST", "/self/ideas", {"text": "short"}))[0] == 409
            assert (await ask("POST", "/self/ideas", {"text": "Make the slides of a deck easier to read from afar"}))[0] == 200
            first = me.book.open_ideas()[0]
            assert first["area"] == "output" and first["next"] and first["source"] == "you"
            assert (await ask("POST", f"/self/ideas/{first['id']}", {"do": "drop"}))[0] == 200 and first["status"] == "declined"
            assert (await ask("POST", "/self/ideas", {"text": "Make the slides of a deck easier to read from afar, please"}))[0] == 200
            assert first["status"] == "open"  # the owner may change their mind
            assert (await ask("POST", "/self/questions/none", {"answer": "yes"}))[0] == 404
            assert (await ask("GET", "/self/shots/..%2F..%2Fstate.json"))[0] == 404
            assert (await ask("GET", "/self/lessons/design"))[1]["name"] == "Design taste"
            assert (await ask("GET", "/self/lessons/nothing"))[0] == 404
            me.left = lambda: 0
            assert (await ask("POST", "/self", {"on": False}))[1]["state"] == "off"
            assert (await ask("GET", "/pulse?since=0"))[1]["parts"]["self"]["on"] is False if "parts" in (await ask("GET", "/pulse?since=0"))[1] else True
        finally:
            await c.close()
    asyncio.run(go())


def test_the_model_stays_in_memory_while_it_measures(me):
    d = dm.Daemon(token="x")
    d.self_work = me

    async def go():
        assert d._all_idle()
        me.job = asyncio.create_task(asyncio.sleep(5))
        assert not d._all_idle()
        me.job.cancel()
    asyncio.run(go())


def test_its_own_chats_get_no_browser_and_no_waiting_for_a_yes(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "audit", lambda r: None)
    monkeypatch.setattr(dm, "SESSIONS", tmp_path)
    d = dm.Daemon(token="x")
    s = d.create(str(tmp_path / "w"))
    s.meta["self"], s.last_request = True, "x"
    opts = [{"kind": "allow_once", "optionId": "yes"}, {"kind": "reject_once", "optionId": "no"}]
    for name, raw in ((f"mcp__{mcp_http.WEB_NAME}__browser_open", {"url": "https://example.com"}), ("run_shell_command", {"command": "git push origin main"})):
        r = asyncio.run(asyncio.wait_for(d.gateway(s, {"toolCall": {"title": name, "kind": "execute", "_meta": {"toolName": name}, "rawInput": raw}, "options": opts}), 10))
        assert r["outcome"]["optionId"] == "no", name
    assert "night" in s.last_deny[1] or "browser" in s.last_deny[1]


# ---- any time, effort, and the keep-awake ---------------------------------------------------------------
def start_slowly(me):
    """Anytime, plugged in, and the model busy on its build step."""
    async def slow(d):
        change(d)
        await asyncio.sleep(60)
    me.book.d["mode"] = "anytime"
    me.d.scripts = [[plan(), slow, "Finished it.\n**For you:** Empty rows aren't counted any more."]]

    async def go():
        await me.tick()
        for _ in range(200):
            await asyncio.sleep(0.02)
            if me.d.sessions and len(me.d.sessions["c0"].heard) == 2:
                break
    return go


def test_unplugging_stops_the_work_and_the_keep_awake_and_plugging_in_carries_on(me, monkeypatch):
    power, kept = {"on": True}, []
    monkeypatch.setattr(when, "held_back", me.held)
    monkeypatch.setattr(when, "minutes_left", lambda now=None: 0)  # noon
    monkeypatch.setattr(when, "away", lambda: 3600.0)
    monkeypatch.setattr(when, "plugged_in", lambda: power["on"])
    monkeypatch.setattr(when.Awake, "keep", lambda self, on: kept.append(on))
    go = start_slowly(me)

    async def run():
        await go()
        assert me.working and kept[-1] is True and me.state()["mode"] == "anytime"
        power["on"], before = False, getattr(me.d, "kept", 0)
        await me.tick()
        assert not me.working and kept[-1] is False and me.d.kept > before and me.d.sessions["c0"].stopped
        assert me.state()["state"] == "paused" and "plugged in" in me.state()["line"] and me.book.d["attempt"]["idea"] == me.idea["id"]
        power["on"] = True
        await me.tick()
        await me.job
        assert "carry on" in me.d.sessions["c0"].heard[2] and me.book.d["changes"][0]["state"] == "live"  # the same attempt, in the same chat
        assert me.book.d["tonight"]["finished"] == "empty" and "Out of ideas" in me.state()["line"] and me.book.d["changes"][0]["about"] == "Empty rows aren't counted any more."
    asyncio.run(run())


def test_switching_off_stops_the_work_and_ends_the_record(me, monkeypatch):
    kept = []
    monkeypatch.setattr(when, "away", lambda: 3600.0)
    monkeypatch.setattr(when.Awake, "keep", lambda self, on: kept.append(on))
    go = start_slowly(me)

    async def run():
        await go()
        assert me.working
        before = getattr(me.d, "kept", 0)
        me.record()["lines"].append("Something happened.")
        await me.switch("off")
        assert not me.working and kept[-1] is False and me.d.kept > before and me.book.d["tonight"] is None and len(me.book.d["nights"]) == 1
        assert me.book.d["attempt"] and me.state()["line"].startswith("Off.") and me.state()["state"] == "off"
        with pytest.raises(ValueError):
            await me.switch("sometimes")
    asyncio.run(run())


def test_nights_to_anytime_starts_by_day(me, monkeypatch):
    monkeypatch.setattr(when, "minutes_left", lambda now=None: 0)

    async def run():
        me.d.scripts = [[lambda d: asyncio.sleep(60)]]
        await me.tick()
        assert not me.working and me.state()["state"] == "waiting"
        await me.switch("anytime")
        assert me.working and me.mode == "anytime" and me.left() == 1440
        me.job.cancel()
    asyncio.run(run())


def test_a_short_run_that_did_nothing_writes_no_night(me):
    me.record()
    me.end_night()
    assert me.book.d["nights"] == [] and me.book.d["tonight"] is None and not (me.book.root / "JOURNAL.md").exists()
    me.record()["lines"].append("Looked for ideas: ux, 1 new.")
    me.end_night()
    assert len(me.book.d["nights"]) == 1 and re.search(r"## \w+ \d+ \w+ \d{4}, from \d+(:\d\d)? [ap]m\n", (me.book.root / "JOURNAL.md").read_text())


def test_a_new_day_gets_a_new_record_in_anytime_only(me):
    old = {"started": time.time() - 3 * 86400, "tried": 1, "landed": 0, "asked": 0, "dropped": 0, "lines": ["Not yet: something."]}
    me.book.d["tonight"] = dict(old)
    me.roll()
    assert me.book.d["tonight"] and len(me.book.d["nights"]) == 0  # nights end by their hours, not by the date
    me.book.d["mode"] = "anytime"
    me.roll()
    assert me.book.d["tonight"] is None and len(me.book.d["nights"]) == 1 and me.record()["started"] > old["started"] + 86400
    me.roll()
    assert len(me.book.d["nights"]) == 1


def test_with_nothing_left_to_do_it_finishes_as_empty(me):
    me.book.d["mode"] = "anytime"
    me.idea["status"] = "dropped"
    asyncio.run(me.night())
    assert me.book.d["tonight"]["finished"] == "empty" and not me.book.d["attempt"]
    asyncio.run(me.tick())
    assert not me.working


def test_the_effort_goes_to_the_chat_and_to_the_judge(me, monkeypatch):
    calls = []

    async def ask(*a, **k):
        calls.append((a, k))
        return "{}"
    monkeypatch.setattr(checks, "ask", ask)
    s = Chat(me.d, "x", "/tmp", "t", ["ok", "ok"])
    asyncio.run(me.say(s, "hi"))
    assert s.meta["reasoning_effort"] == "xhigh"
    asyncio.run(me.judge("p", ("a.png",)))
    assert calls[-1] == (("p", ("a.png",)), {"effort": "xhigh", "max_tokens": 16000, "timeout": 900})
    me.set_effort("default")
    asyncio.run(me.say(s, "hi"))
    assert "reasoning_effort" not in s.meta
    asyncio.run(me.judge("p"))
    assert calls[-1] == (("p", ()), {})
    with pytest.raises(ValueError):
        me.set_effort("max")
    assert me.book.d["effort"] == "default"


def test_the_line_for_you_survives_a_fix_round(me, monkeypatch):
    state = {"fixed": False}

    async def tests(code, files=None):
        bad = code == me.book.work and not state["fixed"]
        return {"failed": ["tests.test_count::test_count"] if bad else [], "passed": 0, "broken": "", "tails": {}, "seconds": 0}
    monkeypatch.setattr(trial, "tests", tests)

    def first(d):
        change(d)
        return "Empty rows are skipped.\n**For you:** Counts no longer include blank rows."

    def fix(d):
        state["fixed"] = True
        return "Fixed the cause of the failure in tests/test_count.py."
    me.d.scripts = [[plan(), first, fix]]
    one(me)
    c = me.book.d["changes"][0]
    assert c["state"] == "live" and c["about"] == "Counts no longer include blank rows." and c["what"].startswith("Empty rows are skipped.")
    assert "Fixed the cause" not in c["what"]


def test_the_page_gets_the_new_data_and_takes_a_mode_and_an_effort(me):
    token = "ab" * 16
    d = dm.Daemon(token=token)
    d.self_work, me.d, me.left = me, d, lambda: 0
    head = {"Host": f"127.0.0.1:{config.PORT}", "X-Luma-Token": token}
    now = time.time()
    me.book.d["spent"] = [[now - 600, "ux", 5], [now - 100, "ux", 5], [now - 3 * 86400, "ux", 7]]
    me.book.d["changes"].append({"id": "k1", "idea": me.idea["id"], "title": "Done", "area": "fixes", "what": "w", "proof": "p", "measures": [], "state": "live", "landed": now - 60, "chat": None, "shots": []})
    me.book.d["questions"].append({"id": "q1", "idea": me.idea["id"], "title": "Asked", "area": "fixes", "text": "t", "why": "w", "yes": "y", "no": "n", "created": now - 30})
    me.record()["lines"].append("Something.")

    async def go():
        c = TestClient(TestServer(d.app()))
        await c.start_server()

        async def call(method, path, body=None):
            r = await c.request(method, path, json=body, headers=head)
            return r.status, await r.json()
        try:
            s, v = await call("GET", "/self")
            assert s == 200 and v["mode"] == "nights" and v["effort"] == "xhigh" and isinstance(v["effort_default"], str) and v["awake"] is False
            assert set(v["gates"]) == {"power", "awake", "busy", "away_min"} and v["gates"]["away_min"] == 10 and v["gates"]["power"] is False
            assert set(v["run"]) == {"started", "tried", "landed", "asked", "dropped"}
            assert all(len(x) == 2 for x in v["plan"]) and v["plan"] and [[round(a), round(b)] for a, b in v["worked"]] == [[round(now - 900), round(now - 100)]] and next(a for a in v["areas"] if a["id"] == "ux")["minutes"] == 17
            assert [(x["kind"], x["title"]) for x in v["log"]] == [("live", "Done"), ("asked", "Asked")]
            assert v["changes"][0]["about"] == me.idea["why"] and all(set(x) == {"t", "kind", "title"} for x in v["log"])
            assert (await call("POST", "/self", {"mode": "anytime"}))[1]["mode"] == "anytime"
            assert (await call("POST", "/self", {"effort": "default"}))[1]["effort"] == "default"
            assert (await call("POST", "/self", {"on": True}))[1]["mode"] == "nights"
            assert (await call("POST", "/self", {"on": False}))[1]["mode"] == "off"
            for bad in ({"mode": "sometimes"}, {"effort": "max"}, {}, {"mode": "anytime", "effort": "max"}):
                assert (await call("POST", "/self", bad))[0] == 409
            assert me.mode == "off" and me.book.d["effort"] == "default"
            me.record()["finished"] = "empty"
            assert (await call("POST", "/self/ideas", {"text": "Make the slides of a deck easier to read from afar"}))[0] == 200
            assert "finished" not in me.record()
        finally:
            await c.close()
    asyncio.run(go())


def test_the_mac_may_sleep_once_there_is_nothing_left_to_do(me, monkeypatch):
    kept = []
    monkeypatch.setattr(when.Awake, "keep", lambda self, on: kept.append(bool(on)))
    me.book.d["mode"] = "anytime"
    me.record()["finished"] = "empty"
    asyncio.run(me.tick())
    assert kept == [False] and not me.working


def test_the_page_shows_the_stretch_it_is_on_now():
    now = time.time()
    d = {"spent": [[now - 7200, "ux", 10], [now - 90000, "ux", 5]]}
    assert [[round(b - a) for a, b in api.worked(d, began)] for began in (0, now - 600)] == [[600], [600, 600]]


def test_a_change_that_only_explains_safety_code_goes_live_without_a_question(me, monkeypatch):
    monkeypatch.setattr(work.guard, "PROTECTED", (*work.guard.PROTECTED, "scripts/count.py"))

    def explains(d):
        (d / "scripts" / "count.py").write_text('def count(rows):\n    """How many rows."""\n    return len(rows)\n')
        (d / "tests" / "test_count.py").write_text("from scripts.count import count\n\n\ndef test_count():\n    assert True\n\n\ndef test_empty():\n    assert count(['a']) == 1\n")
        return "Explained."
    me.d.scripts = [[plan(files=["scripts/other.py"]), explains]]
    one(me)
    c = me.book.d["changes"][0]
    assert me.book.d["questions"] == [] and c["state"] == "live"
    assert c["proof"].endswith("Only descriptions changed in code that keeps LumaCode safe (scripts/count.py).")


GOOD = {"answer": "yes", "sure": "sure", "why": "Only explanations were added.", "risk": "Nothing you'd notice."}


def say(me, monkeypatch, said):
    async def judge(prompt, images=()):
        if isinstance(said, BaseException):
            raise said
        return said if isinstance(said, str) else json.dumps(said)
    monkeypatch.setattr(me, "judge", judge)


def ask_with(me, monkeypatch, said, change=None):
    say(me, monkeypatch, said)
    return me.advise(work.Ask("Keep it?", "Because.", "It stays."), change)


def test_a_question_gets_a_recommendation_with_the_facts(me, monkeypatch):
    c = {"id": "k", "lines": 4, "files": ["a", "b"], "about": "About.", "what": "What.", "asks": []}
    v = asyncio.run(ask_with(me, monkeypatch, GOOD, c))
    assert v["answer"] == "yes" and v["sure"] == "sure" and v["why"] == GOOD["why"]
    assert v["facts"] == ["It's built and passed every check.", "Undo takes it out again.", "It changes 4 lines in 2 files."]
    v = asyncio.run(ask_with(me, monkeypatch, {**GOOD, "answer": "maybe"}))
    assert v is None
    v = asyncio.run(ask_with(me, monkeypatch, {**GOOD, "sure": "certain", "why": "x" * 400}))
    assert v["sure"] == "unsure" and len(v["why"]) == 300 and v["facts"] == ["It isn't built yet; it would be built and tested next."]


def test_a_removal_is_never_said_with_full_certainty(me, monkeypatch):
    c = {"id": "k", "lines": 4, "files": ["a"], "asks": ["it removes tests (test_b)"]}
    v = asyncio.run(ask_with(me, monkeypatch, GOOD, c))
    assert v["sure"] == "fairly sure" and "It removes tests (test_b)." in v["facts"]


@pytest.mark.parametrize("said", ["not json", RuntimeError("down"), {**GOOD, "risk": ""}])
def test_a_question_is_still_asked_without_advice(me, monkeypatch, said):
    say(me, monkeypatch, said)
    asyncio.run(me.ask({"chat": None}, me.idea, work.Ask("Keep it?", "Because.", "It stays.")))
    assert len(me.book.d["questions"]) == 1 and "advice" not in me.book.d["questions"][0]


def test_a_halt_while_advising_still_records_the_question(me, monkeypatch):
    say(me, monkeypatch, asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(me.ask({"chat": None}, me.idea, work.Ask("Keep it?", "Because.", "It stays.")))
    assert len(me.book.d["questions"]) == 1 and "advice" not in me.book.d["questions"][0]


def test_questions_asked_before_advice_existed_get_it_and_the_page_shows_it(me, monkeypatch):
    say(me, monkeypatch, "x")
    asyncio.run(me.ask({"chat": None}, me.idea, work.Ask("Keep it?", "Because.", "It stays.")))
    assert "advice" not in me.book.d["questions"][0]
    say(me, monkeypatch, GOOD)
    asyncio.run(me.advise_waiting())
    assert me.book.d["questions"][0]["advice"]["answer"] == "yes"
    me.d.self_work, me.left = me, lambda: 0
    assert api.view(me)["questions"][0]["advice"]["why"] == GOOD["why"]


def test_an_answer_with_words_after_the_yes_still_counts(me, monkeypatch):
    v = asyncio.run(ask_with(me, monkeypatch, {**GOOD, "answer": "yes: let it go live"}))
    assert v["answer"] == "yes"


def test_an_unusable_first_reply_is_asked_again_once(me, monkeypatch):
    replies, seen = ["not json", json.dumps(GOOD)], []

    async def judge(prompt, images=()):
        seen.append(prompt)
        return replies.pop(0)
    monkeypatch.setattr(me, "judge", judge)
    v = asyncio.run(me.advise(work.Ask("Keep it?", "Because.", "It stays."), None))
    assert v["answer"] == "yes" and len(seen) == 2


def test_the_advice_is_given_the_change_itself_and_a_long_one_is_cut(me, monkeypatch):
    seen = []

    async def judge(prompt, images=()):
        seen.append(prompt)
        return json.dumps(GOOD)
    monkeypatch.setattr(me, "judge", judge)
    c = {"id": "k", "lines": 4, "files": ["a"], "asks": [], "base": "b", "ref": "r"}
    monkeypatch.setattr(work, "git", lambda repo, *a: "+print('hello')\n")
    v = asyncio.run(me.advise(work.Ask("Keep it?", "Because.", "It stays."), c))
    assert "+print('hello')" in seen[-1] and v["sure"] == "sure"
    monkeypatch.setattr(work, "git", lambda repo, *a: "+x\n" * 10000)
    v = asyncio.run(me.advise(work.Ask("Keep it?", "Because.", "It stays."), c))
    assert "[the rest of the change is cut]" in seen[-1] and "+x\n" * 7000 not in seen[-1] and v["sure"] == "fairly sure"


def stop_at_build(me, monkeypatch):
    """Let the attempt read and plan, then stop where building would start; what the attempt held at that point is returned."""
    seen = {}

    async def build(a, idea):
        seen.update(stage=a["stage"], notes=list(a.get("notes", [])), partly=a.get("partly", ""), proof=a["plan"]["proof"])
        raise work.Again("stopped for the test")
    monkeypatch.setattr(me, "build", build)
    return seen


def test_a_partly_existing_idea_without_a_gap_is_tried_again_not_dropped(me):
    me.d.scripts = [[plan(already_there="Partly: checks exist, but live chats have no check")]]
    one(me)
    assert me.idea["status"] == "open" and me.idea["tries"] == 1 and "Part of it is already there" in me.idea["notes"][-1]


def test_a_partly_existing_idea_is_narrowed_to_the_gap(me, monkeypatch):
    seen = stop_at_build(me, monkeypatch)
    me.d.scripts = [[plan(already_there="count() exists in scripts/count.py", gap="it counts empty rows")]]
    one(me)
    assert seen["stage"] == "build" and "already there" in seen["partly"] and "it counts empty rows" in seen["partly"]
    assert me.idea["status"] == "open"


def test_an_idea_that_is_fully_there_is_dropped(me):
    me.d.scripts = [[plan(already_there="fully done in foo.py")]]
    one(me)
    assert me.idea["status"] == "dropped"


def test_the_owners_own_idea_goes_back_to_them_instead_of_being_dropped(me):
    me.idea["source"] = "you"
    me.d.scripts = [[plan(already_there="fully done in foo.py")]]
    one(me)
    q = me.book.d["questions"][0]
    assert q["retry"] is True and me.idea["status"] == "waiting" and "fully done in foo.py" in q["text"]
    asyncio.run(me.answer(q, True, ""))
    assert me.idea["status"] == "open" and me.idea["tries"] == 0 and not me.idea.get("approved") and not me.book.d["questions"]


def test_the_owners_idea_that_fails_its_last_try_goes_back_too(me):
    me.idea["source"], me.idea["tries"] = "you", work.TRIES - 1
    me.d.scripts = [[plan(files=[])]]
    one(me)
    assert me.idea["status"] == "waiting" and me.book.d["questions"][0]["retry"]


def test_a_model_idea_that_is_dropped_stays_dropped(me):
    me.d.scripts = [[plan(already_there="fully done in foo.py")]]
    one(me)
    assert me.idea["status"] == "dropped" and not me.book.d["questions"]


def test_the_owners_idea_may_be_proved_by_a_test_in_any_area(me, monkeypatch):
    assert "test" not in store.areas()["cache"]["proof"]
    seen = stop_at_build(me, monkeypatch)
    me.idea["area"], me.idea["source"] = "cache", "you"
    me.d.scripts = [[plan(proof="test")]]
    one(me)
    assert seen["proof"] == "test"


def test_another_idea_in_that_area_falls_back_to_the_areas_own_proof(me, monkeypatch):
    seen = stop_at_build(me, monkeypatch)
    me.idea["area"] = "cache"
    me.d.scripts = [[plan(proof="test")]]
    one(me)
    assert seen["proof"] == "tokens"
