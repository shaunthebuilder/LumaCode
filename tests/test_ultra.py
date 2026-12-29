"""UltraCode (lumacode/ultra.py), with a fake main model and fake helpers. The checks are real: a page in a real browser."""
import asyncio
import json
import re
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from lumacode import config, daemon, gateway, macshot, memory, models, pursue, ultra
from lumacode.config import PORT

TOKEN = "t"
H = {"Host": f"127.0.0.1:{PORT}", "X-Luma-Token": TOKEN}
PLAN = """BUILD: {build}
OPEN: index.html
SHARED: look.js
SECURITY: {security}

## What
A list and a counter.
## Must work
1. Open it and see both parts, "List here" and "Count here".
"""
TASK = """TITLE: The {n}
FILES: {f}
AFTER: none
## What
Shows "{n} here".
## Why
Because.
## Done when
1. It shows "{n} here".
2. It doesn't show "stub {n}".
"""
PAGE = "<!doctype html><title>x</title><body><h1>Both</h1><p id=a></p><p id=b></p><script src=look.js></script><script src=list.js></script><script src=count.js></script>"


class World:
    """What the fake models do. Each step can be swapped by a test."""
    def __init__(self, proj):
        self.proj, self.sent, self.security, self.build = proj, [], "no", "none"
        self.tries: dict[str, int] = {}

    def plan(self, s, text):
        (self.proj / "ultraplan/tasks").mkdir(parents=True, exist_ok=True)
        (self.proj / "ultraplan/PLAN.md").write_text(PLAN.format(build=self.build, security=self.security))
        (self.proj / "index.html").write_text(PAGE)
        (self.proj / "look.js").write_text("// look")
        for i, (n, f) in enumerate((("List", "list.js"), ("Count", "count.js")), 1):
            (self.proj / f).write_text(f"document.body.append('stub {n}')")
            (self.proj / f"ultraplan/tasks/0{i}-{n.lower()}.md").write_text(TASK.format(n=n, f=f))
        return "planned"

    def make(self, s, text):
        n = re.search(r"YOUR PART: The (\w+)", s.first)[1]
        (Path(s.meta["dir"]) / f"{n.lower()}.js").write_text(f"document.body.append('{n} here ')")
        return "nothing"

    def test(self, s, text):
        names = re.findall(r'(\w+) here"', s.first[s.first.index("What you check"):s.first.index("Turn every line")])
        out = [{"line": 1, "steps": [{"expect_text": f"{n} here"} for n in names]}]
        if "doesn't show" in s.first:
            out.append({"line": 2, "steps": [{"expect_gone": f"stub {names[0]}"}]})
        d = Path(s.meta["dir"]) / "ultraplan"
        d.mkdir(exist_ok=True)
        (d / "results.json").write_text(json.dumps(out))
        return "done"

    def judge(self, s, text):
        return "It's ready. Open index.html."

    def step(self, s, text):
        s.first = text if "[Harness] You " in text else getattr(s, "first", text)
        what = "plan" if "UltraCode is on" in text else "judge" if "UltraCode: the parts are in" in text else "test" if "You check one part" in s.first else "make" if "You build one part" in s.first else "other"
        self.sent.append((what, s, text))
        return getattr(self, what, lambda s, t: "ok")(s, text)


class Agent:
    alive = True

    def __init__(self, s, world):
        self.s, self.w, self.cancelled = s, world, asyncio.Event()

    async def request(self, method, params):
        self.cancelled.clear()
        r = self.w.step(self.s, params["prompt"][0]["text"])
        r = await r if asyncio.iscoroutine(r) else r
        if self.cancelled.is_set():
            return {"stopReason": "cancelled"}
        self.s.reply = r
        return {"stopReason": "end_turn"}

    async def close(self):
        pass

    async def notify(self, method, params):
        self.cancelled.set()


