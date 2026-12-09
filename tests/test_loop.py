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
