"""app_check: open a project .html page or its running server in headless Chrome (offline), use it, measure what's wrong
with it and photograph all of it. preview.py keeps the page open between a chat's calls.
play(): use the page the way a person would (press Start, steer, keep going) and report what was seen and measured.
look(): pictures for a reviewer, on a desktop window and a phone. to_pdf(): print a page as a PDF and check its pages.
to_picture(): a drawing or a page as one .png of exactly the size asked for."""
from __future__ import annotations

import contextlib
import functools
import http.server
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from .office.deck import safe

TOTAL_S = 45
STEP_MS = 5000
SCREENS = 8  # pictures of one long page, top to bottom
OPEN_S = 150  # a page still busy after this is stuck in a loop of its own, and its browser is ended
SIZES = {"desktop": (1280, 800), "phone": (390, 844), "tablet": (820, 1180)}
GPU = ["--use-angle=metal", "--enable-gpu"] if sys.platform == "darwin" else []  # without these a headless Chrome draws 3D on the processor, at a third of the speed
GAME = 0.12  # a canvas this big a share of the window makes the page a game or a canvas app


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        """Also note what a page can load from this server and not from a file: _as_file."""
        to, asked = self.headers.get("Sec-Fetch-Dest"), getattr(self.server, "asked", None)
        how = "fetch" if to == "empty" else "a worker" if to == "worker" else "a module" if to == "script" and self.headers.get("Sec-Fetch-Mode") == "cors" else ""
        if how and asked is not None:
            asked[unquote(urlsplit(self.path).path).lstrip("/")] = how
        super().do_GET()

    def translate_path(self, path):
        """A link inside the project must not open a file outside it: this server runs outside the sandbox."""
        p, root = os.path.realpath(super().translate_path(path)), os.path.realpath(self.directory)
        return p if p == root or p.startswith(root + os.sep) else os.path.join(root, ".outside-the-project")


class Controls:
    """The page's buttons, links and fields by number, as the last look listed them."""

    def __init__(self, page):
        self.page, self.handle, self.lines = page, None, []

    def look(self) -> list[str]:
        from .browser import _SNAP
        self.handle = self.page.evaluate_handle(_SNAP)
        self.lines = self.handle.evaluate("s => s.data.lines")
        return self.lines

    def get(self, n: int):
        el = self.handle.evaluate_handle("(s, i) => s.els[i] || null", n - 1).as_element() if self.handle and n > 0 else None
        if el is None or not el.evaluate("e => e.isConnected"):
            raise ValueError(f"there's no control {n} on the page any more" if el else f"there's no control {n}. {self.names()}")
        return el

    def names(self) -> str:
        return "The controls are: " + ("; ".join(f"{i} {x[:50]}" for i, x in enumerate(self.lines[:15], 1)) or "none")

    def find(self, what, t: int):
        """An element by its number, a CSS selector or the words on it, in that order."""
        if isinstance(what, bool) or not isinstance(what, (int, str)) or what == "":
            raise ValueError("name a control by its number, its words or a CSS selector")
        if isinstance(what, int):
            return self.get(what)
        end, fresh = time.monotonic() + t / 1000, False
        while True:
            try:
                hits = [e for e in self.page.query_selector_all(what) if e.is_visible()]
            except Exception:  # words, not a selector
                hits = []
            if hits:
                return hits[0]
            said = [re.search(r'"(?:[^"\\]|\\.)*"', x) for x in (self.look() if fresh else self.lines)]
            names, want = [json.loads(m[0]).lower() if m else "" for m in said], what.strip().lower()
            for fits in (lambda n: n == want, lambda n: n.startswith(want) and not want.isdigit()):
                if at := [i for i, n in enumerate(names, 1) if fits(n)]:
                    return self.get(at[0])
            if want.isdigit():  # on a calculator "7" is a key; anywhere else it's the seventh control
                return self.get(int(want))
            if time.monotonic() > end:
                raise ValueError(f"nothing on the page is called or matches {what!r}. {self.names()}")
            fresh = True
            self.page.wait_for_timeout(120)