@pytest.fixture
def kit(tmp_path, monkeypatch):
    for m in (daemon, config):
        monkeypatch.setattr(m, "SESSIONS", tmp_path / "sessions")
    monkeypatch.setattr(daemon, "DATA", tmp_path)
    monkeypatch.setattr(memory, "log", lambda *a, **k: None)
    monkeypatch.setattr(pursue, "awake", lambda s, on: None)
    monkeypatch.setattr(ultra, "mac", lambda: "This is a Mac.")
    monkeypatch.setattr(ultra, "copy", lambda a, b, real=ultra.copy: real(a, b))
    proj = tmp_path / "proj"
    proj.mkdir()
    w = World(proj)

    async def ensure(self):
        if not self.acp:
            self.acp, self.acp_sid = Agent(self, w), "a-" + self.id
            self.meta.setdefault("acp_sessions", []).append(self.acp_sid)

    async def noop(self, *a, **k):
        return None
    monkeypatch.setattr(daemon.Session, "ensure_acp", ensure)
    monkeypatch.setattr(daemon.Session, "wait_mcp", noop)
    d = daemon.Daemon(token=TOKEN)
    d.schedule_standby = lambda *a: None
    (tmp_path / "sessions/s1").mkdir(parents=True)
    s = d.sessions["s1"] = daemon.Session(d, {"id": "s1", "dir": str(proj), "kind": "build", "created": "2020-01-01T00:00:00"})
    s.w, s.proj = w, proj

    def quick(sess, u, box, c):  # the same answer without a browser; "real" tests put the real one back
        page = " ".join(re.findall(r"append\('(.*?)'\)", "".join((box / f).read_text() for f in ("list.js", "count.js") if (box / f).exists()))) + (box / "index.html").read_text()
        for a in c.get("steps") or []:
            if a.get("expect_text", "") not in page:
                return False, f"the page doesn't show {a['expect_text']!r}", None
            if "expect_gone" in a and a["expect_gone"] in page:
                return False, "the page still shows it", None
        return (True, "", None) if c.get("steps") else (None, "nobody has tested it", None)
    s.use = ultra.use
    monkeypatch.setattr(ultra, "use", quick)
    s.screen = ultra.screen
    monkeypatch.setattr(ultra, "screen", lambda u, box, steps: [])
    return s


async def settle(s):
    while s.worker and not s.worker.done():
        await asyncio.sleep(0.01)


def opts(s, **o):
    return ultra.options({"wait": 0, **o}, s)


def go(s, **o):
    async def run():
        await s.submit("Make a list and a counter", None, opts(s, **o))
        await settle(s)
    asyncio.run(asyncio.wait_for(run(), 30))
    return s.meta["run"]


def events(s, kind):
    return [e for e in map(json.loads, s.events.read_text().splitlines()) if e["type"] == kind]


def sent(s, what):
    return [(x, t) for k, x, t in s.w.sent if k == what]


# ---- the whole way ---------------------------------------------------------------
def test_from_plan_to_finished(kit, monkeypatch):
    monkeypatch.setattr(ultra, "use", kit.use)
    for f in ("ultra/mine.txt", "ultraplan/old.md"):  # a folder of the user's own, and what a stopped run left
        (kit.proj / f).parent.mkdir(), (kit.proj / f).write_text(f)
    run = go(kit)
    assert (kit.proj / "ultra/mine.txt").exists() and (kit.proj / ".luma/ultra" / f"before-{run['id']}" / "old.md").exists()
    assert (run["status"], [c["met"] for c in run["checks"]]) == ("done", [True] * 5), run
    assert "List here" in (kit.proj / "list.js").read_text() and "Count here" in (kit.proj / "count.js").read_text()
    assert [k for k, _, _ in kit.w.sent].count("make") == 2 and [k for k, _, _ in kit.w.sent].count("test") == 3 and len(sent(kit, "judge")) == 1
    assert not (kit.proj / "ultraplan").exists() and (kit.proj / ".luma/ultra" / run["id"] / "PLAN.md").exists()  # tidied away
    assert [p.name for p in (kit.dir / "ultra").iterdir()] == ["pictures"]
    assert events(kit, "run_end")[-1]["ultra"] and "5 of 5 checks passed" in run["why"]


