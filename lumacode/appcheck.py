"""app_check: open a project .html page in headless Chrome (offline), report errors, run actions, photograph all of it.
play(): use the page the way a person would (press Start, steer, keep going) and report what was seen and measured.
look(): pictures for a reviewer, on a desktop window and a phone. to_pdf(): print a page as a PDF and check its pages.
to_picture(): a drawing or a page as one .png of exactly the size asked for."""
from __future__ import annotations

import contextlib
import functools
import http.server
import math
import os
import re
import shutil
import threading
import time
from pathlib import Path
from urllib.parse import quote

from .office.deck import safe

TOTAL_S = 45
STEP_MS = 5000
SCREENS = 8  # pictures of one long page, top to bottom
GAME = 0.12  # a canvas this big a share of the window makes the page a game or a canvas app


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def translate_path(self, path):
        """A link inside the project must not open a file outside it: this server runs outside the sandbox."""
        p, root = os.path.realpath(super().translate_path(path)), os.path.realpath(self.directory)
        return p if p == root or p.startswith(root + os.sep) else os.path.join(root, ".outside-the-project")


def _step(page, a: dict, deadline: float) -> dict:
    t = max(500, min(STEP_MS, int((deadline - time.monotonic()) * 1000)))
    if not isinstance(a, dict) or len(a) == 0:
        raise ValueError("action must be an object")
    if "click" in a:
        page.click(a["click"], timeout=t)
    elif "fill" in a:
        page.fill(a["fill"], str(a.get("text", "")), timeout=t)
    elif "press" in a:
        page.keyboard.press(a["press"])
    elif a.get("reload"):
        page.reload(wait_until="load", timeout=t)
    elif "wait_ms" in a:
        page.wait_for_timeout(max(0, min(int(a["wait_ms"]), 10_000)))
    elif "expect_text" in a:
        page.wait_for_function("t => document.body && document.body.innerText.includes(t)",
                               arg=str(a["expect_text"]), timeout=t)
    elif "eval" in a:
        return {"result": repr(page.evaluate(a["eval"]))[:300]}
    else:
        raise ValueError(f"unknown action {sorted(a)}")
    return {}


def _target(path: str, root) -> tuple[Path, Path]:
    p = safe(path, root)
    if p.suffix == ".swift" or p.name == "Package.swift" or (p.is_dir() and (p / "Package.swift").exists()):
        raise ValueError("this is a Mac app, not a page")
    if p.suffix.lower() not in (".html", ".htm") or not p.is_file():
        raise ValueError(f"{path} must be an existing .html file in the project")
    return p, Path(root).resolve() if root is not None else p.parent


@contextlib.contextmanager
def _open(p: Path, base_dir: Path, size: tuple[int, int], scale: float = 1):
    """Serve base_dir on a throwaway local port and open p offline. Yields (page, seen): seen collects the errors."""
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(base_dir)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/"
    seen = {"console": [], "page": [], "failed": []}

    def add(key: str, item) -> None:  # a crash inside a frame loop repeats 60 times a second
        if item not in seen[key] and len(seen[key]) < 20:
            seen[key].append(item)
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": size[0], "height": size[1]}, device_scale_factor=scale)
                page.set_default_timeout(15_000)

                def route(r):
                    if r.request.url.startswith(base):
                        r.continue_()
                    else:
                        r.abort("blockedbyclient")
                page.route("**/*", route)
                page.on("console", lambda m: m.type == "error" and add("console", m.text[:300]))
                page.on("pageerror", lambda e: add("page", _where(e)))
                page.on("requestfailed", lambda r: add("failed", {"url": r.url[:200], "error": r.failure or "failed",
                                                                  "blocked": not r.url.startswith(base)}))
                page.on("response", lambda r: r.status >= 400 and not r.url.endswith("/favicon.ico")
                        and add("failed", {"url": r.url[:200], "error": f"HTTP {r.status}"}))
                page.goto(base + "/".join(p.relative_to(base_dir).parts), wait_until="load")
                yield page, seen
            finally:
                browser.close()
    finally:
        srv.shutdown()
        srv.server_close()


