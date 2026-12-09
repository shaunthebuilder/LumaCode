"""Loop engine: fake session runner, temp git repos."""
import asyncio
import json
import subprocess
import time
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from lumacode import daemon as dm
from lumacode import loop as lm
from lumacode.config import PORT

TOKEN = "cd" * 16
H = {"Host": f"127.0.0.1:{PORT}", "X-Luma-Token": TOKEN}


def repo(tmp_path) -> Path:
    p = tmp_path / "proj"
    p.mkdir()
    (p / "game.txt").write_text("v0\n")
    return p


class Fake:
    """Writes setup files; then per iteration applies the next scripted action."""

    def __init__(self, actions, backlog="- make Ada faster\n- give Sam a hat\n- add sound\n"):
        self.actions, self.backlog, self.prompts = list(actions), backlog, []

    async def run(self, prompt, kind, dir, progress):
        self.prompts.append(prompt)
        if "setup" in prompt.split("\n")[0]:
            lid = prompt.split()[2]
            f = Path(dir) / ".luma" / "loops" / lid
            (f / "rubric.md").write_text("- fun\n- no errors\n")
            (f / "backlog.md").write_text(self.backlog)
            (Path(dir) / "stray.txt").write_text("setup must not keep this")
            return {"reply": "DONE: setup"}
        act = self.actions.pop(0) if self.actions else "done"
        if act == "done":
            (Path(dir) / "game.txt").write_text(f"v{len(self.prompts)}\n")
            (Path(dir) / "new.txt").write_text("x")
            progress(3)
            return {"reply": "work\nDONE: changed game", "session": "s1"}
        if act == "blocked":
            (Path(dir) / "game.txt").write_text("broken\n")
            (Path(dir) / "junk.txt").write_text("x")
            return {"reply": "BLOCKED: cannot"}
        if act == "budget":
            (Path(dir) / "game.txt").write_text("half\n")
            progress(99)
            await asyncio.sleep(30)
        if act == "hang":
            await asyncio.sleep(30)
        return {"reply": ""}


async def no_batt():
    return False


def mk(p, fake, **kw):
    opts = dict(goal="Make it fun", hours=1, power=no_batt, verify_fn=lambda r: {"ok": True, "how": "fake"},
                tick=0.02, power_interval=0.01)
    opts.update(kw)
    return lm.Loop(str(p), fake, **opts)


def log(p):
    return subprocess.run(["git", "-C", str(p), "log", "--format=%s"], capture_output=True, text=True).stdout


def test_setup_keep_revert_and_report(tmp_path):
    p = repo(tmp_path)
    events = []

    async def judge(state):
        return 0.9 if "Ada" in state["item"] else 0.2

    lp = mk(p, Fake(["done", "done", "done", "done"]), judge=judge, on_event=events.append)
    st = asyncio.run(lp.run())
    assert [b["text"] for b in st["backlog"]] == ["make Ada faster", "give Sam a hat", "add sound"]
    assert st["backlog"][0]["status"] == "done" and st["counts"]["kept"] == 1
    assert st["backlog"][1]["status"] == "parked" and st["backlog"][2]["status"] == "parked"
    assert "luma loop" in log(p) and "make Ada faster" in log(p)
    assert (p / "game.txt").read_text() == "v2\n"  # kept iteration 1 (prompt #2), later ones reverted
    assert not (p / "stray.txt").exists()
    assert st["status"] == "done"
    rep = (lp.folder / "report.md").read_text()
    assert "make Ada faster" in rep and "Parked" in rep
    j = [json.loads(x) for x in (lp.folder / "journal.jsonl").read_text().splitlines()]
    assert j[0]["outcome"] == "kept" and j[1]["outcome"] == "reverted" and j[1]["judge_p"] == 0.2
    assert any(e["outcome"] == "kept" for e in events)


def test_parked_after_three_failures_and_judge_unavailable(tmp_path):
    p = repo(tmp_path)
    lp = mk(p, Fake(["blocked", "blocked", "blocked", "done"], backlog="- one\n- two\n"))
    st = asyncio.run(lp.run())
    assert st["backlog"][0]["status"] == "parked" and st["backlog"][0]["tries"] == 3
    assert st["backlog"][1]["status"] == "done"
    assert (p / "game.txt").read_text().startswith("v") and not (p / "junk.txt").exists()
    j = [json.loads(x) for x in (lp.folder / "journal.jsonl").read_text().splitlines()]
    assert [x["outcome"] for x in j] == ["failed", "failed", "parked", "kept"]
    assert "min: judge unavailable" in j[3]["reason"]


def test_setup_fallback_item(tmp_path):
    p = repo(tmp_path)
    lp = mk(p, Fake(["done"], backlog="nothing parseable"))
    st = asyncio.run(lp.run())
    assert st["backlog"][0]["text"] == "improve the weakest criterion"