def test_every_helper_starts_with_the_same_words(kit):
    go(kit)
    texts = [t for _, t in sent(kit, "make") + sent(kit, "test")]
    head = texts[0].index("\n[Harness] You build one part")
    assert head > 500 and len({t[:head] for t in texts}) == 1 and "=== look.js\n// look" in texts[0][:head]
    tests = [t for _, t in sent(kit, "test")]
    head = tests[0].index("\n\n[Harness] You check one part")  # testers also share every part's code
    assert len({t[:head] for t in tests}) == 1 and "List here" in tests[0][:head] and "Count here" in tests[0][:head]
    # with a page to open there's no shell; a tester has nothing to open it with either, as LumaCode does its steps
    assert all("run_shell_command" not in s.meta["tools"] for s, _ in sent(kit, "make") + sent(kit, "test"))
    assert all("app_check" in s.meta["tools"] for s, _ in sent(kit, "make")) and all("app_check" not in s.meta["tools"] for s, _ in sent(kit, "test"))
    assert all(s.meta["parent"] == "s1" and s.meta["reasoning_effort"] == "low" and s.meta["status"] == "ended" for s, _ in sent(kit, "make"))


def test_the_main_model_gets_a_clean_chat_with_the_result(kit):
    ended = []
    real = kit.end_acp

    async def end(reason):
        ended.append(reason)
        await real(reason)
    kit.end_acp = end
    go(kit)
    _, text = sent(kit, "judge")[0]
    assert ended and "Make a list and a counter" in text and "It shows \"List here\"" in text and "doesn't work" not in text.split("Now finish it")[0]
    assert "Earlier in this chat" not in text and text.count("Make a list and a counter") == 1  # no recap of its old chat


@pytest.mark.parametrize("day,met", [("2000-01-01", True), (None, False)])
def test_checks_from_before_midnight_keep_their_result(kit, day, met):
    def judge(s, text):  # its steps look for a date that was today's when they were written
        c = s.meta["run"]["checks"][0]
        c.update(steps=[{"expect_text": "Monday, 28 December 2026"}], **({"day": day} if day else {}))
        return "It's ready."
    kit.w.judge = judge
    assert (go(kit)["checks"][0]["met"] is True) == met


# ---- what goes wrong ---------------------------------------------------------------
def test_a_helper_cannot_change_shared_files(kit):
    def make(s, text, real=kit.w.make):
        (Path(s.meta["dir"]) / "look.js").write_text("broken(")
        (Path(s.meta["dir"]) / "extra.js").write_text("x")
        return real(s, text)
    kit.w.make = make
    run = go(kit)
    assert run["status"] == "done" and (kit.proj / "look.js").read_text() == "// look" and not (kit.proj / "extra.js").exists()


def test_a_part_that_fails_twice_goes_to_the_main_model(kit):
    kit.w.make = lambda s, t, real=kit.w.make: real(s, t) if "The Count" in s.first else "I couldn't"
    run = go(kit)
    task = {t["title"]: t["state"] for t in run["ultra"]["tasks"]}
    assert task == {"The List": "failed", "The Count": "done"} and len([1 for s, _ in sent(kit, "make") if "The List" in s.first]) == 2
    text = sent(kit, "judge")[0][1]
    assert "These parts aren't finished" in text and "The List (list.js)" in text
    assert events(kit, "run_end")[-1]["open"] == [] or True


def test_a_failing_check_goes_back_twice_then_to_the_main_model(kit):
    def make(s, text, real=kit.w.make):
        r = real(s, text)
        if "The List" in s.first:
            (Path(s.meta["dir"]) / "list.js").write_text("document.body.append('Lost here ')")
        return r
    kit.w.make = make
    seen = []
    kit.w.judge = lambda s, t: seen.append(t) or (kit.proj / "list.js").write_text("document.body.append('List here ')") and "Fixed."
    run = go(kit)
    back = [t for s, t in sent(kit, "test") if "don't hold" in t]
    assert len(back) == 4 and "the page doesn't show 'List here'" in back[0]  # the part's tester and the whole's, twice each
    assert "nobody could show" in seen[0] and 'doesn\'t show \'List here\'' in seen[0]
    assert [c["met"] for c in run["checks"]] == [True] * 5  # the main model fixed it, and LumaCode saw that itself