def _where(e) -> str:
    """The error plus the line it came from, so it can be fixed without hunting."""
    m = re.search(r":(\d+):\d+\)?\s*$", "\n".join((getattr(e, "stack", "") or "").split("\n")[:2]))
    return str(e)[:260] + (f" (line {m.group(1)})" if m else "")


# Layout as seen by the reader: how much of the window the main canvas fills, and whether the page scrolls sideways.
_LAYOUT = """() => {
  const r = [...document.querySelectorAll('canvas')].map(e => e.getBoundingClientRect())
    .sort((a, b) => b.width * b.height - a.width * a.height)[0];
  const w = innerWidth, h = innerHeight;
  const vis = r ? Math.max(0, Math.min(r.right, w) - Math.max(r.left, 0)) * Math.max(0, Math.min(r.bottom, h) - Math.max(r.top, 0)) : 0;
  return {window: [w, h], canvas: r ? [Math.round(r.width), Math.round(r.height)] : null,
          canvas_share: r ? +(vis / (w * h)).toFixed(2) : null,
          sideways_scroll: document.documentElement.scrollWidth > w + 2};
}"""


def _act(page, actions, deadline: float) -> list[dict]:
    if actions is not None and not isinstance(actions, list):
        raise ValueError("actions must be a list")
    steps = []
    for a in actions or []:
        if time.monotonic() > deadline:
            steps.append({"action": a, "ok": False, "error": "timed out (45 s total)"})
            break
        try:
            steps.append({"action": a, "ok": True, **_step(page, a, deadline)})
        except Exception as ex:
            steps.append({"action": a, "ok": False, "error": str(ex).split("\n")[0][:200]})
    return steps


# What scrolls: the page itself, or else the biggest pane inside it (an app whose frame fills the window).
_SCROLLER = """() => {
  const d = document.scrollingElement, big = e => e.clientWidth * e.clientHeight;
  let s = d;
  if (d && d.scrollHeight <= innerHeight + 40)
    s = [...document.querySelectorAll('body *')].filter(e => e.scrollHeight > e.clientHeight + 40
      && big(e) > innerWidth * innerHeight * 0.25 && /auto|scroll/.test(getComputedStyle(e).overflowY))
      .sort((a, b) => big(b) - big(a))[0] || d;
  window.__lumaScroll = s;
  return s ? {at: s.scrollTop, length: s.scrollHeight, view: s === d ? innerHeight : s.clientHeight} : {at: 0, length: 1, view: 1};
}"""


def _settle(page) -> None:
    """Let opening animations and transitions finish before a picture, up to 3 s. An endless one must not hang
    the check, so a timeout or any error passes through."""
    try:
        page.wait_for_function("() => !document.getAnimations().some(a => a.playState === 'running')", timeout=3000)
    except Exception:
        pass


def _screens(page, cap: int = SCREENS) -> tuple[list[tuple[str, bytes]], int]:
    """What a person sees scrolling from top to bottom, one labelled picture per screen, and how many screens there
    are. Scrolling, rather than one tall screenshot, also brings in what appears or loads only when it's reached."""
    s = page.evaluate(_SCROLLER)
    n = max(1, math.ceil((s["length"] - 40) / max(1, s["view"])))
    shots = []
    _settle(page)
    if s["at"] > 40:  # the actions left it here, so this is what they led to
        shots.append(("after the actions", page.screenshot()))
    for i in range(min(n, cap)):
        if n > 1:
            page.evaluate("y => __lumaScroll.scrollTo({top: y, behavior: 'instant'})", i * s["view"])
            page.wait_for_timeout(450)
        shots.append((f"screen {i + 1} of {n}", page.screenshot()))
    if n > 1:
        page.evaluate("() => __lumaScroll.scrollTo({top: 0, behavior: 'instant'})")
    return shots, n


