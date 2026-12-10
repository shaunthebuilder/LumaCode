import socket

import pytest

from lumacode import web

PUBLIC = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://10.0.0.1/x", "http://169.254.169.254/latest/meta-data",
                                 "http://localhost:8080/", "file:///etc/passwd", "ftp://example.com/"])
def test_refuses_private_and_bad_schemes(url):
    with pytest.raises(ValueError):
        web.fetch(url, opener=lambda u: pytest.fail("should not open"))


def test_refuses_redirect_into_private(monkeypatch):
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, *a, **k: PUBLIC if h == "public.test" else real(h, *a, **k))
    calls = []
    def opener(u):
        calls.append(u)
        return 302, {"Location": "http://10.0.0.1/admin"}, b""
    with pytest.raises(ValueError, match="non-public"):
        web.fetch("http://public.test/", opener=opener)
    assert calls == ["http://public.test/"]


def test_fetch_follows_public_redirect_and_selects(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: PUBLIC)
    filler = " ".join(f"Unrelated filler sentence number {i} about gardening." for i in range(60))
    page = (f"<html><head><title>Release notes</title></head><body><article><p>{filler}</p>"
            "<p>Python 3.13 was released on 7 October 2024 with a new interactive interpreter.</p>"
            f"<p>{filler}</p></article></body></html>")
    def opener(u):
        if u.endswith("/old"):
            return 301, {"location": "/new"}, b""
        return 200, {}, page.encode()
    r = web.fetch("https://public.test/old", query="python 3.13 released", opener=opener)
    assert r["url"] == "https://public.test/new"
    assert r["text"].startswith(web.PREFIX)
    first = r["text"].split("\n", 1)[1].split("\n\n")[0]
    assert "3.13" in first and len(r["text"]) <= web.MAX_CHARS + 200


def test_bm25_picks_passage_with_terms():
    ps = ["The cat sat on the mat.", "Tavily search API pricing and limits explained.", "Weather is sunny today."]
    sc = web.bm25("search api pricing", ps)
    assert max(range(3), key=lambda i: sc[i]) == 1


def test_search_uses_ddgs_without_key(monkeypatch):
    monkeypatch.setattr(web, "_KEY", [None])
    class Fake:
        def __init__(self, timeout=None): pass
        def text(self, q, max_results=6, backend=None):
            return [{"title": "T", "href": f"https://x.test/{i}", "body": "snip"} for i in range(10)]
    import ddgs
    monkeypatch.setattr(ddgs, "DDGS", Fake)
    r = web.search("q", 3)
    assert len(r) == 3 and r[0] == {"title": "T", "url": "https://x.test/0", "snippet": "snip"}


def test_search_skips_engines_with_relative_links(monkeypatch):
    monkeypatch.setattr(web, "_KEY", [None])
    calls = []
    class Fake:
        def __init__(self, timeout=None): pass
        def text(self, q, max_results=6, backend=None):
            calls.append(backend)
            if backend == "yahoo":
                raise RuntimeError("No results found.")
            if backend == "yandex":
                return [{"title": "R", "href": "/go/v1/abc", "body": ""}]
            return [{"title": "A", "href": "https://a.test/" + backend, "body": "s"}]
    import ddgs
    monkeypatch.setattr(ddgs, "DDGS", Fake)
    r = web.search("q", 2)
    assert [x["url"] for x in r] == ["https://a.test/startpage", "https://a.test/mojeek"]
    assert calls[:4] == ["yahoo", "yandex", "startpage", "mojeek"]