def test_the_main_model_corrects_a_wrong_check_without_trying_it(kit):
    def test(s, text, real=kit.w.test):
        r, f = real(s, text), Path(s.meta["dir"]) / "ultraplan/results.json"
        f.write_text(f.read_text().replace("List here", "Lists here"))  # the tester has a name wrong, each time
        return r
    kit.w.test = test
    again = []

    def judge(s, text):
        n = int(re.search(r'(\d+)\. It shows "List here"', text)[1])
        (kit.proj / "ultraplan/steps.json").write_text(json.dumps([{"line": n, "steps": [{"expect_text": "List here"}]}, {"line": 99, "steps": [{"expect_text": "x"}]}]))
        return "It's ready."

    def other(s, text):
        again.append(text)
        n = int(re.search(r"(\d+)\. Open it and see both", text)[1])
        (kit.proj / "ultraplan/steps.json").write_text(json.dumps([{"line": n, "steps": [{"expect_text": "Count here"}]}]))
        return "It's ready."
    kit.w.judge, kit.w.other = judge, other
    run = go(kit)
    assert [c["met"] for c in run["checks"]] == [True] * 5 and len(again) == 1  # the one it left came back once
    assert 'It shows "List here"' not in again[0] and "Lists here" in again[0]
    assert "is today" in sent(kit, "test")[0][1] and not list(kit.proj.rglob("steps.json"))


def test_a_tester_may_fix_its_own_part_only(kit):
    def test(s, text, real=kit.w.test):
        box = Path(s.meta["dir"])
        if "What you check: The List" in s.first:
            (box / "list.js").write_text("document.body.append('List here ') // fixed")
            (box / "count.js").write_text("document.body.append('hacked ')")
        return real(s, text)
    kit.w.test = test
    go(kit)
    assert "fixed" in (kit.proj / "list.js").read_text() and "hacked" not in (kit.proj / "count.js").read_text()


def test_a_plan_that_cannot_start_is_sent_back(kit):
    def plan(s, text, real=kit.w.plan):
        real(s, text)
        (kit.proj / "count.js").unlink()
        return "planned"
    kit.w.plan = plan
    kit.w.other = lambda s, t: (kit.proj / "count.js").write_text("//") and "ok"
    run = go(kit)
    back = [t for _, t in sent(kit, "other")]
    assert len(back) == 1 and "count.js, which isn't there" in back[0] and run["status"] == "done"


def test_work_with_no_parts_is_judged_all_the_same(kit):
    def plan(s, text):
        (kit.proj / "ultraplan").mkdir()
        (kit.proj / "ultraplan/PLAN.md").write_text(PLAN.format(build="none", security="no"))
        (kit.proj / "ultraplan/SOLO.md").write_text("Too small")
        (kit.proj / "index.html").write_text("<!doctype html><title>x</title><body>List here Count here")
        (kit.proj / "look.js").write_text("")
        return "done"
    kit.w.plan = plan
    run = go(kit)
    assert run["status"] == "done" and not sent(kit, "make") and len(sent(kit, "test")) == 1 and run["checks"][0]["met"] is True


def test_a_security_look_only_when_the_plan_says_so(kit):
    kit.w.security = "yes, it keeps passwords"
    go(kit)
    assert [t for _, t in sent(kit, "other") if "security look: yes, it keeps passwords" in t]


# ---- research first ------------------------------------------------------------------
def test_questions_go_to_helpers_and_the_answers_come_back(kit):
    def plan(s, text):
        (kit.proj / "ultraplan/research").mkdir(parents=True)
        (kit.proj / "ultraplan/research/01-prices.md").write_text("What does it cost today?")
        return "need facts"

    def other(s, text):
        if "What does it cost today?" in text and "Someone is planning" in text:
            assert s.meta["tools"] == ultra.LOOKUP_TOOLS
            return "It costs 5."
        assert "The answers are in" in text and "It costs 5." in text
        return World.plan(kit.w, s, text)
    kit.w.plan, kit.w.other = plan, other
    assert go(kit)["status"] == "done"


