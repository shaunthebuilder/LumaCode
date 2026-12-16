"""The fence round trial runs, and reading what the tests and tasks say. No model needed."""
import asyncio
import os
import time
from pathlib import Path

import pytest

from lumacode.improve import trial

alone = pytest.mark.skipif(bool(os.environ.get("LUMA_FENCED")), reason="a fence can't start inside another")


def go(coro):
    return asyncio.run(coro)


@pytest.fixture
def copy(tmp_path):
    """A tiny stand-in for a copy of LumaCode."""
    def make(name, value):
        d = tmp_path / name
        (d / "tests").mkdir(parents=True)
        (d / "thing.py").write_text(f"VALUE = {value}\n")
        (d / "tests" / "test_thing.py").write_text("import thing\n\ndef test_big():\n    assert thing.VALUE > 5\n\ndef test_there():\n    assert thing.VALUE\n")
        (d / "tests" / "test_other.py").write_text("def test_ok():\n    assert True\n")
        return d
    return make


@alone
def test_fence_keeps_writes_and_logins_in(tmp_path):
    inside, outside = tmp_path / "ok.txt", Path.home() / ".luma-fence-test"
    rc, _ = go(trial.run(["/usr/bin/touch", inside], tmp_path, [tmp_path]))
    assert rc == 0 and inside.exists()
    try:
        rc, text = go(trial.run(["/usr/bin/touch", outside], tmp_path, [tmp_path]))
        assert rc != 0 and not outside.exists(), text
    finally:
        outside.unlink(missing_ok=True)
    rc, text = go(trial.run(["/bin/ls", str(Path.home() / "Library" / "Keychains")], tmp_path, [tmp_path]))
    assert rc != 0 and "not permitted" in text


def test_secrets_stay_out_of_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "x")
    monkeypatch.setenv("LUMACODE_HOME", "/elsewhere")
    env = trial.environment(tmp_path)
    assert "SOME_API_KEY" not in env and "LUMACODE_HOME" not in env and env["PYTHONPATH"] == str(tmp_path)


@alone
def test_stop_ends_what_runs(tmp_path):
    async def both():
        job = asyncio.ensure_future(trial.run(["/bin/sleep", "30"], tmp_path, [tmp_path]))
        while not trial.RUNNING:
            await asyncio.sleep(0.05)
        trial.stop()
        return await job
    t0 = time.monotonic()
    rc, _ = go(both())
    assert rc == -15 and time.monotonic() - t0 < 4 and not trial.RUNNING


@alone
def test_too_long_is_cut(tmp_path):
    rc, text = go(trial.run(["/bin/sleep", "30"], tmp_path, [tmp_path], timeout=0.5))
    assert rc == -9 and "timed out" in text


@alone
def test_results_flips_and_what_a_change_touches(copy):
    old, new = copy("old", 3), copy("new", 9)
    r = go(trial.tests(old))
    assert r["failed"] == ["tests.test_thing::test_big"] and r["passed"] == 2 and not r["broken"]
    assert "VALUE" in r["tails"]["tests.test_thing::test_big"]
    assert go(trial.flips(old, new, ["tests/test_thing.py"])) == ["tests.test_thing::test_big"]
    assert trial.affected(new, ["thing.py"]) == ["tests/test_thing.py"]
    (new / "tests" / "test_thing.py").write_text("import nothing_like_it\n")
    r = go(trial.tests(new, ["tests/test_thing.py"]))
    assert r["failed"] or r["broken"]


def test_measures():
    call = {"prompt_tokens": 100, "cached_tokens": 80, "completion_tokens": 10, "reread_tokens": 2}
    res = [{"checks": [{"ok": True}, {"ok": False}], "metrics": {"wall_s": 10.04}, "calls": [{**call, "ttft_s": 1.0}, {**call, "ttft_s": 3.0}]},
           {"checks": [{"ok": True}], "metrics": {"wall_s": 5}, "calls": [{**call, "ttft_s": 2.0}]}]
    assert trial.measures(res) == {"checks_passed": 2, "checks": 3, "wall_s": 15.0, "calls": 3, "out_tokens": 30, "reread_tokens": 6, "read_tokens": 60,
                                   "cached": 0.8, "first_word_s": 2.0}


def test_trial_home_leaves_out_what_is_private(tmp_path, monkeypatch):
    live = tmp_path / "live"
    (live / "sessions").mkdir(parents=True)
    (live / "api.token").write_text("secret")
    (live / "profile.md").write_text("# me")
    (live / "settings.json").write_text('{"cloud": [1], "browser": {"signed_in": true}, "models": [{"id": "m", "effort": "high", "sampling": {"top_p": 1}}]}')
    monkeypatch.setattr(trial.config, "DATA", live)
    trial.trial_home(tmp_path / "t", {"id": "m", "sampling": {"temperature": 0.5}})
    import json
    s = json.loads((tmp_path / "t" / "settings.json").read_text())
    assert s == {"models": [{"id": "m", "effort": "high", "sampling": {"top_p": 1, "temperature": 0.5}}]}
    assert sorted(os.listdir(tmp_path / "t")) == ["profile.md", "settings.json"]


def test_a_page_is_photographed_in_use(tmp_path):
    """An empty list says nothing about a page's design, so the picture shows it filled, wide and narrow."""
    from PIL import Image
    (tmp_path / "p.html").write_text("""<body style="margin:0;background:#fff"><form onsubmit="const d=document.createElement('div');d.style='height:60px;background:#f00';
d.textContent=this.t.value;document.body.append(d);this.reset();return false"><input type=text name=t><button>Add</button></form></body>""")
    trial.used(tmp_path / "p.html", tmp_path / "out.png")
    im = Image.open(tmp_path / "out.png").convert("RGB")
    assert im.width == 1280 + 24 + 390
    red = sum(n for n, c in im.getcolors(1 << 24) if c == (255, 0, 0))
    assert red > 4 * 60 * 1280 * 0.8  # all four entries are on it