def check(path: str, root, actions: list | None = None) -> dict:
    p, base_dir = _target(path, root)
    deadline = time.monotonic() + TOTAL_S
    out = base_dir / ".luma" / "render" / p.stem
    with _open(p, base_dir, (1280, 800)) as (page, seen):
        page.wait_for_timeout(500)
        steps = _act(page, actions, deadline)
        layout = page.evaluate(_LAYOUT)
        shots, n = _screens(page)
    out.mkdir(parents=True, exist_ok=True)
    shot, one = out / "app.png", {}
    if len(shots) == 1:
        shot.write_bytes(shots[0][1])
    else:
        _sheet(shots, shot, 640, 400)
        one = {"each_screen": f"{_files(shots, out, 'screen')} show it full size"}
    if n > SCREENS:
        one["not_shown"] = f"the page is {n} screens long; only the first {SCREENS} were photographed"
    ok = not seen["console"] and not seen["page"] and not seen["failed"] and all(s["ok"] for s in steps)
    return {"ok": ok, "console_errors": seen["console"], "page_errors": seen["page"], "failed_requests": seen["failed"],
            "steps": steps, "layout": {**layout, "screens": n}, "screenshot": str(shot), **one}


def _files(shots: list[tuple[str, bytes]], out: Path, stem: str) -> str:
    """Save each picture on its own; returns the first path and the last name, for the model to open."""
    for old in out.glob(f"{stem}-*.png"):
        old.unlink()
    for i, (_, data) in enumerate(shots, 1):
        (out / f"{stem}-{i}.png").write_bytes(data)
    return f"{out}/{stem}-1.png" + (f" to {stem}-{len(shots)}.png" if len(shots) > 1 else "")


def look(path: str, root, actions: list | None = None) -> tuple[str, list[Path], str]:
    """(type, pictures, what they show) for a reviewer: every screen of the page, then the page on a phone.
    A game is played for a while instead, since its first picture is only the title."""
    p, base_dir = _target(path, root)
    out = base_dir / ".luma" / "render" / p.stem
    out.mkdir(parents=True, exist_ok=True)
    with _open(p, base_dir, (1280, 800)) as (page, _):
        page.wait_for_timeout(500)
        steps = _act(page, actions, time.monotonic() + TOTAL_S)
        if bad := [s for s in steps if not s["ok"]]:
            raise ValueError(f"the action {bad[0]['action']} failed: {bad[0]['error']}")
        game = not actions and (page.evaluate(_LAYOUT)["canvas_share"] or 0) >= GAME
        if not game:
            shots, n = _screens(page)
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(500)
            phone, _n = _screens(page, 3)
    if game:
        return "game", [Path(play(path, root, 10, out, "review")["sheet"])], "One sheet: the title, then the game in play."
    _files(shots, out, "look")
    _sheet(phone, out / "look-phone.png", 390, 844, len(phone))
    pics = [out / f"look-{i}.png" for i in range(1, len(shots) + 1)]
    note = (f"Pictures 1 to {len(pics)} are the page on a desktop window, scrolled from top to bottom"
            if len(pics) > 1 else "Picture 1 is the page on a desktop window")
    if n > SCREENS:
        note += f" (the first {SCREENS} of {n} screens)"
    return "web", pics + [out / "look-phone.png"], (f"{note}. Picture {len(pics) + 1} is the same page on a phone"
                                              + (f": {len(phone)} screens side by side, as it's scrolled down. What repeats between them is the overlap, not a fault." if len(phone) > 1 else "."))


def drawing(p: Path, root) -> Path:
    """An .svg as a picture."""
    base_dir = Path(root).resolve() if root is not None else p.parent
    out = base_dir / ".luma" / "render" / p.name / "drawing.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    with _open(p, base_dir, (1200, 900)) as (page, _):
        _settle(page)
        page.screenshot(path=str(out))
    return out


# ---- a picture file of it ------------------------------------------------------
MIN_PX = 12  # smaller than this is hard to read in a figure

# Puts a skill's fonts and colours in first, so that the page's own rules win. A lone drawing fills the page; returns its own size.
_DRESS = """([css, theme, lone]) => {
  if (theme) document.documentElement.setAttribute('data-theme', theme);
  const s = document.createElement('style');
  s.textContent = css; document.head.prepend(s);
  const r = lone && document.querySelector('svg');
  if (!r) return {};
  const v = r.viewBox.baseVal, own = k => /^[\\d.]+(px)?$/.test(r.getAttribute(k) || '') ? parseFloat(r.getAttribute(k)) : v ? v[k] : 0;
  const w = own('width'), h = own('height');
  if (!r.hasAttribute('viewBox')) r.setAttribute('viewBox', `0 0 ${w} ${h}`);
  r.setAttribute('width', '100%'); r.setAttribute('height', '100%');
  return {w, h};
}"""
_READY = "() => new Promise(r => requestAnimationFrame(() => document.fonts.ready.then(() => requestAnimationFrame(() => r()))))"

