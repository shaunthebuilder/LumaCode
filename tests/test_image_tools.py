import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from lumacode import config, crafts, daemon, mcp_http, ocr
from lumacode import skills as sk


# 1. HEIC decodes to a real picture inside the srt sandbox

@pytest.mark.skipif(sys.platform != "darwin" or not daemon.SRT.exists() or not shutil.which("sips"),
                    reason="needs macOS, srt and sips")
def test_heic_converts_non_black_under_srt(tmp_path, monkeypatch):
    from PIL import Image, ImageStat
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    png = tmp_path / "two.png"
    im = Image.new("RGB", (64, 48), (230, 40, 40))
    im.paste((30, 60, 220), (32, 0, 64, 48))
    im.save(png)
    heic = tmp_path / "two.heic"
    subprocess.run(["sips", "-s", "format", "heic", str(png), "--out", str(heic)], capture_output=True)
    if not heic.exists():
        pytest.skip("sips can't write HEIC here")
    fake = SimpleNamespace(dir=tmp_path, d=SimpleNamespace(policy={"network": {"allowed_domains": []}}, webproxy=None),
                           meta={"dir": str(tmp_path), "kind": "build"})
    settings = daemon.Session._srt_settings(fake)
    assert json.loads(settings.read_text())["network"]["allowMachLookup"] == ["com.apple.coremedia.videodecoder"]
    out = tmp_path / "two.jpg"
    subprocess.run([str(daemon.SRT), "--settings", str(settings), "--", "sips", "-s", "format", "jpeg",
                    str(heic), "--out", str(out)], capture_output=True, timeout=60)
    assert out.exists()
    assert max(ImageStat.Stat(Image.open(out).convert("RGB")).stddev) > 5


# 2. ocr_images

def test_ocr_images_contained_and_expands_folders(tmp_path, monkeypatch):
    (tmp_path / "pics").mkdir()
    (tmp_path / "pics" / "a.png").write_bytes(b"x")
    (tmp_path / "pics" / "notes.md").write_text("no")
    (tmp_path / "b.jpg").write_bytes(b"x")

    def fake(paths):
        for p in paths:
            p.with_name(p.name + ".txt").write_text("one\ntwo\n")
        return list(paths)
    monkeypatch.setattr(ocr, "add_sidecars", fake)
    r = mcp_http.ocr_images(str(tmp_path), ["pics", "b.jpg"])
    assert [x["image"] for x in r["results"]] == ["pics/a.png", "b.jpg"]
    assert r["results"][0] == {"image": "pics/a.png", "text_file": "pics/a.png.txt", "lines": 2}
    assert "outside the sandbox" in r["hint"]
    for bad in ("../x.png", "/etc/hosts", "pics/../../y"):
        with pytest.raises(ValueError):
            mcp_http.ocr_images(str(tmp_path), [bad])


def test_image_tools_offered_for_write_and_build():
    for kind in ("write", "build"):
        assert "ocr_images" in mcp_http.MCP_BY_KIND[kind] and "ingest_photos" in mcp_http.MCP_BY_KIND[kind]
    assert "ocr_images" not in mcp_http.MCP_BY_KIND["research"]


# 3. ingest_photos

def _fake_script(tmp_path, body):
    s = tmp_path / "skill" / "scripts" / "ingest.py"
    s.parent.mkdir(parents=True)
    s.write_text(body)
    return s


