from pathlib import Path

import pytest

from lumacode import appcheck

pytestmark = pytest.mark.skipif(not Path("/Applications/Google Chrome.app").exists(), reason="needs Chrome")


def _page(tmp, name, body):
    (tmp / name).write_text(f"<!doctype html><html><head><meta charset=utf-8><title>t</title></head><body>{body}</body></html>")
    return name


def test_clean_page_ok(tmp_path):
    r = appcheck.check(_page(tmp_path, "a.html", "<p>hi</p>"), tmp_path)
    assert r["ok"], r
    assert Path(r["screenshot"]) == tmp_path / ".luma/render/a/app.png" and Path(r["screenshot"]).exists()


def test_console_error_reported(tmp_path):
    r = appcheck.check(_page(tmp_path, "b.html", "<script>console.error('boom')</script>"), tmp_path)
    assert not r["ok"] and any("boom" in e for e in r["console_errors"])


def test_external_script_blocked(tmp_path):
    r = appcheck.check(_page(tmp_path, "c.html", '<script src="https://example.com/x.js"></script>'), tmp_path)
    assert not r["ok"] and any("example.com" in f["url"] for f in r["failed_requests"])


def test_action_flow(tmp_path):
    body = ('<input id="n"><button id="go" onclick="document.getElementById(\'o\').textContent=\'Hello \'+'
            'document.getElementById(\'n\').value">Go</button><div id="o"></div>')
    acts = [{"fill": "#n", "text": "Ada"}, {"click": "#go"}, {"expect_text": "Hello Ada"}, {"reload": True},
            {"eval": "document.getElementById('o').textContent"}, {"expect_text": "never there"}]
    r = appcheck.check(_page(tmp_path, "d.html", body), tmp_path, acts)
    assert [s["ok"] for s in r["steps"]] == [True, True, True, True, True, False]
    assert r["steps"][4]["result"] == "''"


def test_swift_not_supported(tmp_path):
    (tmp_path / "Package.swift").write_text("")
    with pytest.raises(ValueError, match="not supported yet"):
        appcheck.check("Package.swift", tmp_path)