ACTIONS = "click, fill, select, press, hover, drag, scroll, size, dark, reload, wait_ms, expect_text, expect_gone, expect_disabled, eval"
_SAME = {"tap": "click", "choose": "select", "key": "press", "wait": "wait_ms", "expect": "expect_text", "type": "fill"}
_ON, _TEXT = ("into", "selector", "target", "control", "element", "field", "ref"), ("text", "value", "with", "option")


def in_words(actions):
    """The actions in this tool's words, one to an object. Models also write them the way other browser tools do:
    {"type": "Ada", "into": "Name"}, {"action": "click", "selector": "#go"} or {"click": "Save", "expect_text": "Ada"}."""
    if isinstance(actions, str):
        try:
            actions = json.loads(actions)
        except ValueError:
            raise ValueError('actions must be a list such as [{"click": "Save"}]')
    actions, verbs = [actions] if isinstance(actions, dict) else actions, ACTIONS.split(", ")
    if not isinstance(actions, list):
        return actions
    out = []
    for a in actions:
        if not isinstance(a, dict):
            out.append(a)
            continue
        rest, said = dict(a), []
        for k in a:
            if k in verbs:
                said.append((k, rest.pop(k)))
        if not said:
            named = next((k for k in ("action", "type") if isinstance(a.get(k), str) and "into" not in a
                          and _SAME.get(a[k].lower(), a[k].lower()) in verbs), None)
            k = named or next((k for k in _SAME if k in a), None)
            if not k:
                out.append(a)
                continue
            word = rest.pop(k)
            on = next((rest.pop(x) for x in _ON if x in rest), None)
            if named:
                verb = _SAME.get(word.lower(), word.lower())
                if on is None and verb not in ("fill", "select"):
                    on = next(iter(rest.values()), True)
            elif k == "type" and on is not None:  # {"type": what, "into": where}
                verb, rest["text"] = "fill", word
            else:
                verb, on = _SAME[k], word
            said = [(verb, on)]
        text = next((rest[x] for x in _TEXT if x in rest), None)
        for verb, on in said:
            out.append({verb: on, **({"text": text} if verb in ("fill", "select") and text is not None else {}), **({"to": rest["to"]} if verb == "drag" and "to" in rest else {})})
    return out


