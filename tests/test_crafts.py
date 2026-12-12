import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from lumacode import config, crafts, daemon, skills as sk


def test_detect():
    assert crafts.detect("Make a 10-slide deck for the board") == ["deck"]
    assert crafts.detect("draft a reply to Sam", ["thread.txt"]) == ["email"]
    assert crafts.detect("build a quiz for grade 6") == ["study"]
    assert crafts.detect("a SwiftUI menubar app") == ["macapp"]
    assert crafts.detect("turn this into slides", ["notes.docx"]) == ["deck", "doc"]
    assert crafts.detect("research the latest MLX release and cite sources") == ["research"]
    assert "research" not in crafts.detect("report a bug in the parser")
    assert crafts.detect("fix the failing unit test") == []
    assert crafts.detect("slideshow") == []


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(daemon, "SESSIONS", tmp_path / "sessions")
    sk.ensure_builtins(tmp_path)
    return tmp_path


def test_builtins_install_keep_user_kinds(home):
    reg = sk.load_registry(home)
    assert reg["deck"]["kinds"] == ["write"] and reg["study"]["kinds"] == ["build"]
    assert reg["research"]["kinds"] == ["research"] and reg["deck"]["source"] == "builtin"
    sk.set_kinds("deck", [], home)
    reg = sk.load_registry(home); reg["deck"]["source_hash"] = "stale"; sk.save_registry(reg, home)
    assert sk.ensure_builtins(home) == ["deck"]
    assert sk.load_registry(home)["deck"]["kinds"] == []
    assert sk.ensure_builtins(home) == []
    with pytest.raises(ValueError, match="built-in"):
        sk.remove("deck", home)


class FakeAcp:
    alive = True

    def __init__(self):
        self.sent = []

    async def request(self, method, params):
        self.sent.append(params["prompt"][0]["text"])
        return {"stopReason": "end_turn"}


def _session(home, kind):
    d = daemon.Daemon(token="t")
    meta = {"id": "s1", "dir": str(home / "proj"), "kind": kind}
    (home / "proj").mkdir(exist_ok=True)
    (home / "sessions" / "s1").mkdir(parents=True, exist_ok=True)
    s = daemon.Session(d, meta)
    s.acp, s.acp_sid = FakeAcp(), "a1"

    async def noop(*a, **k):
        return None
    s.ensure_acp = noop
    s.wait_mcp = noop
    return s


def test_injection_once_per_session(home):
    crafts.save_settings({"voice_skill": "email"}, home)
    s = _session(home, "write")
    asyncio.run(s._run_prompt("Write an email to Sam about the deck"))
    asyncio.run(s._run_prompt("Now a shorter email"))
    first, second = s.acp.sent
    assert first.startswith("[Harness] Craft guide for this task, from the deck skill. Follow it.\n")
    assert "from the email skill" in first and "[End of guide]" in first and "---\nname:" not in first
    assert "call the skill tool with name email" in first
    assert first.endswith("Write an email to Sam about the deck")
    assert second == "Now a shorter email"
    evs = [json.loads(l) for l in s.events.read_text().splitlines()]
    users = [e["text"] for e in evs if e["type"] == "user"]
    assert users == ["Write an email to Sam about the deck", "Now a shorter email"]
    assert [e["text"] for e in evs if e["type"] == "notice"] == ["Using the deck guide", "Using the email guide"]
    assert s.meta["crafts"] == ["deck", "email"]


def test_disabled_kind_not_injected(home):
    s = _session(home, "build")
    asyncio.run(s._run_prompt("Make a slide deck"))
    assert s.acp.sent == ["Make a slide deck"]