# What a reader would trip over: text that's too small, runs off the picture or lies on other text.
_FAULTS = """min => {
  // A line's box is about twice as tall as its letters, so two texts clash when the middle halves of their boxes do.
  const small = new Set(), off = new Set(), over = new Set(), seen = [], say = t => t.slice(0, 40);
  for (const e of document.querySelectorAll('body *, svg *')) {
    if (/^(script|style|title|desc|noscript|option)$/i.test(e.localName)) continue;
    const nodes = [...e.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim());
    const s = getComputedStyle(e);
    if (!nodes.length || s.visibility === 'hidden' || +s.opacity === 0) continue;
    const t = nodes.map(n => n.textContent.trim()).join(' ').replace(/\\s+/g, ' '), g = document.createRange();
    g.setStartBefore(nodes[0]); g.setEndAfter(nodes[nodes.length - 1]);
    const b = g.getBoundingClientRect(), m = e.getScreenCTM ? e.getScreenCTM() : null;
    if (b.width < 1 || b.height < 1) continue;
    const px = parseFloat(s.fontSize) * (m ? Math.hypot(m.a, m.b) : 1);
    if (px < min - 0.05) small.add(`${say(t)} (${px.toFixed(1)} px)`);
    if (b.left < -1 || b.top < -1 || b.right > innerWidth + 1 || b.bottom > innerHeight + 1) off.add(say(t));
    for (const o of seen) if (!o.e.contains(e) && !e.contains(o.e)
      && Math.min(b.right, o.b.right) - Math.max(b.left, o.b.left) > 4
      && Math.min(b.bottom - b.height / 4, o.b.bottom - o.b.height / 4) - Math.max(b.top + b.height / 4, o.b.top + o.b.height / 4) > 1) over.add(`${say(o.t)} / ${say(t)}`);
    seen.push({e, b, t});
  }
  return {small: [...small], off: [...off], over: [...over]};
}"""


def to_picture(path: str, out_path: str, root, css: str = "", theme: str | None = None, width: int = 0, height: int = 0,
               scale: float = 2, transparent: bool = False) -> dict:
    """An .html or .svg of the project as one .png: a drawing at its own size, a page 1200 wide and as tall as its
    content, unless width or height say otherwise. The file has scale times as many pixels."""
    dst, p = safe(out_path, root), safe(path, root)
    if dst.suffix.lower() != ".png":
        raise ValueError("out_path must end in .png")
    if p.suffix.lower() not in (".html", ".htm", ".svg") or not p.is_file():
        raise ValueError(f"{path} must be an existing .html or .svg file in the project")
    if not (0 <= width <= 4000 and 0 <= height <= 8000 and 1 <= scale <= 4):
        raise ValueError("width goes up to 4000, height up to 8000 and scale from 1 to 4")
    base_dir, lone, shown = Path(root).resolve() if root is not None else p.parent, p.suffix.lower() == ".svg", p
    if lone:  # inside a page the browser forgives small XML slips, and draws the rest of it
        svg = p.read_text(errors="replace")
        named = re.search(r"<svg\b[^>]*\bdata-theme\s*=\s*[\"']([\w-]+)", svg)
        theme = theme or (named and named[1])
        shown = base_dir / ".luma" / "render" / p.name / "drawing.html"
        shown.parent.mkdir(parents=True, exist_ok=True)
        shown.write_text("<!doctype html><meta charset=utf-8>"
                         f"<base href=\"/{quote('/'.join(p.parent.relative_to(base_dir).parts))}/\">".replace('"//"', '"/"')
                         + "<style>html,body{margin:0;height:100%}svg{display:block}</style><body>" + re.sub(r"<\?xml.*?\?>|<!DOCTYPE[^>]*>", "", svg))
    with _open(shown, base_dir, (width or 1200, height or 400), scale) as (page, seen):
        own = page.evaluate(_DRESS, [css, theme, lone])
        w, h = width or 1200, height
        if lone:
            if not (own.get("w") and own.get("h")):
                raise ValueError(f"{path} has no size: give its <svg> a viewBox")
            w = width or round(height * own["w"] / own["h"]) or math.ceil(own["w"])
            h = height or round(w * own["h"] / own["w"])
        page.evaluate(_READY)
        _settle(page)
        h = h or page.evaluate("() => Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
        if w > 4000 or h > 8000:
            raise ValueError(f"the picture would be {w} by {h}; keep it within 4000 by 8000")
        page.set_viewport_size({"width": w, "height": h})
        page.evaluate(_READY)
        f = page.evaluate(_FAULTS, MIN_PX)
        dst.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(dst), omit_background=transparent)
    # A drawing copied from a skill's example still names that skill's style files, which css has already put in.
    bad = [f"{x['url'].split('/', 3)[-1]} didn't load ({'only files in the project can be used' if x.get('blocked') else x['error']})"
           for x in seen["failed"] if not (css and re.search(r"/(tokens|fonts)\.css$", x["url"]))][:5]
    for key, what in (("off", "Text runs off the picture"), ("over", "Texts lie on each other"),
                      ("small", f"Text is under {MIN_PX} px, too small to read")):
        if f[key]:
            bad.append(f"{what}: " + "; ".join(f[key][:8]) + (f" and {len(f[key]) - 8} more" if len(f[key]) > 8 else ""))
    return {"path": str(dst), "pixels": f"{round(w * scale)}x{round(h * scale)}", "problems": bad}


