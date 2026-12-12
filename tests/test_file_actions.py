"""exists / render / apps endpoints and open-with-app on the daemon."""
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

from lumacode import daemon as dmod
from lumacode.office import deck as office_deck
from tests.test_preview import H, call, daemon_with

APPS = {"default": {"name": "Keynote", "path": "/Applications/Keynote.app"},
        "apps": [{"name": "Keynote", "path": "/Applications/Keynote.app"},
                 {"name": "Microsoft PowerPoint", "path": "/Applications/Microsoft PowerPoint.app"}]}


def setup(tmp_path):
    d = daemon_with(tmp_path)
    proj = Path(d.sessions["s1"].meta["dir"]).resolve()
    (proj / "sub dir").mkdir()
    (proj / "sub dir/a b.pptx").write_bytes(b"x")
    (proj / "notes.txt").write_text("hi")
    return d, proj


def post(d, url, body):
    async def fn(c):
        r = await c.post(url, json=body, headers=H)
        return r.status, await r.json()
    return call(d.app(), fn)


def test_exists(tmp_path):
    d, proj = setup(tmp_path)
    deck = str(proj / "sub dir/a b.pptx")
    ins = ["notes.txt", deck, "file://" + quote(deck), "../secret.txt", str(tmp_path / "secret.txt"),
           "missing.txt", "sub dir", "link.txt"]
    st, j = post(d, "/sessions/s1/exists", {"paths": ins})
    assert st == 200
    assert j["found"] == {"notes.txt": str(proj / "notes.txt"), deck: deck, "file://" + quote(deck): deck}


def test_render(tmp_path, monkeypatch):
    d, proj = setup(tmp_path)
    assert post(d, "/sessions/s1/render", {"path": "notes.txt"})[0] == 400
    assert post(d, "/sessions/s1/render", {"path": "../secret.txt"})[0] == 400
    png = proj / ".luma/render/deck/slide-01.png"
    seen = []
    monkeypatch.setattr(office_deck, "render", lambda p, root=None, **k: seen.append(p) or {"pdf": "x", "pngs": [str(png)]})
    st, j = post(d, "/sessions/s1/render", {"path": "sub dir/a b.pptx"})
    assert st == 200 and j == {"ok": True, "kind": "pptx", "pngs": [str(png)]} and len(seen) == 1

    def boom(*a, **k):
        raise ValueError("soffice not found")
    monkeypatch.setattr(office_deck, "render", boom)
    assert post(d, "/sessions/s1/render", {"path": "sub dir/a b.pptx"}) == (200, {"ok": False, "error": "soffice not found"})


def test_apps(tmp_path, monkeypatch):
    d, proj = setup(tmp_path)
    monkeypatch.setattr(dmod.apps, "list_apps", lambda p: APPS)

    async def fn(c):
        r = await c.get("/sessions/s1/apps", params={"path": "sub dir/a b.pptx"}, headers=H)
        r2 = await c.get("/sessions/s1/apps", params={"path": "../secret.txt"}, headers=H)
        return r.status, await r.json(), r2.status
    st, j, st2 = call(d.app(), fn)
    assert st == 200 and j == APPS and st2 == 400


def test_open_with_app(tmp_path, monkeypatch):
    d, proj = setup(tmp_path)
    monkeypatch.setattr(dmod.apps, "list_apps", lambda p: APPS)
    calls = []
    monkeypatch.setattr(dmod.subprocess, "run", lambda argv, **k: calls.append(argv) or SimpleNamespace(returncode=0))
    ppt = "/Applications/Microsoft PowerPoint.app"
    assert post(d, "/sessions/s1/open", {"path": "sub dir/a b.pptx", "app": ppt}) == (200, {"ok": True})
    assert calls == [["open", "-a", ppt, str(proj / "sub dir/a b.pptx")]]
    for bad in ("/Applications/Calculator.app", "/bin/sh"):
        assert post(d, "/sessions/s1/open", {"path": "sub dir/a b.pptx", "app": bad}) == \
            (400, {"ok": False, "error": "app not offered for this file"})
    assert len(calls) == 1


def test_text(tmp_path):
    d, proj = setup(tmp_path)
    (proj / "big.md").write_text("x" * (200 * 1024 + 5))

    def get(path):
        async def fn(c):
            r = await c.get("/sessions/s1/text?path=" + quote(path), headers=H)
            return r.status, await r.json()
        return call(d.app(), fn)
    assert get("notes.txt") == (200, {"text": "hi", "truncated": False})
    st, j = get("big.md")
    assert st == 200 and j["truncated"] and len(j["text"]) == 200 * 1024
    assert get("../secret.txt")[0] == 404