def test_ingest_photos_runs_script(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    (proj / "photos").mkdir(parents=True)
    s = _fake_script(tmp_path, "import sys, pathlib\nout = pathlib.Path(sys.argv[sys.argv.index('--out') + 1])\n"
                               "out.mkdir(parents=True)\n(out / 'pages.md').write_text('# Page 1\\nhi\\n# Page 2\\nyo\\n')\n"
                               "(out / 'anchors.json').write_text('{}')\n")
    monkeypatch.setattr(mcp_http, "lm_ingest_script", lambda: s)
    r = mcp_http.ingest_photos(str(proj), ["photos"])
    assert r == {"pages": 2, "pages_md": "ingest/pages.md", "anchors": "ingest/anchors.json"}
    with pytest.raises(ValueError):
        mcp_http.ingest_photos(str(proj), ["photos"], out="../elsewhere")
    with pytest.raises(ValueError):
        mcp_http.ingest_photos(str(proj), ["../skill"])


def test_ingest_photos_failure_returns_stderr(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "a.jpg").write_bytes(b"x")
    s = _fake_script(tmp_path, "import sys\nfor i in range(30): print('line', i, file=sys.stderr)\nsys.exit(3)\n")
    monkeypatch.setattr(mcp_http, "lm_ingest_script", lambda: s)
    r = mcp_http.ingest_photos(str(proj), ["a.jpg"])
    assert "exit 3" in r["error"] and r["stderr"].splitlines() == [f"line {i}" for i in range(10, 30)]


def test_ingest_photos_hidden_without_skill(monkeypatch):
    monkeypatch.setattr(mcp_http, "lm_ingest_script", lambda: None)
    assert "ingest_photos" not in [d["name"] for d in mcp_http.tool_defs("write")]
    assert "ocr_images" in [d["name"] for d in mcp_http.tool_defs("write")]


# 4. ensure_adapted

def test_ensure_adapted_copies_and_overwrites(tmp_path):
    orig = tmp_path / "claude" / "skills" / "learning-material"
    (orig / "scripts").mkdir(parents=True)
    (orig / "SKILL.md").write_text("---\nname: learning-material\ndescription: x\n---\noriginal\n")
    (orig / "scripts" / "ingest.py").write_text("print(1)\n")
    home = tmp_path / "data"
    assert sk.ensure_adapted(home, tmp_path / "claude") == ["learning-material"]
    dest = home / "skills-adapted" / "learning-material"
    assert (dest / "scripts" / "ingest.py").is_file()
    text = (dest / "SKILL.md").read_text()
    assert "ingest_photos" in text and "escalated" not in text and "Codex" not in text
    assert sk.ensure_adapted(home, tmp_path / "claude") == []
    assert sk.ensure_adapted(tmp_path / "other", tmp_path / "nowhere") == []



def test_ensure_adapted_refreshes_stale_installed_copy(tmp_path):
    orig = tmp_path / "claude" / "skills" / "learning-material"
    (orig / "scripts").mkdir(parents=True)
    (orig / "SKILL.md").write_text("---\nname: learning-material\ndescription: x\n---\noriginal\n")
    (orig / "scripts" / "ingest.py").write_text("print(1)\n")
    home = tmp_path / "data"
    sk.ensure_adapted(home, tmp_path / "claude")
    sk.install(sk.load_skill(home / "skills-adapted" / "learning-material", "user", skill_md_only=True), home)
    reg = sk.load_registry(home); reg["learning-material"]["kinds"] = ["build"]; sk.save_registry(reg, home)
    import os, time
    (orig / "scripts" / "answers.py").write_text("print(2)\n")
    later = time.time() + 5
    os.utime(orig / "scripts" / "answers.py", (later, later))
    assert sk.ensure_adapted(home, tmp_path / "claude") == ["learning-material"]
    assert (home / "skills" / "learning-material" / "scripts" / "answers.py").is_file()
    assert sk.load_registry(home)["learning-material"]["kinds"] == ["build"]


# 5. routing

@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    sk.ensure_builtins(tmp_path)
    src = tmp_path / "src" / "learning-material"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text("---\nname: learning-material\ndescription: study notes and quizzes\n---\nBuild notes.\n")
    sk.install(sk.load_skill(src, "user", sk.available_tools()), tmp_path, sk.available_tools())
    return tmp_path


def test_learning_material_named_beats_study(home):
    for text in ("/learning-material make study notes and a quiz on coasts",
                 "use learning-material to make a study guide and quiz"):
        assert crafts.named_skills(text, home) == ["learning-material"]
        pre, picked = crafts.preamble(text, "build", [], home)
        assert picked == ["learning-material"]
        assert "picked the learning-material skill" in pre


def test_discover_uses_luma_adapted_copy_and_scans_only_its_skill_md(tmp_path, monkeypatch):
    from lumacode import skills, config
    ch, data, ours = tmp_path / "claude", tmp_path / "data", tmp_path / "ours"
    orig = ch / "skills" / "lm"
    (orig / "scripts").mkdir(parents=True)
    (orig / "SKILL.md").write_text("---\nname: lm\ndescription: d\n---\nUse the Artifact tool and ToolSearch.\n")
    (orig / "scripts" / "build.py").write_text("# publishes with the Artifact tool via ToolSearch\n")
    (ours / "lm").mkdir(parents=True)
    (ours / "lm" / "SKILL.md").write_text("---\nname: lm\ndescription: d\n---\nRun scripts/build.py with Bash.\n")
    monkeypatch.setattr(config, "DATA", data)
    monkeypatch.setattr(skills, "ADAPTED", ours)
    assert skills.ensure_adapted(home=data, claude_home=ch) == ["lm"]
    s = {x.name: x for x in skills.discover(claude_home=ch)}["lm"]
    assert s.path == str(data / "skills-adapted" / "lm") and "Artifact" not in s.missing and s.verdict != "incompatible"