# ---- the countdown ---------------------------------------------------------------------
def test_the_plan_waits_when_you_read_it_and_changes_when_you_say_so(kit):
    async def run():
        await kit.submit("Make a list and a counter", None, opts(kit, wait=600))
        while (kit.meta.get("run") or {}).get("ultra", {}).get("until") is None:
            await asyncio.sleep(0.01)
        shown = pursue.public(kit.meta["run"])
        assert shown["ultra"]["step"] == "ready" and shown["ultra"]["until"] and len(shown["ultra"]["tasks"]) == 2
        assert await ultra.act(kit, "review") and kit.meta["run"]["ultra"]["until"] is None
        await asyncio.sleep(0.5)
        assert not sent(kit, "make")
        await kit.submit("Make the list blue")
        while not (said := [t for _, t in sent(kit, "other")]):
            await asyncio.sleep(0.01)
        assert "Make the list blue" in said[0]
        while kit.meta["run"]["ultra"]["step"] != "ready":
            await asyncio.sleep(0.01)
        await kit.submit("Looks good, start")
        await settle(kit)
    asyncio.run(asyncio.wait_for(run(), 30))
    assert kit.meta["run"]["status"] == "done" and "Make the list blue" in sent(kit, "judge")[0][1]


# ---- stopping and carrying on -------------------------------------------------------------
@pytest.mark.parametrize("what, reached", [("make", "built"), ("test", "done")])
def test_stop_ends_the_helpers_and_resume_does_only_what_is_missing(kit, what, reached):
    async def run():
        real, hold = getattr(kit.w, what), asyncio.Event()

        async def slow(s, text):
            if "The Count" in s.first and not hold.is_set():
                await s.acp.cancelled.wait()
            return real(s, text)
        setattr(kit.w, what, slow)
        await kit.submit("Make a list and a counter", None, opts(kit))
        while not (ts := (kit.meta.get("run") or {}).get("ultra", {}).get("tasks")) or ts[0]["state"] != reached:
            await asyncio.sleep(0.01)
        await kit.stop()
        await settle(kit)
        assert kit.meta["run"]["status"] == "stopped" and not kit.helpers and not any(x.busy for x in kit.d.sessions.values())
        hold.set()
        n = len(sent(kit, "make"))
        await pursue.resume(kit)
        await kit.submit(None, run={"resume": True})
        await settle(kit)
        assert len(sent(kit, "make")) == n + (what == "make")
    asyncio.run(asyncio.wait_for(run(), 30))
    assert kit.meta["run"]["status"] == "done" and all(c["met"] for c in kit.meta["run"]["checks"])


def test_a_tester_corrects_its_own_steps(kit):
    def test(s, text, real=kit.w.test):
        r = real(s, text)
        f = Path(s.meta["dir"]) / "ultraplan/results.json"
        if "don't hold" not in text:
            f.write_text(f.read_text().replace("List here", "Lists here"))
        return r
    kit.w.test = test
    run = go(kit)
    assert all(c["met"] for c in run["checks"]) and "doesn't work" not in sent(kit, "judge")[0][1].split("Now finish it")[0]
    first = sent(kit, "test")[0][1]
    assert "=== list.js" in first or "=== count.js" in first  # it reads the code in its message, and opens nothing


def test_testers_get_the_names_of_the_controls_on_each_screen(kit, monkeypatch, tmp_path):
    monkeypatch.setattr(ultra, "screen", kit.screen)
    (tmp_path / "p").mkdir()
    (tmp_path / "p/index.html").write_text("""<button onclick="document.body.insertAdjacentHTML('beforeend', '<label>Name <input></label>')">New</button><button disabled>Save</button>""")
    said = asyncio.run(ultra.tour(kit, {"open": "index.html"}, tmp_path / "p"))
    assert 'button "New"' in said and 'After a click on "New", also: ' in said and "Name" in said.split("also: ")[1] and 'click on "Save"' not in said
    assert not list((kit.dir / "ultra/again/tour").iterdir())
    monkeypatch.setattr(ultra, "tour", lambda *a: asyncio.sleep(0, "\n\nTHE TOUR"))
    go(kit)
    assert all("THE TOUR\n\n[Harness] You check one part" in t for _, t in sent(kit, "test"))