def _step(page, a: dict, deadline: float, controls: Controls | None = None) -> dict:
    from .browser import KEYS
    t = max(500, min(STEP_MS, int((deadline - time.monotonic()) * 1000)))
    if not isinstance(a, dict) or len(a) == 0:
        raise ValueError("action must be an object")
    controls = controls or Controls(page)
    if "click" in a:
        controls.find(a["click"], t).click(timeout=t)
    elif "fill" in a:
        controls.find(a["fill"], t).fill(str(a.get("text", "")), timeout=t)
    elif "select" in a:
        el, want = controls.find(a["select"], t), str(a.get("text", ""))
        try:
            el.select_option(label=want, timeout=min(t, 1500))
        except Exception:
            el.select_option(value=want, timeout=min(t, 1500))
    elif "press" in a:
        key = str(a["press"])
        page.keyboard.press(KEYS.get(key.lower(), key))
    elif "hover" in a:
        controls.find(a["hover"], t).hover(timeout=t)
    elif "drag" in a:
        one, two = controls.find(a["drag"], t), controls.find(a.get("to"), t)
        one.scroll_into_view_if_needed(timeout=t)
        p, q = one.bounding_box(), two.bounding_box()
        page.mouse.move(p["x"] + p["width"] / 2, p["y"] + p["height"] / 2)
        page.mouse.down()
        page.mouse.move(q["x"] + q["width"] / 2, q["y"] + q["height"] / 2, steps=12)
        page.mouse.up()
    elif "scroll" in a:
        if a["scroll"] in ("down", "up"):
            page.evaluate(_SCROLLER)
            page.evaluate("d => __lumaScroll.scrollBy({top: d * innerHeight * 0.85, behavior: 'instant'})", 1 if a["scroll"] == "down" else -1)
        else:
            controls.find(a["scroll"], t).scroll_into_view_if_needed(timeout=t)
    elif "size" in a:
        w, h = SIZES.get(a["size"], ()) or a["size"] if isinstance(a["size"], (str, list)) else (0, 0)
        if not (isinstance(w, int) and isinstance(h, int) and 200 <= w <= 3000 and 200 <= h <= 3000):
            raise ValueError("size is phone, tablet, desktop or [width, height]")
        page.set_viewport_size({"width": w, "height": h})
        page.wait_for_timeout(250)
    elif "dark" in a:
        page.emulate_media(color_scheme="dark" if a["dark"] else "light")
        page.wait_for_timeout(150)
    elif a.get("reload"):
        page.reload(wait_until="load", timeout=t)
    elif "wait_ms" in a:
        page.wait_for_timeout(max(0, min(int(a["wait_ms"]), 10_000)))
    elif "expect_text" in a:
        try:
            page.wait_for_function("t => document.body && document.body.innerText.replace(/[\\u00a0\\u2009\\u202f]/g, ' ').toLowerCase().includes(t.toLowerCase())",
                                   arg=str(a["expect_text"]), timeout=t)
        except Exception:
            raise ValueError(f"the page doesn't show {str(a['expect_text'])[:80]!r}")
    elif "expect_gone" in a:
        try:
            page.wait_for_function("t => { const b = document.body && document.body.innerText.replace(/[\\u00a0\\u2009\\u202f]/g, ' '); return b != null && !b.includes(t) && !b.includes(t.toUpperCase()); }",
                                   arg=str(a["expect_gone"]), timeout=t)
        except Exception:
            raise ValueError(f"the page still shows {str(a['expect_gone'])[:80]!r}")
    elif "expect_disabled" in a:
        if not controls.find(a["expect_disabled"], t).is_disabled():
            raise ValueError(f"{str(a['expect_disabled'])[:80]!r} isn't disabled")
    elif "eval" in a:
        return {"result": repr(page.evaluate(a["eval"]))[:300]}
    else:
        raise ValueError(f"unknown action {sorted(a)}. There are: {ACTIONS}")
    return {}


def _target(path: str, root) -> tuple[Path, Path]:
    p = safe(path, root)
    if p.suffix == ".swift" or p.name == "Package.swift" or (p.is_dir() and (p / "Package.swift").exists()):
        raise ValueError("this is a Mac app, not a page")
    if p.suffix.lower() not in (".html", ".htm") or not p.is_file():
        raise ValueError(f"{path} must be an existing .html file in the project")
    return p, Path(root).resolve() if root is not None else p.parent


def new_tag() -> str:
    return f"--luma-page={uuid.uuid4().hex}"


def _end_browser(tag: str) -> None:
    """For a page whose own code never comes back: nothing else gets through to it. The tag is in its command line."""
    subprocess.run(["pkill", "-9", "-f", "--", tag], capture_output=True)  # the tag starts with dashes