def test_settings_and_remove_api(home):
    H = {"X-Luma-Token": "t", "Host": "127.0.0.1:7788"}

    async def go():
        c = TestClient(TestServer(daemon.Daemon(token="t").app()))
        await c.start_server()
        try:
            assert await (await c.get("/settings", headers=H)).json() == {"voice_skill": None}
            r = await c.post("/settings", headers=H, json={"voice_skill": "myvoice"})
            assert (await r.json())["voice_skill"] == "myvoice"
            assert (await (await c.get("/settings", headers=H)).json())["voice_skill"] == "myvoice"
            assert (await c.post("/settings", headers=H, json={"bogus": 1})).status == 400
            assert (await c.post("/settings", headers=H, json=[1])).status == 400
            assert (await c.get("/settings", headers={"Host": "127.0.0.1:7788"})).status in (401, 403)
            r = await c.post("/skills/deck/remove", headers=H)
            assert r.status == 400 and "built-in" in (await r.json())["error"]
        finally:
            await c.close()
    asyncio.run(go())


def test_named_skill_injected_first_any_kind(home):
    sk.set_kinds("research", [], home)
    s = _session(home, "build")
    asyncio.run(s._run_prompt("Ada wants /research and @nosuch on the slide deck"))
    asyncio.run(s._run_prompt("again @research"))
    first, second = s.acp.sent
    assert first.startswith("[Harness] The user picked the research skill.")
    assert "from the deck skill" not in first  # deck not enabled for build
    assert second == "again @research"
    assert crafts.named_skills("path/research x@deck", home) == []


def test_named_skill_counts_toward_max(home):
    pre, picked = crafts.preamble("@study /webapp write an email and a slide deck", "write", [], home)
    assert picked == ["study", "webapp"]


def test_projects_endpoint_and_named_kind(home, monkeypatch):
    monkeypatch.setattr(daemon, "PROJECTS_ROOT", home / "LC")
    H = {"X-Luma-Token": "t", "Host": "127.0.0.1:7788"}

    async def boom(*a, **k):
        raise AssertionError("model should not be asked")
    monkeypatch.setattr(daemon.kinds, "pick", boom)

    async def go():
        c = TestClient(TestServer(daemon.Daemon(token="t").app()))
        await c.start_server()
        try:
            r = await c.post("/projects", headers=H, json={"name": "Quarterly review deck!"})
            assert r.status in (200, 201) and (await r.json()) == {"dir": str(home / "LC" / "quarterly-review-deck")}
            r = await c.post("/projects", headers=H, json={"name": "Quarterly  review deck"})
            assert (await r.json())["dir"].endswith("quarterly-review-deck-2")
            r = await c.post("/projects", headers=H, json={"name": "!!!"})
            assert (await r.json())["dir"].endswith("/project")
            assert (await c.post("/projects", headers=H, json={"name": "  "})).status == 400
            r = await c.post("/sessions", headers=H, json={"dir": str(home / "LC" / "project"), "request": "Sam needs /research on tides"})
            assert (await r.json())["kind"] == "research"
            ls = await (await c.get("/skills", headers=H)).json()
            deck = next(x for x in ls if x["name"] == "deck")
            assert deck["enabled"] is True and set(deck["allowed_kinds"]) <= {"write", "build", "research"} and deck["allowed_kinds"]
        finally:
            await c.close()
    asyncio.run(go())


def test_fresh_install_on_by_default(home, tmp_path):
    src = tmp_path / "src" / "tidy"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text("---\nname: tidy\ndescription: Tidy notes for Ada\n---\nBe tidy.\n")
    s = sk.load_skill(src, "user")
    sk.install(s, home)
    kinds = sk.load_registry(home)["tidy"]["kinds"]
    assert kinds and set(kinds) <= {"write", "build", "research"}
    sk.set_kinds("tidy", ["write"], home)
    sk.install(s, home)
    assert sk.load_registry(home)["tidy"]["kinds"] == ["write"]


def test_game_guide_brings_its_kit_into_the_project(tmp_path):
    guide, picked = crafts.preamble("Build an arcade game", "build", [], home=tmp_path / "home", project=str(tmp_path))
    if not picked:  # nothing enabled in an empty home: the body itself does the copying
        crafts.body("game", tmp_path / "home", str(tmp_path))
    assert (tmp_path / ".luma/kit/game.html").is_file() and (tmp_path / ".luma/kit/example.js").is_file()