def test_budget_cancel_reverts(tmp_path):
    p = repo(tmp_path)
    lp = mk(p, Fake(["budget"] * 3, backlog="- one\n"))
    st = asyncio.run(lp.run())
    j = [json.loads(x) for x in (lp.folder / "journal.jsonl").read_text().splitlines()]
    assert j[0]["reason"].startswith("budget") and (p / "game.txt").read_text() == "v0\n"
    assert st["counts"]["parked"] == 1


def test_watchdog_cancels_hung_session(tmp_path):
    p = repo(tmp_path)
    lp = mk(p, Fake(["hang"], backlog="- one\n"), idle_seconds=0.2)
    lp.state["deadline"] = time.time() + 3
    t0 = time.monotonic()
    asyncio.run(lp.run())
    assert time.monotonic() - t0 < 10
    j = [json.loads(x) for x in (lp.folder / "journal.jsonl").read_text().splitlines()]
    assert j[0]["reason"].startswith("watchdog")


def test_deadline_ends_loop_with_report(tmp_path):
    p = repo(tmp_path)
    lp = mk(p, Fake([]))
    lp.state["deadline"] = time.time() - 1
    st = asyncio.run(lp.run())
    assert st["status"] == "done" and st["iteration"] == 0
    assert "Iterations: 0" in (lp.folder / "report.md").read_text()


def test_git_init_when_not_a_repo(tmp_path):
    p = repo(tmp_path)
    head = lm.git_prepare(str(p))
    assert head and ".luma/" in (p / ".git" / "info" / "exclude").read_text()
    (p / "x.txt").write_text("1")
    assert lm.git_prepare(str(p)) != head and "pre-loop snapshot" in log(p)


def test_battery_pause_then_resume(tmp_path):
    p = repo(tmp_path)
    seq = [True, True, False]
    seen = []

    async def power():
        return seq.pop(0) if seq else False

    lp = mk(p, Fake(["done"], backlog="- one\n"), power=power, on_event=seen.append)
    asyncio.run(lp.run())
    outs = [e["outcome"] for e in seen]
    assert "paused on battery" in outs and "resumed on AC" in outs
    assert outs.index("resumed on AC") < outs.index("kept")


def test_routes_create_list_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "DATA", tmp_path / "data")
    p = repo(tmp_path)

    class Slow(Fake):
        async def run(self, prompt, kind, dir, progress):
            if "setup" in prompt.split("\n")[0]:
                return await super().run(prompt, kind, dir, progress)
            await asyncio.sleep(0.05)
            progress(1)
            return await super().run(prompt, kind, dir, progress)

    async def go():
        d = dm.Daemon(token=TOKEN)
        d.loop_runner = Slow(["done"] * 50, backlog="".join(f"- item {i}\n" for i in range(15)))
        d.loop_opts = dict(power=no_batt, verify_fn=lambda r: {"ok": True, "how": "fake"}, tick=0.02, judge=None)
        c = TestClient(TestServer(d.app()))
        await c.start_server()
        try:
            r = await c.post("/loops", json={"dir": str(p), "goal": "fun", "hours": 50}, headers=H)
            assert r.status == 400
            r = await c.post("/loops", json={"dir": str(p), "goal": "fun", "hours": 0.5}, headers=H)
            assert r.status == 201
            lid = (await r.json())["id"]
            r = await c.post("/loops", json={"dir": str(p), "goal": "fun", "hours": 0.5}, headers=H)
            assert r.status == 409
            assert (await c.post("/loops", json={"dir": str(p), "goal": "x", "hours": 1}, headers={"Host": H["Host"]})).status == 401
            await asyncio.sleep(0.3)
            lst = await (await c.get("/loops", headers=H)).json()
            assert lst[0]["id"] == lid
            assert (await c.post(f"/loops/{lid}/stop", headers=H)).status == 200
            await asyncio.wait_for(d.loop_tasks[lid], 5)
            det = await (await c.get(f"/loops/{lid}", headers=H)).json()
            assert det["status"] == "stopped" and "report" in det and det["journal"]
            assert json.loads((tmp_path / "data" / "loops.json").read_text())[lid] == str(p.resolve())
        finally:
            await c.close()
    asyncio.run(go())


def test_report_lists_every_reverted_and_failed_iteration(tmp_path):
    p = repo(tmp_path)
    ps = iter([0.1, 0.9, 0.9, 0.9])

    async def judge(state):
        return next(ps)
    lp = mk(p, Fake(["done", "blocked", "done", "done"]), judge=judge)
    asyncio.run(lp.run())
    rep = (lp.folder / "report.md").read_text()
    rev = rep.split("## Reverted")[1].split("##")[0]
    fail = rep.split("## Failed")[1].split("##")[0]
    assert "#1 make Ada faster: judge p=0.1" in rev  # later kept, still listed
    assert "#2 " in fail and "BLOCKED" in fail