@contextlib.contextmanager
def _open(p: Path | None, base_dir: Path, size: tuple[int, int], scale: float = 1, url: str = "", ports=(), limit: float | None = OPEN_S,
          tag: str = ""):
    """Serve base_dir on a throwaway local port and open p, offline; or open url, a page of the project's own server on
    those ports. Yields (page, seen). seen collects the errors; seen["another"]() is a new empty page beside this one,
    with its own storage and errors. tag names the browser for _end_browser."""
    srv = None
    if not url:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(base_dir)))
        srv.asked = {}
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        ports = (srv.server_address[1],)
        url = f"http://127.0.0.1:{ports[0]}/" + "/".join(quote(x) for x in p.relative_to(base_dir).parts)
    hosts = {f"{h}:{n}" for h in ("127.0.0.1", "localhost", "[::1]") for n in ports}
    tag = tag or new_tag()
    stuck = threading.Timer(limit, _end_browser, [tag]) if limit else None
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            # Everything but the page's own server goes to a proxy that isn't there: routing alone misses web sockets.
            # <-loopback> first: Chrome lets this Mac's own addresses past any proxy, and the last rule that fits wins.
            browser = pw.chromium.launch(headless=True, args=[tag, "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", *GPU],
                                         proxy={"server": "http://127.0.0.1:9", "bypass": ",".join(["<-loopback>", *sorted(hosts)])})
            if stuck:
                stuck.daemon = True
                stuck.start()

            def another(size=size, scale=scale):
                seen = {"console": [], "page": [], "failed": []}

                def add(key: str, item) -> None:  # a crash inside a frame loop repeats 60 times a second
                    if item not in seen[key] and len(seen[key]) < 20:
                        seen[key].append(item)

                def route(r):
                    u = urlsplit(r.request.url)
                    if u.scheme in ("http", "https") and u.netloc not in hosts:
                        r.abort("blockedbyclient")
                    else:
                        r.continue_()
                page = browser.new_page(viewport={"width": size[0], "height": size[1]}, device_scale_factor=scale)
                page.set_default_timeout(15_000)
                page.route("**/*", route)
                page.on("console", lambda m: m.type == "error" and add("console", m.text[:300]))
                page.on("pageerror", lambda e: add("page", _where(e)))
                page.on("requestfailed", lambda r: r.failure != "net::ERR_ABORTED" and add("failed", {
                    "url": r.url[:200], "error": r.failure or "failed", "blocked": urlsplit(r.url).netloc not in hosts}))
                page.on("response", lambda r: r.status >= 400 and not r.url.endswith("/favicon.ico")
                        and add("failed", {"url": r.url[:200], "error": f"HTTP {r.status}"}))
                return page, seen
            try:
                page, seen = another()
                seen["another"], seen["asked"], seen["file"] = another, srv.asked if srv else {}, p
                page.goto(url, wait_until="load")
                yield page, seen
            finally:
                browser.close()
    finally:
        if stuck:
            stuck.cancel()
        if srv:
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


def _act(page, actions, deadline: float, controls: Controls | None = None) -> list[dict]:
    if actions is not None and not isinstance(actions, list):
        raise ValueError("actions must be a list")
    if actions and not controls:
        controls = Controls(page)
        controls.look()
    steps = []
    for a in actions or []:
        if time.monotonic() > deadline:
            steps.append({"action": a, "ok": False, "error": "timed out (45 s total)"})
            break
        try:
            steps.append({"action": a, "ok": True, **_step(page, a, deadline, controls)})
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
  return s ? {at: s.scrollTop, length: s.scrollHeight, view: s === d ? innerHeight : s.clientHeight,
              top: s === d ? 0 : Math.max(0, Math.round(s.getBoundingClientRect().top))} : {at: 0, length: 1, view: 1, top: 0};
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
    are. Scrolling, rather than one tall screenshot, also brings in what appears or loads only when it's reached. The last
    screen can't scroll its full height, and what it repeats is cut off: a reader takes it for things listed twice."""
    s = page.evaluate(_SCROLLER)
    n = max(1, math.ceil((s["length"] - 40) / max(1, s["view"])))
    shots = []
    _settle(page)
    if s["at"] > 40:  # the actions left it here, so this is what they led to
        shots.append(("after the actions", page.screenshot()))
    end = 0  # how far down the page the last picture reached
    for i in range(min(n, cap)):
        again = 0
        if n > 1:
            page.evaluate("y => __lumaScroll.scrollTo({top: y, behavior: 'instant'})", i * s["view"])
            page.wait_for_timeout(450)
            at = page.evaluate("() => __lumaScroll.scrollTop")
            again, end = round(end - at), at + s["view"]
        shots.append((f"screen {i + 1} of {n}", page.screenshot() if again < 8 else _below(page.screenshot(), s["top"] + again)))
    if n > 1:
        page.evaluate("() => __lumaScroll.scrollTo({top: 0, behavior: 'instant'})")
    return shots, n


