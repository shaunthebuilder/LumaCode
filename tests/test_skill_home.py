"""Skills with a fixed home folder (the news skill's ~/News) work inside the project folder."""
import json
from pathlib import Path

from lumacode import crafts, skills

SCRIPT = '''import os
HOME = os.path.expanduser(os.environ.get("NEWS_HOME", "~/News"))
FEED = "https://feeds.bbci.co.uk/news/rss.xml"
DOC = "http://localhost:8000/x"
'''
SKILL = "---\nname: news\ndescription: daily news\n---\nAll files live in `~/News`. Read `~/News/reader.md`.\n"


def _install(home: Path, kinds):
    d = home / "skills" / "news"
    (d / "scripts").mkdir(parents=True)
    (d / "SKILL.md").write_text(SKILL)
    (d / "scripts" / "news.py").write_text(SCRIPT)
    (home / "skills.json").write_text(json.dumps({"news": {"source": "user", "kinds": kinds}}))
    return d


def test_home_vars_and_hosts(tmp_path):
    d = _install(tmp_path, ["write"])
    assert skills.home_vars(d) == {"NEWS_HOME": "~/News"}
    assert skills.skill_hosts(d) == {"feeds.bbci.co.uk"}


def test_named_skill_gets_env_and_hosts_in_any_kind(tmp_path):
    _install(tmp_path, ["research"])
    assert skills.project_env("/p", "write", tmp_path) == {}
    assert skills.project_env("/p", "write", tmp_path, named=["news"]) == {"NEWS_HOME": "/p"}
    assert skills.project_hosts("write", tmp_path, named=["news"]) == ["feeds.bbci.co.uk"]


def test_place_rewrites_skill_md_to_project(tmp_path):
    _install(tmp_path, ["write"])
    qh = tmp_path / "qh"
    proj = tmp_path / "proj"
    proj.mkdir()
    assert skills.place(qh, "write", tmp_path, project=str(proj)) == ["news"]
    md = (qh / "skills" / "news" / "SKILL.md").read_text()
    assert "~/News" not in md and f"`{proj}/reader.md`" in md
    assert (qh / "skills" / "news" / "scripts").is_symlink()


def test_guide_seeds_settings_but_never_secrets(tmp_path, monkeypatch):
    _install(tmp_path, ["write"])
    fake_home = tmp_path / "home"
    (fake_home / "News").mkdir(parents=True)
    (fake_home / "News" / "reader.md").write_text("keywords: AI")
    (fake_home / "News" / ".telegram.json").write_text('{"token": "x"}')
    monkeypatch.setenv("HOME", str(fake_home))
    proj = tmp_path / "proj"
    proj.mkdir()
    out, picked = crafts.preamble("Get me the /news", "write", [], tmp_path, project=str(proj))
    assert picked == ["news"]
    assert (proj / "reader.md").read_text() == "keywords: AI"
    assert not (proj / ".telegram.json").exists()
    assert "~/News" not in out and str(proj) in out and "don't load it" in out