# ---- printing it --------------------------------------------------------------
MIN_PT = 8  # smaller than this is hard to read on paper

# Measured as it will print: text too small for paper (one example of each style), boxes that cut off what's in them, whether the page sets its own margins.
_PRINT = """min => {
  const small = {};
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (w.nextNode()) {
    const t = w.currentNode.textContent.trim(), e = w.currentNode.parentElement;
    if (t.length < 3 || !e.getClientRects().length || /^(SCRIPT|STYLE|NOSCRIPT)$/.test(e.tagName)) continue;
    const pt = parseFloat(getComputedStyle(e).fontSize) * 0.75;
    if (pt < min - 0.05) small[pt.toFixed(1) + e.tagName + e.className] ||= {pt: +pt.toFixed(1), text: t.slice(0, 30)};
  }
  const cut = [...document.querySelectorAll('body *')].filter(e => e.clientHeight > 300 && e.scrollHeight > e.clientHeight + 8
    && /hidden|clip/.test(getComputedStyle(e).overflowY)).slice(0, 5)
    .map(e => ({what: (e.querySelector('h1,h2,h3')?.innerText || e.className || e.tagName).toString().replace(/\\s+/g, ' ').slice(0, 40),
                px: e.scrollHeight - e.clientHeight}));
  let own = false;
  for (const s of document.styleSheets) try { own = own || [...s.cssRules].some(r => r instanceof CSSPageRule) } catch {}
  return {small: Object.values(small).sort((a, b) => a.pt - b.pt), cut, own};
}"""