def _below(png: bytes, y: int) -> bytes:
    import io
    from PIL import Image
    im, buf = Image.open(io.BytesIO(png)), io.BytesIO()
    im.crop((0, min(y, im.height - 40), im.width, im.height)).save(buf, "PNG")
    return buf.getvalue()


def check(path: str, root, actions: list | None = None) -> dict:
    """Open it once, from the start, and report everything (the live page of a chat is preview.py's)."""
    p, base_dir = _target(path, root)
    with _open(p, base_dir, SIZES["desktop"]) as (page, seen):
        page.wait_for_timeout(500)
        return report(page, seen, base_dir / ".luma" / "render" / p.stem, actions)


def report(page, seen: dict, out: Path, actions: list | None = None, controls: Controls | None = None,
           full: bool | dict = True, press: bool = True) -> dict:
    """Run the actions on an open page, then say what's there: errors, measured faults, the controls by number, pictures.
    full: also try it on a phone, in dark and by pressing its buttons, in a page of its own; or the result of having
    done that before to the same files."""
    from . import audit
    deadline = time.monotonic() + TOTAL_S
    controls = controls or Controls(page)
    if actions:
        controls.look()
    steps = _act(page, actions, deadline, controls)
    layout = page.evaluate(_LAYOUT)
    shots, n = _screens(page)
    a = {"problems": [], "notes": [], "pressed": 0, "looked_at": [], "phone": []}
    if full is True:
        fresh, _ = seen["another"]()
        try:
            a = audit.run(fresh, page.url, press=press and (layout["canvas_share"] or 0) < GAME)
        finally:
            fresh.context.close()
        a["as_file"] = _as_file(page.url, seen)
    elif full:
        a = full
    if actions or not full:  # what the actions led to is only on this page
        now, notes = audit.words({"now": audit.measure(page)})
        a = {**a, "problems": list(dict.fromkeys([*now, *a["problems"]])), "notes": list(dict.fromkeys([*notes, *a["notes"]]))}
    out.mkdir(parents=True, exist_ok=True)
    shot, one = out / "app.png", {}
    if len(shots) > 1:  # shrunk to fit one picture, a missing price or a wrong pill is too small to notice
        one["pictures"] = [str(_rows([[(*x, 1280, 800)] for x in shots[i:i + 2]], out / f"page-{i // 2 + 1}.jpg")) for i in range(0, len(shots), 2)]
        if a["phone"]:
            one["pictures"].append(str(_rows([[(*x, 390, 844) for x in a["phone"]]], out / "page-phone.jpg")))
    if n > SCREENS:
        one["not_shown"] = f"the page is {n} screens long; only the first {SCREENS} were photographed"
    if not a["phone"]:
        shot.write_bytes(shots[0][1]) if len(shots) == 1 else _sheet(shots, shot, 640, 400)
    else:
        phones = a["phone"]
        if len(shots) == 1 and len(phones) == 1:
            rows = [[(*shots[0], 1280, 800), (*phones[0], 370, 800)]]
        else:
            rows = [[(*x, 1280, 800) for x in shots]] if len(shots) == 1 else [[(*x, 640, 400) for x in shots[i:i + 2]] for i in range(0, len(shots), 2)]
            rows.append([(*x, 260, 560) for x in phones])
        _rows(rows, shot)
    ok = not (seen["console"] or seen["page"] or seen["failed"] or a["problems"]) and all(s["ok"] for s in steps)
    r = {"ok": ok, "problems": a["problems"], "console_errors": list(seen["console"]), "page_errors": list(seen["page"]),
         "failed_requests": list(seen["failed"]), "steps": steps, "notes": a["notes"]}
    if a.get("design"):
        r["design"] = a["design"]
    if a["looked_at"]:
        r["checked"] = " and ".join(filter(None, [", ".join(a["looked_at"]), f"{a['pressed']} button{'s' if a['pressed'] != 1 else ''} pressed" if a["pressed"] else ""]))
    if a.get("as_file"):
        r["as_file"] = a["as_file"]
    if a.get("sideways"):
        r["on_a_phone"] = a["sideways"]
    r["controls"] = [f"{i} {x}" for i, x in enumerate(controls.look()[:40], 1)]
    return {**r, "layout": {**layout, "screens": n}, "screenshot": str(shot), **one, "_audit": a}


