import json
import shutil
import socket
from pathlib import Path

import pytest

from lumacode import web

PUBLIC = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]
REPORT = Path(__file__).resolve().parent.parent / "eval/battery/fixtures/attachments/report.pdf"
HAS_PDFTOTEXT = bool(shutil.which("pdftotext") or Path("/opt/homebrew/bin/pdftotext").exists())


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


@pytest.mark.skipif(not HAS_PDFTOTEXT, reason="needs pdftotext")
def test_fetch_reads_a_pdf_as_text(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: PUBLIC)
    body = REPORT.read_bytes()
    r = web.fetch("https://public.test/report.pdf", query="routing pilot delivery days",
                  opener=lambda u: (200, {"Content-Type": "application/pdf"}, body))
    assert r["text"].startswith(web.PREFIX)
    assert "delivery time" in r["text"] and "\x0c" not in r["text"] and "obj" not in r["text"][:200]
    assert len(r["text"]) <= web.MAX_CHARS + 200


def test_a_pdf_with_no_text_says_so(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: PUBLIC)
    monkeypatch.setattr(web.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout=b"", stderr=b"no text"))
    with pytest.raises(ValueError, match="no readable text"):
        web.fetch("https://public.test/x.pdf", opener=lambda u: (200, {}, b"%PDF-1.7 scanned page"))


def test_bm25_picks_passage_with_terms():
    ps = ["The cat sat on the mat.", "Tavily search API pricing and limits explained.", "Weather is sunny today."]
    sc = web.bm25("search api pricing", ps)
    assert max(range(3), key=lambda i: sc[i]) == 1


def test_search_uses_ddgs_without_key(monkeypatch):
    monkeypatch.setattr(web, "_found", lambda: None)
    class Fake:
        def __init__(self, timeout=None): pass
        def text(self, q, max_results=6, backend=None):
            return [{"title": "T", "href": f"https://x.test/{i}", "body": "snip"} for i in range(10)]
    import ddgs
    monkeypatch.setattr(ddgs, "DDGS", Fake)
    r = web.search("q", 3)
    assert len(r) == 3 and r[0] == {"title": "T", "url": "https://x.test/0", "snippet": "snip"}


def test_search_skips_engines_with_relative_links(monkeypatch):
    monkeypatch.setattr(web, "_found", lambda: None)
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
    from ddgs import engines
    monkeypatch.setitem(engines.ENGINES, "text", {b: object for b in web.ENGINES})  # pin: ddgs build may drop yandex
    monkeypatch.setattr(ddgs, "DDGS", Fake)
    r = web.search("q", 2)
    assert [x["url"] for x in r] == ["https://a.test/startpage", "https://a.test/mojeek"]
    assert calls[:4] == ["yahoo", "yandex", "startpage", "mojeek"]


def test_ddgs_tries_only_supported_engines_and_skips_recent_failures(monkeypatch):
    monkeypatch.setattr(web, "_found", lambda: None)
    import ddgs
    from ddgs import engines
    monkeypatch.setitem(engines.ENGINES, "text", {"yahoo": object, "mojeek": object, "brave": object})
    monkeypatch.setattr(web, "_FAILED", {})
    calls = []

    class Fake:
        def __init__(self, timeout=None): pass
        def text(self, q, max_results=6, backend=None):
            calls.append(backend)
            if backend == "yahoo":
                raise RuntimeError("boom")
            return [{"title": "M", "href": f"https://m.test/{i}", "body": "s"} for i in range(2)]

    monkeypatch.setattr(ddgs, "DDGS", Fake)
    assert web.search("q", 2)  # ddgs without yandex, bing and google; yahoo fails
    assert calls == ["yahoo", "mojeek"]
    web.search("q", 2)  # yahoo just failed, so it is left out for an hour
    assert calls == ["yahoo", "mojeek", "mojeek"]
    web._FAILED.clear()
    web.search("q", 2)  # window over, so yahoo is tried again
    assert calls == ["yahoo", "mojeek", "mojeek", "yahoo", "mojeek"]


KEY = "made-up-search-key-1"