def test_deadline_mid_iteration_cancels_and_reverts(tmp_path):
    p = repo(tmp_path)
    lp = mk(p, Fake(["hang"]))

    async def go():
        t = asyncio.create_task(lp.run())
        while lp.state["status"] != "running":
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        lp.state["deadline"] = time.time()
        t0 = time.monotonic()
        await asyncio.wait_for(t, 5)
        return time.monotonic() - t0
    took = asyncio.run(go())
    assert took < 2 and lp.state["status"] == "done"
    j = [json.loads(x) for x in (lp.folder / "journal.jsonl").read_text().splitlines()]
    assert j[-1]["outcome"] == "stopped at deadline"
    assert (p / "game.txt").read_text() == "v0\n"
    assert "stopped at deadline" in (lp.folder / "report.md").read_text()


def _shots(tmp_path):
    img = tmp_path / "shot.png"
    img.write_bytes(b"png")
    return lambda root: str(img)


def test_vision_decides_keep_and_revert(tmp_path):
    p = repo(tmp_path)
    seen = []
    answers = iter(["A", "B"])

    async def vision(a, b, rubric, goal):
        seen.append((a, b))
        return {"choice": next(answers), "reason": "looks cleaner"}

    async def judge(state):
        return 0.9
    lp = mk(p, Fake(["done", "done"], backlog="- one\n- two\n"), judge=judge, vision=vision, shot_fn=_shots(tmp_path))
    asyncio.run(lp.run())
    j = [json.loads(x) for x in (lp.folder / "journal.jsonl").read_text().splitlines()]
    assert [r["outcome"] for r in j[:2]] == ["reverted", "kept"]  # p=0.9 but vision said A
    assert j[0]["vision"]["choice"] == "A" and j[0]["judge_p"] == 0.9
    assert seen[0][0].endswith("1-best.png") and seen[0][1].endswith("1-after.png")


def test_vision_unavailable_falls_back_to_judge(tmp_path):
    p = repo(tmp_path)

    async def vision(a, b, rubric, goal):
        raise ValueError("model down")

    async def judge(state):
        return 0.3
    lp = mk(p, Fake(["done"], backlog="- one\n"), judge=judge, vision=vision, shot_fn=_shots(tmp_path))
    asyncio.run(lp.run())
    r = json.loads((lp.folder / "journal.jsonl").read_text().splitlines()[0])
    assert r["outcome"] == "reverted" and "unavailable" in r["vision"]["unavailable"]


def test_loop_detail_is_strict_json(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "DATA", tmp_path / "data")
    p = repo(tmp_path)

    async def go():
        d = dm.Daemon(token=TOKEN)
        lp = lm.Loop(str(p), Fake([]), goal="g\x01oal", power=no_batt, vision=None)
        lp.state.update(status="done", deadline=float("nan"))
        (lp.folder / "report.md").write_text("tab\there \x07bell\n")
        lp.journal({"n": 1, "item": "x\x02", "reason": "a\tb"})
        d.loops[lp.id] = lp
        async with TestClient(TestServer(d.app())) as c:
            r = await c.get(f"/loops/{lp.id}", headers=H)
            return await r.text()
    out = json.loads(asyncio.run(go()), strict=True)
    assert out["report"] == "tab\there bell\n" and out["goal"] == "goal" and out["deadline"] is None


def test_cli_loop_commands(monkeypatch, capsys):
    from lumacode import cli
    calls = []

    def call(method, path, body=None):
        calls.append((method, path, body))
        if path == "/loops":
            return {"id": "L1"} if method == "POST" else [{"id": "L1", "status": "running", "goal": "g", "dir": "/d",
                                                           "iteration": 2, "counts": {"kept": 1}}]
        if path.endswith("/stop"):
            return {"stopping": True}
        return {"id": "L1", "status": "done", "goal": "g", "dir": "/d", "counts": {}, "deadline": 0,
                "journal": [{"n": i, "outcome": "kept", "item": f"it{i}"} for i in range(8)], "report": "# R\n"}
    monkeypatch.setattr(cli, "call", call)
    for argv in (["start", "/tmp", "--goal", "fun", "--hours", "2", "--check", "make"], ["ls"], ["status", "L1"],
                 ["report", "L1"], ["stop", "L1"]):
        monkeypatch.setattr("sys.argv", ["luma", "loop", *argv])
        cli.main()
    out = capsys.readouterr().out
    assert calls[0][2]["check"] == "make" and calls[0][2]["hours"] == 2.0
    assert "it7" in out and "it2" not in out and "# R" in out and calls[-1][:2] == ("POST", "/loops/L1/stop")


def test_finished_loops_listed_after_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "DATA", tmp_path / "data")
    p = repo(tmp_path)
    folder = p / ".luma" / "loops" / "L1"
    folder.mkdir(parents=True)
    (folder / "state.json").write_text(json.dumps({"id": "L1", "dir": str(p), "goal": "g", "status": "done",
                                                   "deadline": time.time() - 10, "backlog": []}))
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "loops.json").write_text(json.dumps({"L1": str(p)}))

    async def go():
        d = dm.Daemon(token=TOKEN)
        await d.resume_loops()
        return list(d.loops), d.loop_tasks
    ids, tasks = asyncio.run(go())
    assert ids == ["L1"] and "L1" not in tasks