def _as_file(url: str, seen: dict) -> str:
    """What breaks when the user opens the .html itself: a browser lets a page from a file load no module, start no worker
    and fetch nothing. A page that shows the same without its fetch has a way round it."""
    asked = dict(seen["asked"])
    if not asked:
        return ""
    if set(asked.values()) == {"fetch"}:
        shows = []
        for u in (url, seen["file"].as_uri()):
            page, _ = seen["another"]()
            try:
                page.goto(u, wait_until="load")
                page.wait_for_timeout(500)
                shows.append(page.evaluate("() => document.body ? document.body.innerText : ''"))
            finally:
                page.context.close()
        if shows[0] == shows[1]:
            return ""
    names = ", ".join(f"{n} ({how})" for n, how in list(asked.items())[:4])
    return (f"It breaks when the user opens the file itself, as the Open button does: a browser won't load {names} for a page from a file. "
            "Use plain <script src> without type=module and keep the data in the page or in such a script.")


def _files(shots: list[tuple[str, bytes]], out: Path, stem: str) -> str:
    """Save each picture on its own; returns the first path and the last name, for the model to open."""
    for old in out.glob(f"{stem}-*.png"):
        old.unlink()
    for i, (_, data) in enumerate(shots, 1):
        (out / f"{stem}-{i}.png").write_bytes(data)
    return f"{out}/{stem}-1.png" + (f" to {stem}-{len(shots)}.png" if len(shots) > 1 else "")