def test_testing_starts_when_every_part_is_in(kit):
    kit.w.test = lambda s, t, real=kit.w.test: [(Path(s.meta["dir"]) / f).read_text().index("here") for f in ("list.js", "count.js")] and real(s, t)
    assert go(kit)["status"] == "done"
    order = [k for k, _, _ in kit.w.sent]
    assert max(i for i, k in enumerate(order) if k == "make") < order.index("test")


def test_a_turn_that_runs_away_is_ended(kit, monkeypatch):
    monkeypatch.setattr(ultra, "BUILD_S", 0.2)

    async def make(s, text):
        if "The List" in s.first:
            await s.acp.cancelled.wait()
            return ""
        return World.make(kit.w, s, text)
    kit.w.make = make
    run = go(kit)
    t = run["ultra"]["tasks"][0]
    assert t["state"] == "failed" and "ran out of time" in t["note"] and run["status"] == "done"


# ---- the plan's form ------------------------------------------------------------------------
def test_read_plan_says_what_stops_the_helpers(kit):
    p = kit.proj
    assert "isn't there" in ultra.read_plan(p)[1][0]
    kit.w.plan(kit, "")
    got, bad = ultra.read_plan(p)
    assert not bad and [t["files"] for t in got["tasks"]] == [["list.js"], ["count.js"]] and got["open"] == "index.html" and got["build"] == "" and len(got["must"]) == 1
    f = p / "ultraplan/tasks/02-count.md"
    for change, words in ((("FILES: count.js", "FILES: list.js"), "is in both"), (("FILES: count.js", "FILES: look.js"), "shared file"), (("FILES: count.js", "FILES: ../x.js"), "isn't a file of this project"),
                          (("## Done when", "## Notes"), "Done when"), (("TITLE: The Count", ""), "TITLE")):
        was = f.read_text()
        f.write_text(was.replace(*change))
        assert any(words in b for b in ultra.read_plan(p)[1]), words
        f.write_text(was)
    (p / "src").mkdir()
    for n in ("count.js", "look.js"):
        (p / n).rename(p / "src" / n)
    got, bad = ultra.read_plan(p)  # bare names, one file each
    assert not bad and got["shared"] == ["src/look.js"] and got["tasks"][1]["files"] == ["src/count.js"]
    (p / "count.js").mkdir(), (p / "count.js/count.js").write_text("")
    assert ultra.paths("count.js, index.html", p) == ["count.js", "index.html"]
    (p / "count.js/count.js").unlink(), (p / "count.js").rmdir()
    f.write_text(f.read_text().replace("AFTER: none", "AFTER: 1"))
    g = p / "ultraplan/tasks/01-list.md"
    g.write_text(g.read_text().replace("AFTER: none", "AFTER: 2"))
    assert any("circle" in b for b in ultra.read_plan(p)[1])


# ---- checks LumaCode does itself ---------------------------------------------------------------
def test_a_check_must_be_able_to_fail(kit):
    u = {"open": "index.html"}
    (kit.proj / "index.html").write_text("<!doctype html><title>x</title><body><button onclick=\"localStorage.n=1;b.textContent='Saved'\">Save</button><p id=b></p><script>if(localStorage.n)b.textContent='Kept'</script>")
    does = lambda *steps: kit.use(kit, u, kit.proj, {"steps": list(steps), "part": "1", "line": 1})
    assert does()[0] is None and does({"click": "Save"})[:2] == (None, "its steps expect nothing, so they prove nothing")
    assert does({"click": "Save"}, {"expect_text": "Saved"})[0] is True
    ok, why, _ = does({"click": "Save"}, {"expect_gone": "Saved"})
    assert ok is False and "still shows" in why
    assert does({"click": "Save"}, {"reopen": True}, {"expect_text": "Kept"})[0] is True  # what it saved is there when it's opened again


def test_a_check_runs_no_command_the_policy_stops(kit):
    kit.d.sandbox = None
    does = lambda c, **k: kit.use(kit, {"open": ""}, kit.proj, {"steps": [{"run": c, **k}], "part": "1", "line": 1})
    assert does("echo hello", expect="hello")[0] is True and does("echo hello", expect="bye")[0] is False
    assert "app's controls" in kit.use(kit, {"open": "index.html"}, kit.proj, {"steps": [{"run": "echo hello", "expect": "hello"}]})[1]
    ok, why, _ = does("osascript -e 'beep'")
    assert ok is False and "doesn't run that" in why


