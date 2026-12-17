"""2d steps 4-5: enabled-plugin filter, enable, placement, policy, API."""
import asyncio
import json
import shutil
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from lumacode import config, skills as sk
from lumacode.policy import Ctx, analyse_command, check_read

FIX = Path(__file__).parent / "fixtures" / "skills" / "claude"


def test_only_enabled_plugins_newest_version():
    names = {s.name for s in sk.discover(FIX)}
    assert "plug" in names            # p@m enabled, newest 1.10.0
    assert "oldonly" not in names     # only in older 1.2.0
    assert "offskill" not in names    # off@m disabled
    assert {s.name for s in sk.discover(FIX) if s.source == "plugin"} <= {"plug", "dupe"}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    return tmp_path


def _inst(name, home):
    s = next(x for x in sk.discover(FIX) if x.name == name)
    sk.install(s, home, sk.available_tools())
    return s


def test_enable_refusals(home):
    _inst("plain", home)
    assert sk.set_kinds("plain", ["write", "build"], home) == ["build", "write"]
    with pytest.raises(ValueError, match="not installed"):
        sk.set_kinds("nope", ["write"], home)
    with pytest.raises(ValueError, match="unknown kind"):
        sk.set_kinds("plain", ["bogus"], home)
    assert sk.kind_refusal(["Bash"], "research") is None
    assert sk.kind_refusal(["Grep"], "write") is None
    assert "incompatible" in sk.kind_refusal(["Task"], "build")


def test_placement(home, tmp_path):
    _inst("plain", home)
    sk.set_kinds("plain", ["write"], home)
    qh = tmp_path / "qh"
    assert sk.place(qh, home) == ["plain"] and sk.enabled("plain", home)
    assert (qh / "skills" / "plain").is_symlink() and (qh / "skills" / "plain" / "SKILL.md").is_file()
    sk.set_kinds("plain", [], home)
    assert not sk.enabled("plain", home) and sk.place(qh, home) == [] and not any((qh / "skills").iterdir())


def test_policy_skill_reads_and_scripts(home, tmp_path):
    (home / "skills" / "x").mkdir(parents=True)
    (home / "skills" / "x" / "run.py").write_text("print(1)")
    ctx = Ctx(str(tmp_path / "proj"))
    f = str(home / "skills" / "x" / "run.py")
    assert check_read(ctx, f, "/").verdict == "allow"
    for prog in ("python3", "bash", "sh", "node"):
        assert [d.verdict for d in analyse_command(ctx, f"{prog} {f}")] == ["allow"], prog
    assert "allow" != analyse_command(ctx, f"python3 {home}/other.py")[-1].verdict
    assert "allow" != analyse_command(ctx, f"python3 -c 'x' {f}")[-1].verdict


def test_api(home, monkeypatch):
    from lumacode.daemon import Daemon
    orig = sk.discover
    monkeypatch.setattr(sk, "discover", lambda *a, **k: orig(FIX, available=k.get("available", sk.HARNESS_TOOLS)))
    H = {"X-Luma-Token": "t", "Host": "127.0.0.1:7788"}

    async def go():
        c = TestClient(TestServer(Daemon(token="t").app()))
        await c.start_server()
        try:
            r = await c.get("/skills", headers=H)
            ls = {x["name"]: x for x in await r.json()}
            assert ls["plain"]["installed"] is False and "desc_tokens" in ls["plain"]
            assert (await c.post("/skills/plain/install", headers=H)).status == 200
            assert (await c.post("/skills/agenty/install", headers=H)).status == 400
            r = await c.post("/skills/plain/kinds", headers=H, json={"kinds": ["write"]})
            assert (await r.json())["kinds"] == ["write"]
            ls = {x["name"]: x for x in await (await c.get("/skills", headers=H)).json()}
            assert ls["plain"]["installed"] and ls["plain"]["kinds"] == ["write"]
            assert (await c.post("/skills/plain/update", headers=H)).status == 200
            monkeypatch.setattr(sk, "remove", lambda n, home=None, trash=None: sk.load_registry() and None)
            assert (await c.post("/skills/plain/remove", headers=H)).status == 200
        finally:
            await c.close()
    asyncio.run(go())


def test_skills_routes_live_in_skills_api(home, monkeypatch):
    """The skills routes come from lumacode/skills_api.py, and its list still answers as it did."""
    from lumacode.daemon import Daemon
    from lumacode import skills_api
    d = Daemon(token="t")
    table = {(x.method, x.resource.canonical): x.handler for x in d.app().router.routes()}
    assert table[("GET", "/skills")].__module__ == "lumacode.skills_api"
    assert table[("POST", "/skills/{name}/{action}")].__module__ == "lumacode.skills_api"

    orig = sk.discover
    monkeypatch.setattr(sk, "discover", lambda *a, **k: orig(FIX, available=k.get("available", sk.HARNESS_TOOLS)))
    ls = {x["name"]: x for x in skills_api.list_of(d)[0]}
    assert ls["plain"]["installed"] is False and "desc_tokens" in ls["plain"] and ls["plain"]["source"]
