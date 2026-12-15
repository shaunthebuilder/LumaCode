"""LumaCode battery runner: run use-case tasks against the live daemon and score hard checks.

Usage: .venv/bin/python eval/battery/run.py <task-id ...|all> [--timeout 1200] [--date YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
PORT = os.environ.get("LUMA_PORT", "7788")  # with LUMACODE_HOME: run against a private copy, not the one in use
API = f"http://127.0.0.1:{PORT}"
TOKEN_FILE = Path(os.environ.get("LUMACODE_HOME") or Path.home() / "Library/Application Support/LumaCode") / "api.token"
DENY_AFTER_S = 90
TEXT_EXT = {".md", ".txt", ".html", ".htm", ".docx", ".pptx"}


# ---------------------------------------------------------------- daemon client
def api(method: str, path: str, body: dict | None = None, tries: int = 20):
    data = json.dumps(body).encode() if body is not None else None
    hdr = {"X-Luma-Token": TOKEN_FILE.read_text().strip(), "Host": f"127.0.0.1:{PORT}",
           "Content-Type": "application/json"}
    for i in range(tries):
        try:
            req = urllib.request.Request(API + path, data=data, method=method, headers=hdr)
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read() or b"null")
        except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
            if isinstance(e, urllib.error.HTTPError) and e.code < 500:
                raise
            time.sleep(min(2 + i, 10))  # daemon may be restarting
    raise RuntimeError(f"daemon unreachable: {method} {path}")


# ---------------------------------------------------------------- run context
class Ctx:
    """What a check sees: the work dir, the fixture inputs, the events and the reply text."""

    def __init__(self, work: Path, fixtures: dict[str, float], events: list[dict], kind: str = "",
                 task_kind: str = ""):
        self.work, self.fixtures, self.events = work, fixtures, events
        self.kind, self.task_kind = kind, task_kind

    def changed(self) -> list[Path]:
        out = []
        for p in sorted(self.work.rglob("*")):
            if not p.is_file() or ".luma" in p.parts or ".build" in p.parts:
                continue
            rel = str(p.relative_to(self.work))
            if rel in self.fixtures and abs(self.fixtures[rel] - p.stat().st_mtime) < 1e-3:
                continue
            out.append(p)
        return out

    def outputs(self, ext: str) -> list[Path]:
        return [p for p in self.changed() if p.suffix.lower() == ext]

    def emails(self) -> list[dict]:
        return [e for e in self.events if e.get("type") in ("email", "draft")]  # a draft card; "email" until 0.7

    def reply(self) -> str:
        return assistant_text(self.events)

    def tool_calls(self) -> dict[str, dict]:
        calls: dict[str, dict] = {}
        for e in self.events:
            u = e.get("update") or {}
            if u.get("sessionUpdate") not in ("tool_call", "tool_call_update"):
                continue
            c = calls.setdefault(u.get("toolCallId", ""), {"name": "", "input": {}, "status": ""})
            name = (u.get("_meta") or {}).get("toolName")
            if name:
                c["name"] = name
            if u.get("rawInput"):
                c["input"] = u["rawInput"]
            if u.get("status"):
                c["status"] = u["status"]
        return calls


def assistant_text(events: list[dict]) -> str:
    parts = []
    for e in events:
        u = e.get("update") or {}
        if u.get("sessionUpdate") == "agent_message_chunk":
            parts.append(((u.get("content") or {}).get("text")) or "")
    return "".join(parts)


# ---------------------------------------------------------------- file text helpers
def file_text(p: Path) -> str:
    suf = p.suffix.lower()
    if suf in (".docx", ".pptx"):
        try:
            with zipfile.ZipFile(p) as z:
                xml = " ".join(z.read(n).decode("utf8", "ignore") for n in z.namelist()
                               if n.endswith(".xml") and ("word/" in n or "ppt/slides/" in n or "notesSlides" in n))
        except zipfile.BadZipFile:
            return ""
        return re.sub(r"<[^>]+>", " ", xml)
    return p.read_text(errors="ignore")


def one(ctx: Ctx, ext: str) -> Path | None:
    o = ctx.outputs(ext)
    return o[0] if o else None


def _deck(ctx):
    p = one(ctx, ".pptx")
    if not p:
        raise AssertionError("no new or changed .pptx")
    from pptx import Presentation
    return p, Presentation(p)


def _doc(ctx):
    p = one(ctx, ".docx")
    if not p:
        raise AssertionError("no new or changed .docx")
    from docx import Document
    return p, Document(p)


def _html(ctx):
    p = one(ctx, ".html") or one(ctx, ".htm")
    if not p:
        raise AssertionError("no new or changed .html")
    return p


def _app(ctx, actions=None):
    from lumacode import appcheck
    p = _html(ctx)
    return appcheck.check(str(p), ctx.work, actions)


# ---------------------------------------------------------------- checks: each returns (ok, detail)
CHECKS = {}


def check(name):
    def deco(f):
        CHECKS[name] = f
        return f
    return deco


@check("file")
def c_file(ctx, name):
    p = ctx.work / name
    return p.is_file() and p.stat().st_size > 0, str(p.relative_to(ctx.work))


@check("pptx_opens")
def c_pptx_opens(ctx):
    p, prs = _deck(ctx)
    return True, f"{p.name}: {len(prs.slides)} slides"


@check("deck_check_clean")
def c_deck_clean(ctx, *ignore):
    """deck_check_clean[:kind:kind] passes when every issue left is of an ignored kind."""
    from lumacode.office import deck
    p = one(ctx, ".pptx")
    if not p:
        return False, "no deck"
    r = deck.check(str(p), ctx.work)
    issues = [i for i in r.get("issues", []) if i.get("kind") not in ignore]
    return not issues, json.dumps(issues)[:300]


@check("no_em_dash")
def c_no_em_dash(ctx):
    bad = [str(p.relative_to(ctx.work)) for p in ctx.changed() if p.suffix.lower() in TEXT_EXT and "—" in file_text(p)]
    for e in ctx.emails():
        if "—" in json.dumps(e, ensure_ascii=False):
            bad.append("email card")
    return not bad, ", ".join(bad) or "none"


@check("slides_between")
def c_slides_between(ctx, lo, hi):
    _, prs = _deck(ctx)
    n = len(prs.slides)
    return int(lo) <= n <= int(hi), f"{n} slides"


@check("has_chart")
def c_has_chart(ctx):
    _, prs = _deck(ctx)
    n = sum(1 for s in prs.slides for sh in s.shapes if getattr(sh, "has_chart", False) and sh.has_chart)
    return n > 0, f"{n} charts"


@check("has_picture")
def c_has_picture(ctx):
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    _, prs = _deck(ctx)
    n = sum(1 for s in prs.slides for sh in s.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE)
    return n > 0, f"{n} pictures"


@check("has_notes")
def c_has_notes(ctx):
    _, prs = _deck(ctx)
    n = sum(1 for s in prs.slides if s.has_notes_slide and s.notes_slide.notes_text_frame.text.strip())
    return n > 0, f"{n} slides with notes"


@check("slide_has_chart")
def c_slide_has_chart(ctx, idx):
    _, prs = _deck(ctx)
    i = int(idx) - 1
    if i >= len(prs.slides):
        return False, "no such slide"
    ok = any(getattr(sh, "has_chart", False) and sh.has_chart for sh in prs.slides[i].shapes)
    return ok, f"slide {idx}"


@check("docx_opens")
def c_docx_opens(ctx):
    p, d = _doc(ctx)
    return True, f"{p.name}: {len(d.paragraphs)} paragraphs"


@check("docx_headings")
def c_docx_headings(ctx):
    _, d = _doc(ctx)
    n = sum(1 for p in d.paragraphs if p.style is not None and p.style.name.startswith(("Heading", "Title")))
    return n > 0, f"{n} heading paragraphs"


@check("has_table")
def c_has_table(ctx):
    _, d = _doc(ctx)
    return len(d.tables) > 0, f"{len(d.tables)} tables"


@check("pages_between")
def c_pages_between(ctx, lo, hi):
    from lumacode.office import doc
    p = one(ctx, ".docx")
    if not p:
        return False, "no docx"
    n = doc.check(str(p), ctx.work).get("pages", 0)
    return int(lo) <= n <= int(hi), f"{n} pages"


@check("docx_tracked_changes")
def c_tracked(ctx):
    p = one(ctx, ".docx")
    if not p:
        return False, "no docx"
    with zipfile.ZipFile(p) as z:
        x = z.read("word/document.xml").decode("utf8", "ignore")
    ins, dele = len(re.findall(r"<w:ins\b", x)), len(re.findall(r"<w:del\b", x))
    return ins > 0 and dele > 0, f"{ins} insertions, {dele} deletions"


@check("email_card")
def c_email_card(ctx):
    e = ctx.emails()
    return bool(e), (e[-1].get("subject", "") if e else "no email event")


def email_body(ctx) -> str:
    e = ctx.emails()
    if not e:
        return ""
    return e[-1].get("body_md") or e[-1].get("body") or e[-1].get("text") or ""


@check("words_under")
def c_words_under(ctx, n):
    b = email_body(ctx)
    w = len(b.split())
    return bool(b) and w < int(n), f"{w} words"


@check("mentions")
def c_mentions(ctx, word):
    hay = email_body(ctx) + "\n" + ctx.reply() + "\n" + "\n".join(
        file_text(p) for p in ctx.changed() if p.suffix.lower() in TEXT_EXT)
    return word.lower() in hay.lower(), word


@check("html_no_console_errors")
def c_html_console(ctx):
    r = _app(ctx)
    errs = (r.get("console_errors") or []) + (r.get("page_errors") or [])
    return not errs, json.dumps(errs)[:300] or "none"


@check("html_offline")
def c_html_offline(ctx):
    r = _app(ctx)
    f = r.get("failed_requests") or []
    txt = file_text(_html(ctx))
    ext = re.findall(r"""(?:src|href)=["'](https?://[^"']+)""", txt)
    return not f and not ext, json.dumps(f + ext)[:300] or "none"


QUIZ_ACTIONS = [
    {"click": ".qcard:not([hidden]) input"},
    {"click": ".qcard:not([hidden]) .check"},
    {"wait_ms": 300},
    {"eval": "[document.getElementById('sc')?.textContent, document.querySelector('.qcard .fb')?.textContent]"},
]


@check("quiz_scores")
def c_quiz_scores(ctx):
    r = _app(ctx, QUIZ_ACTIONS)
    steps = r.get("steps") or []
    res = str(steps[-1].get("result", "")) if steps else ""
    ok = bool(r.get("ok")) and re.search(r"""\['[01]', ['"].+['"]\]""", res) is not None
    return ok, res[:200] or json.dumps(steps)[:200]


@check("prints_a4")
def c_prints_a4(ctx):
    t = file_text(_html(ctx))
    return ("@page" in t or "@media print" in t), "print css" if "@page" in t else "no @page"


@check("flow")
def c_flow(ctx, name):
    if name != "add_tick_reload":
        return False, f"unknown flow {name}"
    acts = [{"fill": "input[type=text], input:not([type])", "text": "Read 10 pages"}, {"press": "Enter"},
            {"wait_ms": 300}, {"reload": True}, {"expect_text": "Read 10 pages"}]
    r = _app(ctx, acts)
    return bool(r.get("ok")), json.dumps(r.get("steps"))[:300]


def _swift_dir(ctx) -> Path | None:
    for p in sorted(ctx.work.rglob("Package.swift")):
        if ".build" not in p.parts:
            return p.parent
    return None


@check("swift_build")
def c_swift_build(ctx):
    d = _swift_dir(ctx)
    if not d:
        return False, "no Package.swift"
    r = subprocess.run(["swift", "build"], cwd=d, capture_output=True, text=True, timeout=300)
    return r.returncode == 0, (r.stdout + r.stderr)[-300:]


@check("app_launches")
def c_app_launches(ctx):
    d = _swift_dir(ctx)
    if not d:
        return False, "no Package.swift"
    exes = [p for p in (d / ".build" / "debug").glob("*") if p.is_file() and os.access(p, os.X_OK)
            and p.suffix == ""] if (d / ".build" / "debug").exists() else []
    if not exes:
        return False, "no built executable"
    pr = subprocess.Popen([str(exes[0])], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)
    alive = pr.poll() is None
    if alive:
        pr.terminate()
    return alive, f"{exes[0].name} {'alive' if alive else 'exited ' + str(pr.returncode)}"


@check("citations_fetched")
def c_citations(ctx):
    links = set()
    for p in ctx.changed():
        if p.suffix.lower() in (".md", ".html", ".txt"):
            links |= {u.rstrip(").,>]") for u in re.findall(r"https?://[^\s)\]>\"']+", file_text(p))}
    fetched = " ".join(json.dumps(c["input"]) for c in ctx.tool_calls().values() if "fetch" in c["name"])
    missing = [u for u in links if u not in fetched]
    return bool(links) and not missing, f"{len(links)} links, missing {missing[:5]}"


@check("dates_present")
def c_dates(ctx):
    pat = r"\b(20\d\d-\d\d-\d\d|\d{1,2} (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w* 20\d\d|(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w* \d{0,2},? ?20\d\d)"
    n = sum(len(re.findall(pat, file_text(p))) for p in ctx.changed() if p.suffix.lower() in (".md", ".html", ".txt"))
    return n > 0, f"{n} dates"


@check("kind_matches")
def c_kind(ctx):
    return ctx.kind == ctx.task_kind, f"picked {ctx.kind or '?'}, task {ctx.task_kind}"


def run_check(spec: str, ctx: Ctx) -> dict:
    name, *args = spec.split(":")
    f = CHECKS.get(name)
    if f is None:
        return {"name": spec, "ok": False, "detail": "check not implemented"}
    try:
        ok, detail = f(ctx, *args)
    except Exception as e:  # a check that crashes is a failed check
        ok, detail = False, f"{type(e).__name__}: {e}"[:300]
    return {"name": spec, "ok": bool(ok), "detail": str(detail)}


# ---------------------------------------------------------------- metrics and renders
def metrics(events: list[dict], wall: float, parked: int) -> dict:
    calls = [e for e in events if e.get("type") == "model_call"]
    tc = Ctx(Path("."), {}, events).tool_calls()
    return {
        "wall_s": round(wall, 1),
        "model_calls": len(calls),
        "peak_prompt_tokens": max((e.get("prompt_tokens") or 0 for e in calls), default=0),
        "completion_tokens": sum(e.get("completion_tokens") or 0 for e in calls),
        "retries": sum(e.get("retries") or 0 for e in calls),
        "tool_errors": sum(1 for c in tc.values() if c["status"] == "failed"),
        "tool_calls": len(tc),
        "parked": parked,
        "empty_final_reply": not assistant_text(events).strip(),
        "guard_notices": sum(1 for e in events if e.get("type") in ("notice", "agent_notice")
                             and re.search(r"guard|stuck|loop|repeat", json.dumps(e), re.I)),
        "errors": [e.get("message") or e.get("error") for e in events if e.get("type") == "error"],
    }


def renders(ctx: Ctx, run_dir: Path) -> list[str]:
    from PIL import Image
    pngs: list[Path] = []
    for p in ctx.changed():
        try:
            if p.suffix.lower() == ".pptx":
                from lumacode.office import deck
                r = deck.render(str(p), ctx.work)
            elif p.suffix.lower() == ".docx":
                from lumacode.office import doc
                r = doc.render(str(p), ctx.work)
            else:
                continue
            pngs += [Path(x) if Path(x).is_absolute() else ctx.work / x for x in (r.get("pngs") or [])]
        except Exception as e:
            print(f"  render failed for {p.name}: {e}", file=sys.stderr)
    pngs = [p for p in pngs if p.exists()]
    if not pngs:
        return []
    tw = 600
    thumbs = []
    for p in pngs:
        im = Image.open(p).convert("RGB")
        thumbs.append(im.resize((tw, max(1, int(im.height * tw / im.width)))))
    th = max(t.height for t in thumbs)
    rows = (len(thumbs) + 2) // 3
    sheet = Image.new("RGB", (3 * tw + 40, rows * (th + 10) + 10), "white")
    for i, t in enumerate(thumbs):
        sheet.paste(t, (10 + (i % 3) * (tw + 10), 10 + (i // 3) * (th + 10)))
    sheet.save(run_dir / "sheet.png")
    return [str(p) for p in pngs]


# ---------------------------------------------------------------- run one task
def run_task(t: dict, date: str, timeout: int) -> dict:
    run_dir = HERE / "runs" / date / t["id"]
    work = run_dir / "work"
    if work.exists():
        shutil.rmtree(work)
    run_dir.mkdir(parents=True, exist_ok=True)
    result = {"task": t["id"], "session": None, "kind": None, "task_kind": t.get("kind"), "checks": [],
              "metrics": {}, "outputs": []}
    if t.get("loop"):
        result["status"] = "skipped: needs loop engine"
        (run_dir / "result.json").write_text(json.dumps(result, indent=2))
        print(f"{t['id']}  skipped: needs loop engine")
        return result
    shutil.copytree(HERE / "fixtures" / t["fixtures"], work)
    for k in work.glob(".keep"):
        k.unlink()
    prompt = t["prompt"]
    if t.get("attach"):
        prompt += f"\n\nAttached files: {', '.join(t['attach'])} (in the project folder)."
    fixtures = {str(p.relative_to(work)): p.stat().st_mtime for p in work.rglob("*") if p.is_file()}

    s = api("POST", "/sessions", {"dir": str(work), "title": f"battery {t['id']}", "request": prompt})
    sid = s["id"]
    result["session"] = sid
    api("POST", f"/sessions/{sid}/prompt", {"text": prompt})
    t0, since, events, parked_at, status = time.monotonic(), 0, [], {}, "timeout"
    while time.monotonic() - t0 < timeout:
        r = api("GET", f"/sessions/{sid}/events?since={since}")
        since = r.get("next", since)
        new = r.get("events", [])
        events += new
        for e in new:
            if e.get("type") == "parked":
                parked_at[e.get("approval")] = time.monotonic()
        for aid, at in list(parked_at.items()):
            if at and time.monotonic() - at > DENY_AFTER_S:
                try:
                    api("POST", f"/approvals/{aid}", {"decision": "deny"}, tries=3)
                except Exception:
                    pass
                parked_at[aid] = 0
        end = next((e for e in new if e.get("type") in ("turn_end", "error", "acp_ended")), None)
        if end:
            status = end["type"]
            break
        time.sleep(2)
    wall = time.monotonic() - t0
    if status == "timeout":
        try:
            api("POST", f"/sessions/{sid}/cancel", {}, tries=2)
        except Exception:
            pass
    try:
        api("POST", f"/sessions/{sid}/end", {}, tries=2)
    except Exception:
        pass
    (run_dir / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n")
    kind = next((e.get("kind") for e in events if e.get("type") == "kind"), None)
    ctx = Ctx(work, fixtures, events, kind or "", t.get("kind", ""))
    result.update(kind=kind, status=status, kind_matched=kind == t.get("kind"))
    result["checks"] = [run_check(c, ctx) for c in t.get("checks", [])]
    result["metrics"] = metrics(events, wall, len(parked_at))
    result["outputs"] = [str(p.relative_to(work)) for p in ctx.changed()]
    result["reply"] = assistant_text(events)[-2000:]
    result["renders"] = renders(ctx, run_dir)
    (run_dir / "result.json").write_text(json.dumps(result, indent=2))
    m = result["metrics"]
    ok = sum(c["ok"] for c in result["checks"])
    print(f"{t['id']}  checks {ok}/{len(result['checks'])}  wall {m['wall_s']}s  calls {m['model_calls']}  "
          f"peak {m['peak_prompt_tokens']} tok  [{status}, kind {kind}{'' if result['kind_matched'] else ' MISMATCH'}]")
    for c in result["checks"]:
        if not c["ok"]:
            print(f"    FAIL {c['name']}: {c['detail'][:120]}")
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tasks", nargs="+")
    ap.add_argument("--timeout", type=int, default=1200)
    ap.add_argument("--date", default=dt.date.today().isoformat())
    a = ap.parse_args(argv)
    tasks = tomllib.loads((HERE / "tasks.toml").read_text())["task"]
    want = [t for t in tasks if "all" in a.tasks or t["id"] in a.tasks]
    unknown = set(a.tasks) - {t["id"] for t in tasks} - {"all"}
    if unknown:
        print(f"unknown task(s): {', '.join(sorted(unknown))}", file=sys.stderr)
    for t in want:
        try:
            run_task(t, a.date, a.timeout)
        except Exception as e:
            print(f"{t['id']}  run failed: {type(e).__name__}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
