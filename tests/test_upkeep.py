"""Upkeep: what it deletes by itself, and what it only reports."""
import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from lumacode import config, skills, upkeep
from lumacode.config import PORT
from lumacode.daemon import Daemon

DAY = 86400


@pytest.fixture
def home(tmp_path, monkeypatch):
    d = tmp_path / "data"
    (d / "sessions").mkdir(parents=True)
    for k, v in {"DATA": d, "SESSIONS": d / "sessions", "REPORT": d / "upkeep.json", "PROFILE": d / "profile.md"}.items():
        monkeypatch.setattr(upkeep, k, v)
    monkeypatch.setattr(config, "DATA", d)
    monkeypatch.setattr(upkeep.store, "FOLDER", d / "self-improvement")
    return d


def age(p, days):
    t = time.time() - days * DAY
    os.utime(p, (t, t), follow_symlinks=False)


def old_dir(tmp, name, days=2):
    d = tmp / name
    d.mkdir()
    (d / "f.txt").write_text("x" * 5000)
    age(d / "f.txt", days); age(d, days)
    return d


def temp(tmp_path):
    t = tmp_path / "tmp"
    t.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    a = old_dir(t, "luma-trial-a")
    b = old_dir(t, "luma-tests-b")
    (b / "f.txt").write_text("fresh")  # touched now
    old_dir(t, "other-old")
    (t / "luma-base-link").symlink_to(outside)
    age(t / "luma-base-link", 2)
    x = t / "luma-fence-x.sb"
    x.write_text("y" * 5000); age(x, 2)
    return t, outside, a, x


def test_leftovers_and_sweep(home, tmp_path):
    t, outside, a, x = temp(tmp_path)
    found = upkeep.leftovers(t)
    assert sorted(p.name for p in found) == ["luma-fence-x.sb", "luma-trial-a"]
    r = upkeep.sweep(found, t)
    assert r["removed"] == 2 and r["bytes"] > 0 and not r["refused"]
    assert not a.exists() and not x.exists()
    assert (outside / "keep.txt").exists() and (t / "luma-tests-b").exists() and (t / "other-old").exists()


def test_sweep_refuses_a_big_one(home, tmp_path, monkeypatch):
    t, _, a, x = temp(tmp_path)
    monkeypatch.setattr(upkeep, "MAX_ITEMS", 1)
    r = upkeep.sweep(upkeep.leftovers(t), t)
    assert r["removed"] == 0 and r["refused"] and a.exists() and x.exists()


def test_home_is_never_swept():
    assert upkeep.leftovers(tmp=Path.home()) == []


def test_dry_run_changes_nothing(home, tmp_path):
    t, _, a, _ = temp(tmp_path)
    r = upkeep.run(dry=True, tmp=t)
    assert a.exists() and str(a.resolve()) in [str(Path(p).resolve()) for p in r["would_clear"]]
    assert not upkeep.REPORT.exists()
    assert upkeep.run(tmp=t)["swept"]["removed"] == 2 and upkeep.last()["ran"]


def session(home, sid, folder, days=1):
    d = home / "sessions" / sid
    d.mkdir()
    made = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * DAY))
    (d / "meta.json").write_text(json.dumps({"id": sid, "dir": str(folder), "created": made}))
    return d


def test_notes(home, tmp_path):
    big, small = tmp_path / "big", tmp_path / "small"
    for f, n in ((big, 7000), (small, 500)):
        (f / ".luma").mkdir(parents=True)
        (f / ".luma" / "state.md").write_text("## Goal\n- g\n## Gotchas\n" + "- " + "a" * 40 + "\n" * 1 + ("- " + "b" * 40 + "\n") * (n // 42))
    flags, top = upkeep.notes([str(big), str(small)])
    assert len(flags) == 1 and "Gotchas" in flags[0]["text"] and "big" in flags[0]["text"]
    assert top[0]["folder"] == str(big)


def put(home, name, source="user", src=None, files=None, kinds=("write",)):
    d = home / "skills" / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: does {name}\n---\nbody\n")
    for f, t in (files or {}).items():
        (d / f).parent.mkdir(exist_ok=True)
        (d / f).write_text(t)
    reg = skills.load_registry(home)
    reg[name] = {"source": source, "source_path": str(src or d), "kinds": list(kinds)}
    skills.save_registry(reg, home)
    return d


def test_skill_flags(home, tmp_path):
    put(home, "gone", src=tmp_path / "nowhere")
    put(home, "luma-built", source="builtin", src=tmp_path / "nowhere")
    d = put(home, "bad", files={"scripts/bad.py": "def (:\n"})
    before = sorted(p.name for p in d.rglob("*"))
    flags, _ = upkeep.skill_flags()
    kinds = {(f["kind"], f["name"]) for f in flags}
    assert ("orphan", "gone") in kinds and not any(k == "unused" for k, _ in kinds)
    assert any(f["kind"] == "broken" and "bad.py" in f["text"] for f in flags)
    assert sorted(p.name for p in d.rglob("*")) == before


def test_unused(home, tmp_path):
    put(home, "mine")
    s = session(home, "s1", tmp_path, days=40)
    flags, _ = upkeep.skill_flags()
    assert [f["kind"] for f in flags if f["name"] == "mine"] == ["unused"]
    ev = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 2 * DAY)), "type": "update",
          "update": {"_meta": {"toolName": "skill"}, "rawInput": {"skill": "mine"}}}
    (s / "events.jsonl").write_text("not json \"skill\"\n" + json.dumps(ev) + "\n")
    assert not [f for f in upkeep.skill_flags()[0] if f["kind"] == "unused"]
    (s / "meta.json").write_text(json.dumps({"dir": str(tmp_path), "created": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 8 * DAY))}))
    (s / "events.jsonl").unlink()
    assert not [f for f in upkeep.skill_flags()[0] if f["kind"] == "unused"]


def test_routes(home, tmp_path, monkeypatch):
    monkeypatch.setattr(upkeep.tempfile, "gettempdir", lambda: str(tmp_path))  # never the real temp folder
    tok = "ab" * 16
    h = {"Host": f"127.0.0.1:{PORT}", "X-Luma-Token": tok}

    async def go():
        c = TestClient(TestServer(Daemon(token=tok).app()))
        await c.start_server()
        try:
            first = await (await c.get("/upkeep", headers=h)).json()
            r = await c.post("/upkeep", headers=h)
            return first, await r.json()
        finally:
            await c.close()
    first, ran = asyncio.run(go())
    assert first == {"ran": None} and "flags" in ran