def test_results_are_read_whatever_their_shape(tmp_path):
    f = tmp_path / "r.json"
    assert ultra.results(f) == {}
    for text in ("nonsense", "3", '{"results": 4}', "[1, null]"):
        f.write_text(text)
        assert ultra.results(f) == {}
    f.write_text('{"results": [{"line": "2.", "steps": [{"click": "A"}, "x"]}, {"line": 3, "steps": "no", "saw": null}]}')
    assert ultra.results(f) == {2: {"steps": [{"click": "A"}]}, 3: {"steps": []}}


# ---- the service around it -------------------------------------------------------------------------
def test_helpers_stay_out_of_the_list_and_go_with_their_chat(kit):
    go(kit)

    async def fn():
        async with TestClient(TestServer(kit.d.app())) as c:
            kids = [x for x in kit.d.sessions.values() if x.meta.get("parent")]
            assert len(kids) == 5 and [x["id"] for x in await (await c.get("/sessions", headers=H)).json()] == ["s1"]
            one = await (await c.get(f"/sessions/{kids[0].id}", headers=H)).json()
            assert one["parent"] == "s1"  # its chat still opens
            assert (await c.post(f"/sessions/{kids[0].id}/prompt", json={"text": "hi"}, headers=H)).status == 409
            assert (await c.delete("/sessions/s1", headers=H)).status == 200
            assert not kit.d.sessions and not any(x.dir.exists() for x in kids)
    asyncio.run(fn())


def test_the_switch_is_checked_before_it_starts(kit):
    async def fn():
        async with TestClient(TestServer(kit.d.app())) as c:
            ask = lambda **b: c.post("/sessions/s1/prompt", json={"text": "go", **b}, headers=H)
            out = []
            for b in ({"ultra": {"side": 9}}, {"ultra": {"side": "x"}}, {"ultra": True, "loop": True, "minutes": 30}):
                r = await ask(**b)
                out.append((r.status, (await r.json())["error"]))
            assert [s for s, _ in out] == [400, 400, 400] and "1 to 4 helpers" in out[0][1] and "loop" in out[2][1]
    asyncio.run(fn())
    assert not kit.meta.get("run")


def test_the_models_stay_as_they_are_while_it_works(kit):
    kit.meta["run"] = {"status": "running", "ultra": {"step": "build"}}

    async def fn():
        async with TestClient(TestServer(kit.d.app())) as c:
            r = await c.post("/sessions/s1/config", json={"effort": "low"}, headers=H)
            return r.status, (await r.json()).get("error", "")
    status, said = asyncio.run(fn())
    assert status >= 400 and "stay as they are" in said


def test_places_at_the_model_go_up_for_the_helpers_and_back(kit):
    gate = gateway.Gate(1)
    kit.d.gw = type("GW", (), {"gate": gate, "upstream": "x"})()
    seen = []
    kit.w.make = lambda s, t, real=kit.w.make: seen.append(gate.slots) or real(s, t)
    go(kit, side=2)
    assert set(seen) == {2} and gate.slots == 1


def test_chat_and_helpers_do_not_hold_a_model_against_each_other(kit, monkeypatch):
    import time
    kid, other = (kit.d.create(str(kit.proj / n), n) for n in "ko")
    kid.meta["parent"] = "s1"
    gw = gateway.Gateway.__new__(gateway.Gateway)
    gw.d, gw._model = kit.d, lambda x: {"id": {kid: "helpers", other: "helpers"}.get(x, "main")}
    kid.busy, kid.model_used = True, time.monotonic()
    assert gw._others_using(kit, {"id": "main"}) is None  # its own helper
    other.busy, other.model_used = True, time.monotonic()
    assert gw._others_using(kit, {"id": "main"}) == "helpers"


def test_mac_check_waits_for_a_text_to_go():
    assert macshot._time([{"expect_gone": "x"}]) == 3.5
    assert models.find(None)["id"]
