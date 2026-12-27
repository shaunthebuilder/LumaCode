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
    assert crafts.detect("turn this into slides", ["notes.docx"]) == ["deck"]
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


def _session(home):
    d = daemon.Daemon(token="t")
    meta = {"id": "s1", "dir": str(home / "proj")}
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
    crafts.save_settings({"voice_skill": "study"}, home)
    s = _session(home)
    asyncio.run(s._run_prompt("Make a deck and write an email to Sam"))
    asyncio.run(s._run_prompt("Now a shorter email"))
    first, second = s.acp.sent
    assert first.startswith("[Harness] Craft guide for this task, from the deck skill. Follow it.\n")
    assert "from the email skill" in first and "[End of guide]" in first and "---\nname:" not in first
    assert "This is the study skill." in first and crafts.WRITE_ONCE in first and "use the draft tool instead" not in first and crafts.PASTE in first
    assert first.endswith("Make a deck and write an email to Sam")
    assert second == "Now a shorter email"
    evs = [json.loads(l) for l in s.events.read_text().splitlines()]
    users = [e["text"] for e in evs if e["type"] == "user"]
    assert users == ["Make a deck and write an email to Sam", "Now a shorter email"]
    assert [e["text"] for e in evs if e["type"] == "notice"] == ["Using the deck guide", "Using the email guide", "Using the study guide"]
    assert s.meta["crafts"] == ["deck", "email", "study"]


def test_disabled_skill_not_injected(home):
    sk.set_kinds("deck", [], home)
    s = _session(home)
    asyncio.run(s._run_prompt("Make a slide deck"))
    assert s.acp.sent == ["Make a slide deck"]


def test_settings_and_remove_api(home):
    H = {"X-Luma-Token": "t", "Host": "127.0.0.1:7788"}

    async def go():
        c = TestClient(TestServer(daemon.Daemon(token="t").app()))
        await c.start_server()
        try:
            assert await (await c.get("/settings", headers=H)).json() == {"voice_skill": None, "approvals": "auto", "second_look": True}
            assert (await (await c.post("/settings", headers=H, json={"approvals": "ask", "second_look": False})).json())["approvals"] == "ask"
            assert (await c.post("/settings", headers=H, json={"approvals": "always"})).status == 400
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


def test_named_skill_injected_first_even_when_off(home):
    sk.set_kinds("research", [], home)
    s = _session(home)
    asyncio.run(s._run_prompt("Ada wants /research and @nosuch on the slide deck"))
    asyncio.run(s._run_prompt("again @research"))
    first, second = s.acp.sent
    assert first.startswith("[Harness] The user picked the research skill.")
    assert "from the deck skill" in first
    assert second == "again @research"
    assert crafts.named_skills("path/research x@deck", home) == []


def test_named_skill_counts_toward_max(home):
    pre, picked = crafts.preamble("@study /webapp write an email and a slide deck", [], home)
    assert picked == ["study", "webapp", "design"]  # the design guide goes along with what it belongs to


def test_projects_endpoint(home, monkeypatch):
    monkeypatch.setattr(daemon, "PROJECTS_ROOT", home / "LC")
    H = {"X-Luma-Token": "t", "Host": "127.0.0.1:7788"}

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
    guide, picked = crafts.preamble("Build an arcade game", [], home=tmp_path / "home", project=str(tmp_path))
    if not picked:  # nothing enabled in an empty home: the body itself does the copying
        crafts.body("game", tmp_path / "home", str(tmp_path))
    assert (tmp_path / ".luma/kit/game.html").is_file() and (tmp_path / ".luma/kit/example.js").is_file()


PASTED = ("Please write screening feedback for Alex, to be sent to Sam on email. My view: give him the case study.\n\n"
          + "Recap: the latest policy and the proposal for the dashboard came up, with a report, an html page and a game. " * 12)


