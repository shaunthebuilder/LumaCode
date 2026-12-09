"""app_check: open a project .html page in headless Chrome (offline), report errors, run actions, screenshot."""
from __future__ import annotations

import functools
import http.server
import threading
import time
from pathlib import Path

from .office.deck import safe

TOTAL_S = 45
STEP_MS = 5000


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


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


def check(path: str, root, actions: list | None = None) -> dict:
    p = safe(path, root)
    if p.suffix == ".swift" or p.name == "Package.swift" or (p.is_dir() and (p / "Package.swift").exists()):
        raise ValueError("not supported yet: run swift build with the shell tool")
    if p.suffix.lower() not in (".html", ".htm") or not p.is_file():
        raise ValueError(f"{path} must be an existing .html file in the project")
    if actions is not None and not isinstance(actions, list):
        raise ValueError("actions must be a list")
    base_dir = Path(root).resolve() if root is not None else p.parent
    deadline = time.monotonic() + TOTAL_S
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(base_dir)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/"
    url = base + "/".join(p.relative_to(base_dir).parts)
    shot = base_dir / ".luma" / "render" / p.stem / "app.png"
    console, perrs, failed, steps = [], [], [], []
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", headless=True)
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 800})
                page.set_default_timeout(15_000)

                def route(r):
                    if r.request.url.startswith(base):
                        r.continue_()
                    else:
                        r.abort("blockedbyclient")
                page.route("**/*", route)
                page.on("console", lambda m: m.type == "error" and console.append(m.text[:300]))
                page.on("pageerror", lambda e: perrs.append(str(e)[:300]))
                page.on("requestfailed", lambda r: failed.append(
                    {"url": r.url[:200], "error": r.failure or "failed",
                     "blocked": not r.url.startswith(base)}))
                page.on("response", lambda r: r.status >= 400 and failed.append({"url": r.url[:200], "error": f"HTTP {r.status}"}))
                page.goto(url, wait_until="load")
                page.wait_for_timeout(500)
                for a in actions or []:
                    if time.monotonic() > deadline:
                        steps.append({"action": a, "ok": False, "error": "timed out (45 s total)"})
                        break
                    try:
                        steps.append({"action": a, "ok": True, **_step(page, a, deadline)})
                    except Exception as ex:
                        steps.append({"action": a, "ok": False, "error": str(ex).split("\n")[0][:200]})
                shot.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(shot))
            finally:
                browser.close()
    finally:
        srv.shutdown()
        srv.server_close()
    ok = not console and not perrs and not failed and all(s["ok"] for s in steps)
    return {"ok": ok, "console_errors": console, "page_errors": perrs, "failed_requests": failed,
            "steps": steps, "screenshot": str(shot)}