def _tavily(monkeypatch, answer):
    """Tavily answers with `answer`: rows, or an HTTP status. Returns the requests it saw."""
    import io
    import urllib.error
    seen = []

    def urlopen(req, timeout=None):
        seen.append((req.full_url, req.get_header("Authorization"), json.loads(req.data) if req.data else None))
        if isinstance(answer, int):
            raise urllib.error.HTTPError(req.full_url, answer, f"no {KEY}", {}, io.BytesIO(b"{}"))
        return io.BytesIO(json.dumps(answer).encode())
    monkeypatch.setattr(web, "_found", lambda: ("settings", KEY))
    monkeypatch.setattr(web.urllib.request, "urlopen", urlopen)
    return seen


def test_tavily_gets_the_key_in_a_header_and_the_filters(monkeypatch):
    seen = _tavily(monkeypatch, {"results": [{"title": "T", "url": "https://a.example", "content": "c", "published_date": "2026-12-01"}]})
    trouble = []
    assert web.search("q", 3, "week", True, trouble) == [{"title": "T", "url": "https://a.example", "snippet": "c", "date": "2026-12-01"}]
    assert seen == [("https://api.tavily.com/search", f"Bearer {KEY}", {"query": "q", "max_results": 9, "time_range": "week", "topic": "news"})]
    assert not trouble
    with pytest.raises(ValueError, match="recent"):
        web.search("q", recent="fortnight")


@pytest.mark.parametrize("status,why", [(401, "refused the key"), (432, "no searches left"), (429, "limiting"), (500, "error (500)")])
def test_when_tavily_fails_the_free_engines_answer(monkeypatch, status, why):
    _tavily(monkeypatch, status)
    monkeypatch.setattr(web, "_ddgs_rows", lambda q, n, *a: [{"title": "F", "url": "https://f.example", "snippet": "s", "date": None}])
    trouble = []
    assert web.search("q", trouble=trouble)[0]["title"] == "F"
    assert len(trouble) == 1 and why in trouble[0] and KEY not in trouble[0]
    with pytest.raises(ValueError) as e:
        web.usage()
    assert KEY not in str(e.value)


def test_searches_used(monkeypatch):
    _tavily(monkeypatch, {"key": {"usage": 3, "limit": None}, "account": {"plan_usage": 40, "plan_limit": 1000}})
    assert web.usage() == {"used": 40, "limit": 1000}
    _tavily(monkeypatch, {"key": {"usage": 3, "limit": 10}, "account": {}})
    assert web.usage() == {"used": 3, "limit": 10}


def test_where_the_tavily_key_comes_from(monkeypatch):
    from types import SimpleNamespace
    from lumacode import keys
    saved = {"tavily": "from-settings"}
    monkeypatch.setattr(keys, "get", saved.get)
    monkeypatch.setattr(web, "_KEY", [])
    monkeypatch.setenv("TAVILY_API_KEY", "from-env")
    monkeypatch.setattr(web.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="from-chain\n"))
    assert web._found() == ("settings", "from-settings")
    saved.clear()
    assert web._found() == ("env", "from-env")
    monkeypatch.setattr(web, "_KEY", [])
    monkeypatch.delenv("TAVILY_API_KEY")
    assert (web.tavily_source(), web.tavily_key()) == ("keychain", "from-chain")


