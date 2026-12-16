"""Whole nights with a made-up model on a small repository: what's kept, asked and dropped, and what a person's answer does."""
import asyncio
import json
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from lumacode import checks, config, crafts, daemon as dm, mcp_http, models
from lumacode.improve import live, store, trial, when, work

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
    monkeypatch.setattr(live, "LANDING", tmp_path / "landing.json")
    monkeypatch.setattr(work.signals, "real_use", lambda: {})
    monkeypatch.setattr(work.signals, "told", lambda *a: "")
    monkeypatch.setattr(work, "START_LEFT", 0)
    monkeypatch.setattr(when, "minutes_left", lambda now=None: 300)
    monkeypatch.setattr(when, "held_back", lambda started, chat_busy: "a chat" if chat_busy else "")
    monkeypatch.setattr(when, "plugged_in", lambda: True)
    monkeypatch.setattr(when.Awake, "keep", lambda self, on: None)
    monkeypatch.setattr(store.Book, "set_up", lambda self: ((self.root / "learned").mkdir(parents=True, exist_ok=True), self.shots.mkdir(parents=True, exist_ok=True), self.save()))
    m = work.Improver(Home(tmp_path / "chats"), tmp_path / "project", repo)
    m.book.set_up()
    m.book.d.update(on=True, studied={a: time.time() for a in store.areas()})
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
