"""What a chat has open to look at: one page, kept between calls so the model can use what it built step by step, and the
project's own server when the page needs one. The page is offline and separate from the chat's web browser (browser.py)."""
from __future__ import annotations

import asyncio
import difflib
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import appcheck, checks, explain, policy
from .server import Server, ports_of

log = logging.getLogger("lumad.preview")
PAGE_IDLE = 600  # seconds an unused page stays open (150 to 300 MB)
CHECK_S = 120
DATA_FILES = {".json", ".toml", ".md"}  # a running app writes these itself


def stamp(folder: str | Path) -> tuple[float, int]:
    """Changes when any source file under folder does."""
    times = [p.stat().st_mtime for p in checks.project_files(str(folder)) if p.suffix.lower() not in DATA_FILES and p.exists()]
    return (max(times, default=0.0), len(times))


def faults(r: dict, app: bool = False) -> list[str]:
    """What must be fixed in a check's result, in words."""
    out = [f"It throws an error: {e}" for e in r.get("page_errors") or []]
    out += [f"The console shows an error: {e}" for e in r.get("console_errors") or [] if "ERR_BLOCKED_BY_CLIENT" not in e]
    for f in r.get("failed_requests") or []:
        if not f.get("blocked"):
            out.append(f"{f['url'].split('/', 3)[-1]} didn't load ({f['error']})")
        elif not app:  # a page is one file that works offline; an app may well have an outside service
            out.append(f"It loads {f['url']} from the internet, and has to work offline")
    return [*out, *(r.get("problems") or [])]