def to_pdf(path: str, out_path: str, root) -> dict:
    """Print a project page as a PDF, on A4 unless its @page rule says otherwise, and look at every page of it.
    A Word, PowerPoint or Excel file goes through LibreOffice instead."""
    from .office import renderer
    dst = safe(out_path, root)
    if dst.suffix.lower() != ".pdf":
        raise ValueError("out_path must end in .pdf")
    if (src := safe(path, root)).suffix.lower() in (".docx", ".pptx", ".xlsx", ".xlsm"):
        made = renderer(src.suffix)[1](str(src), root)["pdf"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(made, dst)
        return _pdf_result(dst, root, [])
    p, base_dir = _target(path, root)
    with _open(p, base_dir, (794, 1123)) as (page, seen):  # A4 at 96 dpi
        page.emulate_media(media="print")
        page.wait_for_timeout(500)
        _screens(page, 40)  # brings in pictures that load only when they're reached
        m = page.evaluate(_PRINT, MIN_PT)
        gap = "0" if m["own"] else "15mm"
        dst.parent.mkdir(parents=True, exist_ok=True)
        page.pdf(path=str(dst), format="A4", print_background=True, prefer_css_page_size=True,
                 margin={k: gap for k in ("top", "right", "bottom", "left")})
    bad = [f"{x['url'].split('/', 3)[-1]} didn't load ({'only files in the project can be used' if x.get('blocked') else x['error']})"
           for x in seen["failed"][:5]]
    bad += [f"{c['what']!r} cuts off {c['px']} px of its content at the bottom: make it fit." for c in m["cut"]]
    if m["small"]:
        bad.append(f"Text too small for paper, which needs {MIN_PT} pt or more: "
                   + ", ".join(f"{x['text']!r} {x['pt']} pt" for x in m["small"][:10])
                   + (f" and {len(m['small']) - 10} more styles" if len(m["small"]) > 10 else "") + ".")
    return _pdf_result(dst, root, bad)


def _pdf_result(dst: Path, root, bad: list[str]) -> dict:
    from .office import deck
    r = deck.pdf_pages(dst, root)
    bad += [f"Page {i} is almost empty, probably spilled over from page {i - 1}." for i in r["empty"] if i > 1]
    more = " (the picture here has only the first 12)" if r["pages"] > 12 else ""
    return {"path": str(dst), "pages": r["pages"], "problems": bad, "screenshot": r["sheet"],
            "each_page": f"{r['pngs'][0]} to {Path(r['pngs'][-1]).name}{more}"}


# ---- playing it ---------------------------------------------------------------
PLAY_MAX = 40
_START = re.compile(r"\b(start|play|begin|launch|new game|enter|go|tap|click)\b", re.I)
_AGAIN = re.compile(r"\b(again|restart|retry|continue|resume|next|respawn|try)\b", re.I)


def _press(page, rx) -> str | None:
    """Click the first visible button whose label matches; returns its label."""
    for b in page.locator("button:visible, [role=button]:visible, a.button:visible, input[type=button]:visible").all()[:30]:
        try:
            label = (b.inner_text(timeout=300) or b.get_attribute("aria-label") or b.get_attribute("value") or "").strip()
            if rx.search(label):
                b.click(timeout=1000)
                return label[:40]
        except Exception:
            continue
    return None


def _diff(a: bytes, b: bytes) -> float:
    """Share of pixels that visibly changed between two screenshots."""
    import io
    from PIL import Image, ImageChops
    x, y = (Image.open(io.BytesIO(i)).convert("L").resize((360, 225)) for i in (a, b))
    h = ImageChops.difference(x, y).histogram()
    return round(sum(h[12:]) / (360 * 225), 4)


def play(path: str, root, seconds: float = 20, out: str | Path | None = None, tag: str = "play") -> dict:
    """Use the page for a while and say what happened.

    A canvas page is started and steered with mouse and keys; any page is photographed at a desktop size, checked
    after a window resize, and (if it isn't a canvas page) at phone width. Returns measured facts, plain-words
    problems and the screenshots joined into one sheet."""
    p, base_dir = _target(path, root)
    seconds = max(3, min(float(seconds), PLAY_MAX))
    out = Path(out) if out else base_dir / ".luma" / "render" / p.stem
    out.mkdir(parents=True, exist_ok=True)
    shots: list[tuple[str, bytes]] = []
    f: dict = {"seconds": round(seconds)}
    with _open(p, base_dir, (1440, 900)) as (page, seen):
        page.wait_for_timeout(900)
        f.update(page.evaluate(_LAYOUT))
        first = page.screenshot()
        canvas = (f["canvas_share"] or 0) >= GAME
        f["canvas_page"] = canvas
        if canvas:
            shots.append(("start", first))
            f["started_with"] = _press(page, _START)
            if not f["started_with"]:
                for act in (lambda: page.keyboard.press("Enter"), lambda: page.mouse.click(720, 560),
                            lambda: page.keyboard.press("Space")):
                    act()
                    page.wait_for_timeout(150)
                f["started_with"] = "Enter, click, Space"
            t0, marks, keys = time.monotonic(), [0.2, 0.6, 1.0], ["ArrowLeft", "ArrowUp", "ArrowRight", "ArrowDown"]
            page.keyboard.down("Space")
            held, beat = None, 0
            while (t := time.monotonic() - t0) < seconds:
                page.mouse.move(720 + 460 * math.sin(t * 1.3), 600 + 190 * math.sin(t * 0.7))
                if int(t) > beat:
                    beat = int(t)
                    if held:
                        page.keyboard.up(held)
                    held = keys[beat % 4]
                    page.keyboard.down(held)
                    if beat % 4 == 0:  # play on after losing: an Again button, or else Space and a click
                        if _press(page, _AGAIN):
                            f["restarts"] = f.get("restarts", 0) + 1
                        else:
                            page.keyboard.up("Space")
                            page.keyboard.down("Space")
                            page.mouse.down()
                            page.mouse.up()
                if marks and t >= seconds * marks[0] - 0.3:
                    shots.append((f"{round(t)} s in", page.screenshot()))
                    marks.pop(0)
                page.wait_for_timeout(40)
            if held:
                page.keyboard.up(held)
            a = page.screenshot()
            page.mouse.move(400, 500)
            page.wait_for_timeout(600)
            b = page.screenshot()
            f["moving"] = _diff(a, b) > 0.0004
            f["changed_after_start"] = _diff(first, shots[1][1] if len(shots) > 1 else a) > 0.004
            f["fps"] = page.evaluate("() => new Promise(r => { let n = 0; const t = performance.now(); "
                                     "(function f() { n++; performance.now() - t > 1000 ? r(n) : requestAnimationFrame(f) })() })")
            page.set_viewport_size({"width": 1100, "height": 640})
            page.wait_for_timeout(500)
            f["canvas_share_resized"] = page.evaluate(_LAYOUT)["canvas_share"]
        else:
            shots, f["screens"] = _screens(page, 6)
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(500)
            f["sideways_scroll_phone"] = page.evaluate(_LAYOUT)["sideways_scroll"]
            shots.append(("phone width", page.screenshot()))
    f["errors"] = (seen["page"] + seen["console"])[:6]
    f["blocked"] = [x["url"] for x in seen["failed"]][:5]
    return {"ok": not f["errors"] and f.get("moving") is not False, "facts": f, "problems": problems(f),
            "sheet": str(_sheet(shots, out / f"{tag}.jpg"))}


def problems(f: dict) -> list[str]:
    """What's plainly wrong, worst first, in words the builder can act on."""
    out = []
    if f.get("errors"):
        out.append("It throws errors while being used: " + "; ".join(f["errors"][:3]))
    if f.get("blocked"):
        out.append("It loads files from the internet, which must work offline: " + ", ".join(f["blocked"][:3]))
    if f.get("canvas_page"):
        if not f.get("changed_after_start"):
            out.append("Nothing happened after pressing Start (tried a Start button, then Enter, a click and Space).")
        elif f.get("moving") is False:
            out.append(f"The picture froze: nothing moved after {f['seconds']} s of use.")
        lo = min(f.get("canvas_share") or 0, f.get("canvas_share_resized", 1) or 0)
        if lo < 0.85:
            out.append(f"The canvas fills only {round((f.get('canvas_share') or 0) * 100)}% of a 1440x900 window and "
                       f"{round((f.get('canvas_share_resized') or 0) * 100)}% after the window is resized. "
                       "It should fill the window edge to edge at any size.")
        if f.get("fps") and f["fps"] < 40:
            out.append(f"It runs at {f['fps']} frames a second; it should hold 60.")
    if f.get("sideways_scroll"):
        out.append("The page scrolls sideways on a desktop window.")
    if f.get("sideways_scroll_phone"):
        out.append("The page scrolls sideways at phone width.")
    return out


def _sheet(shots: list[tuple[str, bytes]], dst: Path, w: int = 800, h: int = 500, cols: int = 2) -> Path:
    """Join pictures into one, cols per row, each labelled with what it is."""
    import io
    from PIL import Image, ImageDraw
    cols = min(cols, len(shots))
    im = Image.new("RGB", (w * cols, (h + 22) * math.ceil(len(shots) / cols)), (24, 24, 24))
    d = ImageDraw.Draw(im)
    for i, (name, data) in enumerate(shots):
        s = Image.open(io.BytesIO(data)).convert("RGB")
        s.thumbnail((w, h))
        x, y = (i % cols) * w, (i // cols) * (h + 22)
        d.text((x + 6, y + 5), name, fill=(235, 235, 235))
        im.paste(s, (x + (w - s.width) // 2, y + 22))
    im.save(dst, quality=88)
    return dst