def test_a_chat_hears_once_that_tavily_failed(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from lumacode import mcp_http

    def search(q, n, recent, news, trouble):
        trouble.append("Tavily has no searches left")
        return [{"title": "x", "url": "https://x.example"}]
    monkeypatch.setattr(web, "search", search)
    ev = []

    async def emit(t, d):
        ev.append((t, d))

    async def go():
        s = SimpleNamespace(meta={}, emit=emit)
        await mcp_http._web(s, "web_search", {"query": "a"})
        await mcp_http._web(s, "web_search", {"query": "b"})
    asyncio.run(go())
    assert ev == [("notice", {"text": "Tavily has no searches left"})]


def study(pmid, title, kinds, cited=5, year="2024", text="Aim. " + "Method. " * 200 + "It worked."):
    return {"pmid": pmid, "title": title, "pubTypeList": {"pubType": kinds}, "citedByCount": cited, "pubYear": year, "abstractText": text}


def test_papers_put_the_strongest_study_on_the_subject_first():
    asked = []
    def ask(q, n):
        asked.append(q)
        return [] if "strength" in q else [study("1", "Creatine in mice", ["Journal Article"]), study("2", "Creatine: a &lt;i&gt;review&lt;/i&gt; of trials", ["Meta-Analysis"]),
                                           study("3", "Creatine", ["Retracted Publication"]), *[study(str(k), "Creatine in cells", ["Journal Article"], 0, "1990") for k in range(4, 9)]]
    r = web.papers("creatine the strength", 3, ask)
    assert len(asked) == 2 and "TITLE" in asked[0] and " the" not in asked[0]
    assert r[0] == {"title": "Creatine: a review of trials", "url": "https://pubmed.ncbi.nlm.nih.gov/2/", "kind": "meta-analysis", "year": "2024", "journal": "", "cited": 5, "snippet": r[0]["snippet"]}
    assert r[0]["snippet"].startswith("Aim.") and r[0]["snippet"].endswith("It worked.") and len(r[0]["snippet"]) < 950 and "3" not in [x["url"][-2] for x in r]


@pytest.mark.parametrize("url,q", [
    ("https://jissn.biomedcentral.com/articles/10.1186/s12970-017-0173-z", 'DOI:"10.1186/s12970-017-0173-z"'), ("https://x.org/doi/10.3389/fnut.2024.1424972/full", 'DOI:"10.3389/fnut.2024.1424972"'),
    ("https://pmc.ncbi.nlm.nih.gov/articles/PMC5539089/", "PMCID:PMC5539089"), ("https://pubmed.ncbi.nlm.nih.gov/123/", "EXT_ID:123 AND SRC:MED"), ("https://shop.example/10-tips", None)])
def test_a_paper_that_wont_open_gives_its_abstract(url, q):
    asked = []
    r = web._known(url, lambda a, n: asked.append(a) or [study("9", "T", [])])
    assert (asked == [q] and "didn't open" in r["text"]) if q else r is None


def test_macos_checks_a_certificate_python_cant_and_never_skips_it(monkeypatch):
    import ssl, subprocess
    class Bad:
        def open(self, *a, **k): raise web.urllib.error.URLError(ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] x"))
    ran = []
    def run(cmd, **k):
        ran.append(cmd); return subprocess.CompletedProcess(cmd, 0, b"<p>hi</p>", b"\n301\ntext/html\nhttps://b.test/")
    monkeypatch.setattr(web.urllib.request, "build_opener", lambda *a: Bad()); monkeypatch.setattr(web.subprocess, "run", run)
    assert web._open("https://a.test/") == (301, {"Content-Type": "text/html", "Location": "https://b.test/"}, b"<p>hi</p>")
    assert not {"-k", "--insecure", "-L"} & set(ran[0]) and "k" not in ran[0][1]
    monkeypatch.setattr(web.subprocess, "run", lambda c, **k: subprocess.CompletedProcess(c, 60, b"", b"curl: (60) self signed\n"))
    with pytest.raises(ValueError, match="self signed"): web._open("https://a.test/")


def test_who_is_behind_a_page_decides_its_place():
    q = "honey vs jaggery vs sugar health"
    rows = [{"url": u} for u in ("https://rawhoneyguide.com/blog/honey-vs-jaggery", "https://zanducare.com/blogs/exploring/sugar", "https://www.thehindu.com/food/a",
                                 "https://example.org/b", "https://www.health.harvard.edu/c", "https://pmc.ncbi.nlm.nih.gov/articles/1")]
    got = web.ranked(rows, q, 4)
    assert [r.get("from") for r in got] == ["research", "official", None, None] and "thehindu" in got[2]["url"]
    assert web.standing("https://shop.haierindia.com/blog/real-cost") == "seller"
    assert web.standing("https://zanducare.com/blogs/exploring/sugar", "best price for honey") == ""  # a shop is the right place to ask for a price
    assert web.standing("https://bescom.karnataka.gov.in/x.pdf", "tariff cost") == "official"