class Preview:
    def __init__(self, sess):
        self.s = sess
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="preview")  # Playwright's pages belong to one thread
        self.lock = asyncio.Lock()
        self.server: Server | None = None
        self.cm = self.page = self.seen = self.controls = None
        self.tag = ""
        self.on: tuple[str, str] | None = None  # ("file", its path) or ("app", the address under the server)
        self.at = None        # the stamp of what's open
        self.audits: dict = {}  # {on: (stamp, the full audit)}
        self.timer: asyncio.TimerHandle | None = None

    # -- the browser's thread
    async def _run(self, fn, *a):
        limit = CHECK_S
        job = asyncio.get_running_loop().run_in_executor(self.pool, fn, *a)
        try:
            return await asyncio.wait_for(asyncio.shield(job), limit)
        except asyncio.TimeoutError:
            await asyncio.to_thread(appcheck._end_browser, self.tag)  # its code never came back, so nothing else gets through
            await asyncio.wait({job}, timeout=20)
            if job.done():
                job.exception()
            await asyncio.get_running_loop().run_in_executor(self.pool, self._shut)
            raise ValueError(f"the page stopped responding for {limit:.0f} s. Look for a loop in its code that never ends")

    def _shut(self) -> None:
        cm, self.cm, self.page, self.controls, self.on = self.cm, None, None, None, None
        if cm:
            try:
                cm.__exit__(None, None, None)
            except Exception as e:  # its browser is gone already
                log.info("closing a page: %s", str(e)[:200])

    def _open(self, on: tuple[str, str]) -> None:
        self._shut()
        root = Path(self.s.meta["dir"]).resolve()
        self.tag = appcheck.new_tag()
        where = self.where(on)
        cm = appcheck._open(None if where else Path(on[1]), root, appcheck.SIZES["desktop"], limit=None, tag=self.tag, **where)
        self.page, self.seen = cm.__enter__()
        self.cm, self.on, self.controls = cm, on, appcheck.Controls(self.page)
        self.page.wait_for_timeout(500)

    def _check(self, on: tuple[str, str] | None, actions: list | None, now: tuple) -> dict:
        app, going_on = (on or self.on)[0] == "app", on is None
        if on:
            self._open(on)
            self.at = now
        else:
            for k in ("console", "page", "failed"):
                self.seen[k].clear()  # said already
        key = self.on
        before = self.page.evaluate("() => document.body ? document.body.innerText : ''").splitlines() if actions else []
        had = self.audits.get(key)
        full = False if going_on else had[1] if had and had[0] == now else True
        r = appcheck.report(self.page, self.seen, self.out(key), actions, self.controls, full, press=not app)
        audit = r.pop("_audit")
        if full is True:
            self.audits[key] = (now, audit)
        if (r["layout"].get("canvas_share") or 0) >= appcheck.GAME:
            r["notes"].append("This looks like a game: play: 20 plays it for 20 seconds and says what happens.")
        if actions:
            after = self.page.evaluate("() => document.body ? document.body.innerText : ''").splitlines()
            lines = [x for x in difflib.ndiff(before, after) if x[:2] in ("+ ", "- ") and x[2:].strip()]
            r["changed"] = [x[:120] for x in lines[:12]] or "no text changed"
        return r

    def out(self, on: tuple[str, str]) -> Path:
        return Path(self.s.meta["dir"]).resolve() / ".luma" / "render" / ("app" if on[0] == "app" else Path(on[1]).stem)

    def where(self, on: tuple[str, str]) -> dict:
        """How appcheck reaches an app; nothing for a page that is a file."""
        return {"url": self.server.url.rstrip("/") + on[1], "ports": tuple(self.server.ports)} if on[0] == "app" else {}

    # -- the project's server
    async def serve(self, command: str, port, more=None) -> None:
        """Have this command running on this port, with the code as it is now."""
        if not isinstance(command, str) or not command.strip():
            raise ValueError("command must be the shell command that starts the server")
        ports, root = ports_of(port, more), self.s.meta["dir"]
        d = policy.decide_shell(self.s.ctx, command)
        if d.verdict in ("deny", "ask"):
            raise ValueError(f"not started: {d.reason}")
        old = self.server
        if old and old.alive and (old.command, old.ports) == (command, ports) and (await asyncio.to_thread(stamp, root))[0] <= old.started:
            return
        await self.stop()
        new = Server(command, ports, root, self.s.walls())
        run = {"at": time.time(), "ok": False, "cmd": command}  # starting the app runs its code, as proof.unrun wants to know
        self.s.runs = [*getattr(self.s, "runs", [])[-20:], run]
        try:
            await asyncio.to_thread(new.start)
            run["ok"] = True
        except asyncio.CancelledError:
            await asyncio.to_thread(new.stop)
            raise
        self.server = new
        self.s.meta["app"] = {"command": command, "port": ports[0], "more_ports": ports[1:]}
        self.s.save()
        await self.s.emit("app", {"state": "running", "url": new.url, "command": command})

    async def stop(self) -> None:
        old, self.server = self.server, None
        if old:
            await asyncio.to_thread(old.stop)
            await self.s.emit("app", {"state": "stopped", "command": old.command})

    # -- what the tool and the end-of-turn check call
    def _aim(self, path: str | None, server: bool) -> tuple[str, str]:
        path, running = (path or "").strip(), self.server is not None and self.server.alive
        if server or (running and path.startswith("/") and not Path(path).exists()):
            self.s.app_path = "/" + path.lstrip("/")
            return "app", self.s.app_path
        p, _ = appcheck._target(path, self.s.meta["dir"])
        return "file", str(p)

    async def check(self, path: str | None = None, actions: list | None = None, command: str | None = None, port=None, more=None) -> dict:
        async with self.lock:
            root = self.s.meta["dir"]
            if command:
                await self.serve(command, port, more)
            going_on = not path and not command
            if going_on and not self.on:
                raise ValueError("no page is open: give path, the .html file to open")
            on = None if going_on else self._aim(path, bool(command))
            app = (on or self.on)[0] == "app"
            if app and not (self.server and self.server.alive):
                raise ValueError("the server has stopped: give its command and port again")
            now = await asyncio.to_thread(stamp, root if app else os.path.dirname((on or self.on)[1]))
            if on and on[0] == "file" and not actions and await asyncio.to_thread(explain.is_one, on[1]):  # it knows its chapters
                r = await asyncio.to_thread(explain.check, Path(on[1]), self.out(on))
                self.keep(on, now, r)
                return r
            stale = going_on and now != self.at
            self.timer and self.timer.cancel()
            try:
                r = await self._run(self._check, on, actions, now)
            finally:
                self.timer = asyncio.get_running_loop().call_later(PAGE_IDLE, lambda: asyncio.ensure_future(self.close(server=False)))
            if stale:
                r["notes"].insert(0, "The files have changed since this page was opened: give path to see the new version.")
            if app and (said := self.server.news()):
                r["server_said"] = said
            if app and not self.server.used and any(isinstance(a, dict) and ("fill" in a or "click" in a) for a in actions or []):
                self.server.used = True
                r["notes"].append("What you save here stays in the app's own data: take your test entries out before you finish.")
            if on:
                self.keep(on, now, r)
            return r

    async def play(self, path: str | None, seconds: float, command: str | None = None, port=None, more=None) -> dict:
        async with self.lock:
            if command:
                await self.serve(command, port, more)
            on = self._aim(path, bool(command)) if path or command else self.on
            if not on:
                raise ValueError("no page is open: give path, the .html file to open")
            now = await asyncio.to_thread(stamp, self.s.meta["dir"] if on[0] == "app" else os.path.dirname(on[1]))
            r = await asyncio.to_thread(appcheck.play, on[1], self.s.meta["dir"], seconds, self.out(on), "play", **self.where(on))
            self.keep(on, now, {**r, "played": round(seconds)})
            return r

    def keep(self, on: tuple[str, str], now: tuple, r: dict) -> None:
        """Remember what this version was found to be, for the check at the end of the turn (proof.py)."""
        proofs = self.s.__dict__.setdefault("proofs", {})
        old = proofs.get(on)
        rec = {"stamp": now, "problems": faults(r, on[0] == "app"), "checked": r.get("checked", ""), "game": ((r.get("layout") or {}).get("canvas_share") or 0) >= appcheck.GAME, "as_file": r.get("as_file", ""),
               "phone": r.get("on_a_phone", ""), "design": r.get("design") or []}
        if r.get("played"):
            rec.update(problems=r["problems"], checked=f"played for {r['played']} s", game=True)
        if old and old["stamp"] == now:
            if old["checked"].startswith("played") and not r.get("played"):
                return  # playing it says more than looking at its title
            rec["sent"] = old.get("sent", False)
        proofs[on] = rec

    async def close(self, server: bool = True) -> None:
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if self.cm:
            async with self.lock:
                await asyncio.get_running_loop().run_in_executor(self.pool, self._shut)
        if server:
            await self.stop()


def of(sess) -> Preview:
    if getattr(sess, "preview", None) is None:
        sess.preview = Preview(sess)
    return sess.preview