@pytest.mark.parametrize("text, files, want", [
    (PASTED, (), ["email"]),  # words in pasted material aren't the task
    ("Write an email to Sam about the deck and the latest report", (), ["email"]),
    ("Make a deck and write an email about it", (), ["deck", "email"]),
    ("Research the tides and draft an email to Sam", (), ["email", "research"]),
    ("Reply to this", ("attachments/plan.docx", "attachments/q3.xlsx"), ["email"]),
    ("Fix the totals in this", ("attachments/q3.xlsx",), ["sheet"]),
    ("Write a letter to the school", (), ["email"]),
    ("Build a small dashboard", (), ["webapp"]),
    ("Write a proposal for the museum trip", (), ["doc"]),
])
def test_guides_follow_the_ask_not_the_material(text, files, want):
    assert crafts.detect(text, files) == want


def test_without_a_folder_a_report_is_text_unless_a_word_file_is_asked_for():
    assert crafts.detect("Write a short report on tides", chat=True) == []
    assert crafts.detect("Write a report on tides as a Word document", chat=True) == ["doc"]


def test_the_voice_skill_says_how_not_what(home):
    """/my-voice used to switch the email guide off."""
    (home / "skills" / "myvoice").mkdir(parents=True)
    (home / "skills" / "myvoice" / "SKILL.md").write_text("---\nname: myvoice\ndescription: x\n---\nWrite it to a .html file.\n")
    reg = sk.load_registry(home)
    reg["myvoice"] = {"kinds": ["write"], "source": "user"}
    sk.save_registry(reg, home)
    crafts.save_settings({"voice_skill": "myvoice"}, home)
    pre, picked = crafts.preamble("Write an email to Sam in /myvoice", [], home)
    assert picked == ["myvoice", "email"] and crafts.PASTE in pre and "call the skill tool" not in pre


def test_an_email_gets_the_voice_and_its_examples_at_once(home):
    v = home / "skills" / "myvoice"
    (v / "references").mkdir(parents=True)
    (v / "SKILL.md").write_text("---\nname: myvoice\ndescription: x\n---\nBe plain.\n")
    (v / "references" / "examples.md").write_text("Like this one.")
    reg = crafts.skills.load_registry(home)
    reg["myvoice"] = {"kinds": ["write"], "source": "user"}
    crafts.skills.save_registry(reg, home)
    crafts.save_settings({"voice_skill": "myvoice"}, home)
    pre, picked = crafts.preamble("Draft a reply to Sam", [], home)
    assert picked == ["email", "myvoice"] and "Like this one." in pre and crafts.WRITE_ONCE in pre and "call the skill tool" not in pre
    assert crafts.preamble("Draft a reply to Ana", picked, home) == ("", [])
    pre, picked = crafts.preamble("Make a deck on sales", [], home)
    assert "call the skill tool with name myvoice" in pre and "myvoice" not in picked


@pytest.mark.parametrize("ask, want", [
    ("Make a one-page poster for our lift about the bins", ["poster"]),
    ("Design a flyer for the school fair", ["poster"]),
    ("Make a simple tea timer for my phone", ["webapp"]),
    ("Make one slide that shows why crows are the weirdest animal", ["showcase"]),
    ("Make a slide on the customer animals survey for the board", ["deck"]),
    ("What is a certificate of deposit?", ["poster"][:0]),
])
def test_small_everyday_things_get_the_right_guide(ask, want):
    assert crafts.detect(ask) == want


def test_every_built_in_guide_is_switched_on():
    assert {p.parent.name for p in sk.BUILTIN.glob("*/SKILL.md")} == set(sk.BUILTIN_KINDS) and all(sk.BUILTIN_KINDS.values())
    assert set(crafts.ORDER) == set(sk.BUILTIN_KINDS)


@pytest.mark.parametrize("ask, close", [("Write a WhatsApp message to an old friend who moved away", True), ("Write an email to my wife's client about the budget", True),
                                        ("Reply to the supplier", False)])
def test_who_counts_as_close(ask, close):
    assert bool(crafts._CLOSE.search(ask)) == close