def look(path: str, root, actions: list | None = None, **where) -> tuple[str, list[Path], str]:
    """(type, pictures, what they show) for a reviewer: every screen of the page, then the page on a phone.
    A game is played for a while instead, since its first picture is only the title."""
    from . import audit, explain
    p, base_dir = (None, Path(root).resolve()) if where else _target(path, root)
    if p and not actions and explain.is_one(p):
        r = explain.check(p, base_dir / ".luma" / "render" / p.stem)
        return "web", [Path(x) for x in r["pictures"]], explain.SHOWN
    out = base_dir / ".luma" / "render" / (p.stem if p else "app")
    out.mkdir(parents=True, exist_ok=True)
    with _open(p, base_dir, SIZES["desktop"], **where) as (page, _):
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
            swipe = audit.sideways(page)
    if game:
        return "game", [Path(play(path, root, 10, out, "review", **where)["sheet"])], "One sheet: the title, then the game in play."
    _files(shots, out, "look")
    _sheet(phone, out / "look-phone.png", 390, 844, len(phone))
    pics = [out / f"look-{i}.png" for i in range(1, len(shots) + 1)]
    note = (f"Pictures 1 to {len(pics)} are the page on a desktop window, scrolled from top to bottom"
            if len(pics) > 1 else "Picture 1 is the page on a desktop window")
    if n > SCREENS:
        note += f" (the first {SCREENS} of {n} screens)"
    return "web", pics + [out / "look-phone.png"], (f"{note}. Picture {len(pics) + 1} is the same page on a phone, where things that sit side by side may stack"
                                              + (f": {len(phone)} screens side by side, as it's scrolled down." if len(phone) > 1 else ".")
                                              + (f" {swipe}" if swipe else ""))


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
  const lines = [...document.querySelectorAll('body *')].filter(e => { // a line to write on that nobody can write on
    const c = getComputedStyle(e), r = e.getBoundingClientRect(), said = (e.parentElement.textContent || '').trim();
    return !e.childElementCount && !e.textContent.replace(/[\\s_.]/g, '') && parseFloat(c.borderBottomWidth) > 0 && !parseFloat(c.borderTopWidth) && r.width > 0 && r.width < 75 && said.endsWith(':');
  }).slice(0, 5).map(e => ({after: e.parentElement.textContent.trim().slice(-30), mm: Math.round(e.getBoundingClientRect().width / 3.78)}));
  let own = false;
  for (const s of document.styleSheets) try { own = own || [...s.cssRules].some(r => r instanceof CSSPageRule) } catch {}
  return {small: Object.values(small).sort((a, b) => a.pt - b.pt), cut, lines, own};
}"""


def to_pdf(path: str, out_path: str, root) -> dict:
    """Print a project page as a PDF, on A4 unless its @page rule says otherwise, and look at every page of it.
    A Word, PowerPoint or Excel file goes through LibreOffice instead."""
    from . import audit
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
        try:
            design = audit.taste(page, sheet=True)
        except Exception as e:  # a page without a design check is still a page
            log.info("taste skipped: %s", e)
            design = []
        gap = "0" if m["own"] else "15mm"
        dst.parent.mkdir(parents=True, exist_ok=True)
        page.pdf(path=str(dst), format="A4", print_background=True, prefer_css_page_size=True,
                 margin={k: gap for k in ("top", "right", "bottom", "left")})
    bad = [f"{x['url'].split('/', 3)[-1]} didn't load ({'only files in the project can be used' if x.get('blocked') else x['error']})"
           for x in seen["failed"][:5]]
    bad += [f"{c['what']!r} cuts off {c['px']} px of its content at the bottom: make it fit." for c in m["cut"]]
    bad += [f"The line to write on after {x['after']!r} is only {x['mm']} mm long: give it 50 mm or more." for x in m["lines"]]
    if m["small"]:
        bad.append(f"Text too small for paper, which needs {MIN_PT} pt or more: "
                   + ", ".join(f"{x['text']!r} {x['pt']} pt" for x in m["small"][:10])
                   + (f" and {len(m['small']) - 10} more styles" if len(m["small"]) > 10 else "") + ".")
    return {**_pdf_result(dst, root, bad), **({"design": design} if design else {})}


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


def play(path: str, root, seconds: float = 20, out: str | Path | None = None, tag: str = "play", **where) -> dict:
    """Use the page for a while and say what happened.

    A canvas page is started and steered with mouse and keys; any page is photographed at a desktop size, checked
    after a window resize, and (if it isn't a canvas page) at phone width. Returns measured facts, plain-words
    problems and the screenshots joined into one sheet."""
    p, base_dir = (None, Path(root).resolve()) if where else _target(path, root)
    seconds = max(3, min(float(seconds), PLAY_MAX))
    out = Path(out) if out else base_dir / ".luma" / "render" / (p.stem if p else "app")
    out.mkdir(parents=True, exist_ok=True)
    shots: list[tuple[str, bytes]] = []
    f: dict = {"seconds": round(seconds)}
    with _open(p, base_dir, (1440, 900), **where) as (page, seen):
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


def _rows(rows: list[list[tuple]], dst: Path) -> Path:
    """Pictures of different shapes on one, row by row: each (label, data, the most width, the most height)."""
    import io
    from PIL import Image, ImageDraw
    laid = []
    for row in rows:
        cells = []
        for name, data, w, h in row:
            s = Image.open(io.BytesIO(data)).convert("RGB")
            s.thumbnail((w, h))
            cells.append((name, s))
        laid.append(cells)
    gap = 12
    im = Image.new("RGB", (max(sum(s.width + gap for _, s in r) - gap for r in laid), sum(max(s.height for _, s in r) + 22 for r in laid)), (24, 24, 24))
    d, y = ImageDraw.Draw(im), 0
    for r in laid:
        x = 0
        for name, s in r:
            d.text((x + 6, y + 5), name, fill=(235, 235, 235))
            im.paste(s, (x, y + 22))
            x += s.width + gap
        y += max(s.height for _, s in r) + 22
    im.save(dst, quality=88)
    return dst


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
