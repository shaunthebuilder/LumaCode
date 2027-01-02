"""lumad: the harness daemon. HTTP + WebSocket API on 127.0.0.1:7788.

Each session is a project folder plus one Qwen Code ACP subprocess. The daemon is
the ACP client and answers every session/request_permission through the gateway.
"""
from __future__ import annotations

import asyncio
import base64
import glob
import json
import logging
import logging.handlers
import os
import re

import signal
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from datetime import datetime
from types import SimpleNamespace
from pathlib import Path

import aiohttp
from aiohttp import WSCloseCode, WSMsgType, web

from . import apps, browser, clones, crafts, dates, gate, memory, mend, models, outputs, preview, proof, settings_api, skills, skills_api, upkeep
from .office import renderer
from .acp import AcpClient
from .config import (ALLOWED_HOSTS, TOKEN_FILE, ensure_token, APPROVALS, AUDIT, CONTEXT_FILE, DATA, HARNESS, HOST, LOG_FILE, PORT, PYTHON, QWEN_HOME_TEMPLATE,
                     QWEN_SH, SESSIONS, SHIMS, SRT)
from . import drafts, mcp_http, outside, pursue, search, second, ultra, undo, webproxy
from .improve import api as self_api, work as self_work
CONTEXT_WINDOW = 131072  # the model's real limit
VISION_MODELS = {"qwen4-35b-a3b"}  # Splash /v1/models: vision true, input text+image+pdf
# A ceiling, not the trigger: Qwen Code keeps 33K free for its summary, so it compacts at about 98K. Tests lower it.
PLAN_STALE = 15  # model calls without a plan update before its current step stops being called "now"
COMPACT_AT = float(os.environ.get("LUMA_COMPACT_AT", "0.85"))
COMPACTED = re.compile(r"IMPORTANT: This conversation .{0,200}?A compressed context will be sent for future messages"
                       r"(?: \(compressed from: (?P<sizes>[^)]*)\))?", re.S)
from .gateway import GW_HOST, GW_PORT, Gateway, build_card, go_ahead
from .judge import judge
from .pulse import Pulse
from .reviewer import review
from .policy import Ctx, Decision, decide_tool, load_policy

# Seconds of quiet before the model is released. At 10 s nearly every reply started cold (6 s to the first word, not
# 0.4), because reading an answer takes longer than that. It goes sooner when the Mac runs short of memory.
STANDBY_AFTER = 180
IDLE_CLOSE, IDLE_CLOSE_SHORT = 2 * 3600, 20 * 60  # a chat's helper processes (150 to 350 MB) close after this; short of memory: sooner
log = logging.getLogger("lumad")
RUN_WAIT = 180  # seconds a goal or loop waits for an approval before it carries on without; the user may well be looking
MAX_DENIED = 6  # refused steps a turn may work round before they count as follow-ups
MAX_FOLLOW_UPS = 5  # notes the harness may send to keep one turn going
EFFORTS = ("low", "medium", "high", "xhigh")  # Splash maps medium to high


CACHE, CACHE_MAX = DATA / "cache", 500_000_000  # what pip, npm and uv keep for all chats; emptied at a start when it's over this
# Closed to scripts besides the policy's list of logins: browsers' sign-ins and what you typed in a terminal.
PRIVATE = ["~/Library/Application Support/Google/Chrome", "~/Library/Application Support/Microsoft Edge", "~/Library/Application Support/Firefox",
           "~/Library/Application Support/BraveSoftware", "~/Library/Application Support/Arc", "~/Library/Safari", "~/Library/Cookies",
           "~/Library/Containers/com.apple.Safari", "~/Library/Messages", "~/Library/Mail", "~/.zsh_history", "~/.bash_history", "~/.zsh_sessions",
           "~/.claude.json", "~/.python_history", "~/.node_repl_history"]


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


# ---- audit and approvals ----------------------------------------------------
def audit(rec: dict) -> None:
    AUDIT.parent.mkdir(parents=True, exist_ok=True)
    new = not AUDIT.exists()
    with open(AUDIT, "a") as f:
        f.write(json.dumps({"ts": now(), **rec}) + "\n")
    if new:  # append-only from here on (user flag, no admin needed)
        subprocess.run(["chflags", "uappnd", str(AUDIT)], check=False)


def approvals_state() -> dict[str, dict]:
    out: dict[str, dict] = {}
    if APPROVALS.exists():
        for l in APPROVALS.read_text().splitlines():
            try:
                r = json.loads(l)
            except json.JSONDecodeError:
                continue
            if isinstance(r, dict) and r.get("id"):
                out.setdefault(r["id"], {}).update(r)
    return out


def plain_line(text: str, cap: int = 140) -> str:
    """The first line of a reply without its formatting, for a notification."""
    line = next((x.strip() for x in (text or "").splitlines() if x.strip() and not x.lstrip().startswith(("```", "|", "---"))), "")
    line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
    line = re.sub(r"^[#>*+\-\s]+|[*_`]", "", line)
    return line if len(line) <= cap else line[:cap].rsplit(" ", 1)[0] + "..."


def approvals_append(rec: dict) -> None:
    with open(APPROVALS, "a") as f:
        f.write(json.dumps(rec) + "\n")


# ---- how long a turn usually takes ------------------------------------------
# The interface shows it beside the ticking seconds, so waiting through a task is a choice and not a guess.
KEEP_TURNS = 40  # recent turn lengths, by kind: "run" for a goal or loop, "chat" for the rest
_TIMES: dict = {}


def times() -> list[dict]:
    """The saved turn lengths, read at most every 15 s, because every summary asks for one."""
    p = SESSIONS.parent / "turn_times.jsonl"
    if _TIMES.get("path") == p and time.monotonic() - _TIMES.get("at", 0) < 15:
        return _TIMES["rows"]
    rows = []
    try:
        for line in p.read_text().splitlines():
            if r := _event(line):
                rows.append(r)
    except OSError:
        pass
    _TIMES.update(path=p, at=time.monotonic(), rows=rows)
    return rows


def note_turn(kind: str, secs: float) -> None:
    """Remember how long one turn took, keeping only the recent ones."""
    p = SESSIONS.parent / "turn_times.jsonl"
    rows = times() + [{"k": kind, "t": round(secs, 1)}]
    try:
        p.write_text("".join(json.dumps(r) + "\n" for r in rows[-KEEP_TURNS:]))
    except OSError as e:
        log.info("turn times: could not save: %s", e)
    _TIMES.update(path=p, at=time.monotonic(), rows=rows[-KEEP_TURNS:])


def usual_secs(kind: str) -> int:
    """The median length of recent turns of this kind; 0 when there are too few to say anything."""
    t = sorted(r["t"] for r in times() if r.get("k") == kind and isinstance(r.get("t"), (int, float)))
    if len(t) < 3:
        return 0
    return round(t[len(t) // 2] if len(t) % 2 else (t[len(t) // 2 - 1] + t[len(t) // 2]) / 2)


def memory_short() -> bool:
    """macOS says it's running out of memory."""
    try:
        out = subprocess.run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"], capture_output=True, text=True, timeout=5)
        return int(out.stdout) >= 2
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


# ---- sessions ---------------------------------------------------------------
UI_DIR = Path(__file__).resolve().parent.parent / "ui"
UI_FILES = ("index.html", "app.css", "app.js", "drafts.js", "self.js")
VENDOR_NM = Path(__file__).resolve().parent.parent / "vendor" / "node_modules"
VENDOR_FILES = {"marked.min.js": "marked/lib/marked.umd.js", "purify.min.js": "dompurify/dist/purify.min.js",
                "highlight.min.js": "@highlightjs/cdn-assets/highlight.min.js",
                "hl-light.min.css": "@highlightjs/cdn-assets/styles/github.min.css",
                "hl-dark.min.css": "@highlightjs/cdn-assets/styles/github-dark.min.css"}
UI_HEADERS = {"Content-Security-Policy": f"default-src 'self'; img-src 'self' data: blob: http://127.0.0.1:{GW_PORT}; "
              f"frame-src http://127.0.0.1:{GW_PORT}; connect-src 'self' ws://127.0.0.1:{PORT} ws://localhost:{PORT}; frame-ancestors 'none'",
              "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-cache"}


def preview_key(s) -> str:
    """Per-session random 128-bit key for the gateway's /p/ preview route; created on first use and persisted."""
    k = s.meta.get("preview_key")
    if not k:
        k = s.meta["preview_key"] = secrets.token_hex(16)
        try:
            s.save()
        except (OSError, AttributeError):
            pass
    return k


def _event(line: str) -> dict | None:
    """One saved event; None for a line a crash cut short."""
    try:
        ev = json.loads(line)
    except ValueError:
        return None
    return ev if isinstance(ev, dict) else None


SAVE_EVERY, SAVE_AT = 2, 4000  # streamed text is saved after this many seconds or characters


def _piece(ev: dict) -> tuple[str, str] | None:
    """(kind, text) of a streamed piece of a reply or a thought that carries nothing else."""
    u = ev.get("update") if ev.get("type") == "update" and len(ev) == 3 else None
    if not isinstance(u, dict) or len(u) != 2 or u.get("sessionUpdate") not in ("agent_message_chunk", "agent_thought_chunk"):
        return None
    c = u.get("content")
    return (u["sessionUpdate"], c["text"]) if isinstance(c, dict) and len(c) == 2 and c.get("type") == "text" and isinstance(c.get("text"), str) else None


def join_pieces(lines) -> list[str]:
    """Saved events with the neighbouring pieces of one text as one event. Nine lines in ten were a single token."""
    out, last, parts = [], None, []

    def close():
        if last:
            last["update"]["content"]["text"] = "".join(parts)
            out.append(json.dumps(last))
    for line in lines:
        ev = _event(line) if "_chunk" in line else None
        p = _piece(ev) if ev else None
        if not p:
            close()
            last = None
            out.append(line)
        elif last and last["update"]["sessionUpdate"] == p[0]:
            parts.append(p[1])
        else:
            close()
            last, parts = ev, [p[1]]
    close()
    return out


def _told(lines) -> list[str]:
    """What the lines say, however the text is cut up: to check a joined file against the one it replaces."""
    out, kind = [], None
    for line in lines:
        p = _piece(_event(line) or {})
        if p and p[0] == kind:
            out[-1] += p[1]
        else:
            out.append(p[1] if p else line)
        kind = p and p[0]
    return out


class _Hold:
    """Takes a new reader's place while it's sent the saved events, so what happens meanwhile follows them."""

    def __init__(self):
        self.late: list[dict] = []

    async def send_json(self, ev: dict) -> None:
        self.late.append(ev)


class Session:
    waiting: dict | None = None  # streamed text not saved yet

    def __init__(self, daemon: "Daemon", meta: dict):
        self.d = daemon
        self.meta = meta
        self.dir = SESSIONS / meta["id"]
        self._events = self.dir / "events.jsonl"
        self.acp: AcpClient | None = None
        self.acp_sid: str | None = None
        self.queue: asyncio.Queue = asyncio.Queue()
        self.files_lock = asyncio.Lock()
        self.worker: asyncio.Task | None = None
        self.subscribers: set[web.WebSocketResponse] = set()
        self.tools: dict[str, dict] = {}
        self.last_request = meta.get("last_request", "")
        self.used_tokens = 0
        self.ctx = Ctx(meta["dir"], daemon.policy)
        self.busy = False
        self.mcp_ready = asyncio.Event()  # set when Qwen Code's tools/list reaches our /mcp
        self.mcp_waited = False
        self.aside: asyncio.Task | None = None  # a goal or loop run's work between turns (pursue.py)
        self.stop_asked = self.cut_off = self.stuck = False  # stuck: the harness ended the turn (gateway.Repeats)
        self.last_stop = None

    @property
    def id(self) -> str:
        return self.meta["id"]

    def preview_key(self) -> str:
        return preview_key(self)

    def project_path(self, rel: str) -> Path | None:
        """Resolve rel (relative or absolute) strictly inside the project dir; None if it escapes or is missing."""
        root = Path(self.meta["dir"]).resolve()
        p = Path(rel)
        p = (p if p.is_absolute() else root / p).resolve()
        if p != root and root not in p.parents:
            return None
        return p if p.exists() else None

    def save(self) -> None:
        tmp = self.dir / f"meta.json.{threading.get_ident()}.tmp"  # swapped in whole, so a crash can't leave half a file
        try:
            tmp.write_text(json.dumps(self.meta, indent=1))
            os.replace(tmp, self.dir / "meta.json")
        finally:
            tmp.unlink(missing_ok=True)

    def label(self) -> str:
        """What to call this chat in a notification."""
        return " ".join((self.meta.get("title") or self.meta.get("goal") or "LumaCode").split())[:60]

    def _tell_done(self) -> None:
        """Let the window and the Mac app know how a task ended; they decide whether it's worth a notification."""
        run, pulse = self.meta.get("run"), getattr(self.d, "pulse", None)
        if not pulse or self.meta.get("self") or self.meta.get("parent") or (self.last_stop == "cancelled" and not self.meta.get("error")) or not self.queue.empty():
            return
        if self.meta.get("error"):
            how, line = "failed", self.meta["error"]
        elif run and run.get("ended") and run["ended"] >= time.time() - 30:
            how, line = run["status"], run.get("why") or ""
        else:
            how, line = "done", getattr(self, "reply", "")
        pulse.tell({"kind": "finished", "session": self.id, "title": self.label(), "how": how, "line": plain_line(line),
                    "seconds": round(time.monotonic() - self.turn_t0)})

    def nevents(self) -> int:
        return sum(1 for _ in open(self.events)) if self.events.exists() else 0

    @property
    def events(self) -> Path:
        """The saved events, with nothing left waiting: whoever reads the file sees all of it."""
        self.flush()
        return self._events

    def flush(self) -> None:
        w, self.waiting = self.waiting, None
        if w:
            self._write(w)

    def _write(self, ev: dict) -> None:
        with open(self._events, "a") as f:
            f.write(json.dumps(ev) + "\n")

    def _keep(self, ev: dict) -> None:
        """Save an event. Streamed text is gathered first, because a line for each token made a day's loop 550 MB."""
        p, w = _piece(ev), self.waiting
        if p and w and w["update"]["sessionUpdate"] == p[0] and len(w["update"]["content"]["text"]) < SAVE_AT:
            w["update"]["content"]["text"] += p[1]
            return
        self.flush()
        if p:
            self.waiting = json.loads(json.dumps(ev))
            asyncio.get_running_loop().call_later(SAVE_EVERY, self.flush)
        else:
            self._write(ev)

    def join_saved(self) -> None:
        """Once for each chat from before that: the same words in about a fifth of the space. Checked before it's swapped in."""
        if self.meta.get("joined") or not self._events.exists():
            return
        old = self._events.read_text().splitlines()
        new = join_pieces(old)
        if len(new) < len(old):
            if _told(new) != _told(old):
                return log.warning("chat %s: the joined events don't match; left as they were", self.id)
            tmp = self._events.with_suffix(".tmp")
            tmp.write_text("\n".join(new) + "\n")
            os.replace(tmp, self._events)
        self.meta["joined"] = True
        self.save()

    async def emit(self, kind: str, data: dict) -> None:
        ev = {"ts": now(), "type": kind, **data}
        self._keep(ev)
        dead = []
        for ws in self.subscribers:
            try:
                await ws.send_json(ev)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.subscribers.discard(ws)

    # -- ACP lifecycle
    def address(self) -> str:
        """Where this chat's agent finds its model and tools. The key keeps a script in one chat out of another's tools, and
        out of this one's: forget_key() takes it off the disk once the agent has read it."""
        self.tool_key = getattr(self, "tool_key", None) or secrets.token_hex(16)
        return f"http://{GW_HOST}:{GW_PORT}/s/{self.id}.{self.tool_key}"

    def forget_key(self) -> None:
        p, key = self.dir / "qwen-home" / "settings.json", getattr(self, "tool_key", None)
        try:
            if key and key in (text := p.read_text()):
                p.write_text(text.replace(key, "-"))
        except OSError as e:
            log.info("settings of %s: %s", self.id, e)

    def _qwen_home(self) -> Path:
        qh = self.dir / "qwen-home"
        qh.mkdir(exist_ok=True)
        s = json.loads(QWEN_HOME_TEMPLATE.read_text())
        s.setdefault("tools", {})["approvalMode"] = "default"
        # Seatbelt (srt) refuses posix_openpt, so run shell commands without a PTY
        s["tools"]["shell"] = {"enableInteractiveShell": False}
        # no blocking ask tool: the agent asks in its reply instead (v2 key for excludeTools)
        ex = s["tools"].setdefault("exclude", [])
        if "ask_user_question" not in ex:
            ex.append("ask_user_question")
        s.setdefault("context", {})["fileName"] = CONTEXT_FILE
        for mp in s.get("modelProviders", {}).get("openai", []):
            mp["baseUrl"] = f"{self.address()}/v1"
        # allow-list: only these built-ins exist (no tool_search/tool_call, so nothing is deferred)
        s["tools"]["core"] = mcp_http.core()
        s["tools"]["exclude"] = mcp_http.excluded()
        s["model"]["skipStartupContext"] = True
        for mp in s.get("modelProviders", {}).get("openai", []):
            mp.setdefault("generationConfig", {})["contextWindowSize"] = CONTEXT_WINDOW
            if mp.get("id") in VISION_MODELS:  # Qwen Code can't tell from the name, so read_file refused images
                mp["generationConfig"]["modalities"] = {"image": True}
        s["model"]["chatCompression"] = {"contextPercentageThreshold": COMPACT_AT}
        s.setdefault("context", {})["autoCompactThreshold"] = COMPACT_AT
        s["mcpServers"] = {mcp_http.MCP_NAME: {"httpUrl": f"{self.address()}/mcp",
                                               # past this Qwen Code drops the call and then all our tools, so ours give up
                                               # first: mcp_http.LONGEST, and 15 minutes for reading a chapter of photos
                                               "trust": True, "alwaysLoadTools": True, "timeout": mcp_http.QWEN_WAITS},
                           mcp_http.WEB_NAME: {"httpUrl": f"{self.address()}/mcp-web",
                                               "trust": False, "alwaysLoadTools": True, "timeout": 120000}}
        (qh / "system.md").write_text(mcp_http.render_prompt())
        skills.place(qh, project=self.meta["dir"], named=self.meta.get("named", []))
        # only skills LumaCode placed (user level); skip Qwen Code's bundled, project and extension skills
        s["skills"] = {"disabledLevels": ["project", "extension", "bundled"]}
        s["memory"] = {"enableManagedAutoMemory": False, "enableManagedAutoDream": False, "enableAutoSkill": False}
        # Qwen Code's "suggested next prompt" re-reads the whole conversation after every turn (67 s on a 57K-token
        # news run), keeping the model busy so it can't go to standby; LumaCode's UI never shows the suggestion.
        s.setdefault("ui", {})["enableFollowupSuggestions"] = False
        (qh / "settings.json").write_text(json.dumps(s, indent=1))
        if self.meta.get("parent"):  # an UltraCode helper: the same to the letter for each, so the server reads it once
            (qh / CONTEXT_FILE).write_text(f"Date {time.strftime('%Y-%m-%d')}. You're a helper with one task, given in the message.\n")
            return qh
        # frozen per session: profile, then project card, then task state
        (qh / CONTEXT_FILE).write_text(memory.build_context(
            self.meta["dir"], mcp_http.startup_line(self.meta["dir"], chat=bool(self.meta.get("chat"))),
            **({"about": False} if self.meta.get("self") else {})))
        return qh

    def _argv(self) -> list[str]:
        base = [str(QWEN_SH), "--acp", "--approval-mode", "default"]
        if self.d.sandbox and SRT.exists():
            # 127.0.0.1 goes through srt's proxy (not NO_PROXY), so the allow-list admits 7789 and refuses 7788
            return [str(SRT), "--settings", str(self._srt_settings()), "--",
                    "/usr/bin/env", "NO_PROXY=localhost,::1", "no_proxy=localhost,::1"] + base
        return base

    def walls(self) -> dict:
        """What this chat's commands may read and write: its shell, and a server started for its preview."""
        pol = self.d.policy
        return {
            # The same list the permission check uses, so a script can't open what a tool call may not. The other
            # chats are closed too. What's in allowRead stays open inside a closed folder.
            "denyRead": [os.path.expanduser(x) for x in [*pol["paths"]["credential"], *PRIVATE]] + [str(SESSIONS), str(TOKEN_FILE)],
            "allowRead": [os.path.expanduser(x) for x in ("~/.claude/skills", "~/.claude/plugins")] + [str(self.dir), self.meta["dir"]],
            "allowWrite": [self.meta["dir"], str(self.dir / "qwen-home"), str(CACHE), "/tmp", "/private/tmp",
                           os.path.realpath(os.environ.get("TMPDIR", "/tmp"))],
            "denyWrite": [*(str(self.dir / x) for x in ("meta.json", "events.jsonl", "undo")),
                          os.path.join(self.meta["dir"], ".git/hooks"),
                          os.path.join(self.meta["dir"], ".luma/state.md"),
                          os.path.join(self.meta["dir"], ".luma/project.md"),
                          os.path.expanduser("~/Library/LaunchAgents")],
        }

    def _srt_settings(self) -> Path:
        p = self.dir / "srt.json"
        pol = self.d.policy
        web_hosts = skills.project_hosts(named=self.meta.get("named", []))
        cfg = {
            # allowLocalBinding off: no direct localhost; srt's allow-list proxy admits only 7789 of our ports.
            # An enabled skill may also reach the hosts its own scripts and config name (the news skill: its feeds).
            "network": {"allowedDomains": [f"{GW_HOST}:{GW_PORT}"] + [d for d in pol["network"]["allowed_domains"] if not d.endswith(":7788")]
                        + [h for h in web_hosts if h not in ("127.0.0.1", "localhost")],
                        "deniedDomains": ["169.254.169.254", "127.0.0.1:7788", "localhost:7788"],
                        "allowLocalBinding": False},
            "filesystem": self.walls(),
        }
        # A skill that reads the web (its scripts fetch feeds, then whatever articles and pictures those link to)
        # gets the open web through LumaCode's proxy: public sites on 80/443 only, nothing on this Mac or the LAN.
        if web_hosts and getattr(self.d, "webproxy", None):
            cfg["network"]["httpProxyPort"] = webproxy.WEB_PROXY_PORT
        # HEIC decoding in sips/ImageIO needs the video decoder service; denied, it writes all-black images.
        cfg["network"]["allowMachLookup"] = ["com.apple.coremedia.videodecoder"]
        p.write_text(json.dumps(cfg, indent=1))
        return p

    def shell_env(self) -> dict:
        """What commands run with in the sandbox."""
        return dict(os.environ, PATH=f"{SHIMS}:{os.environ.get('PATH', '')}",  # a swift that can build in there
                    # Installers keep their files where the sandbox lets them write. pip brings its own certificates, because
                    # macOS's certificate service is closed to the sandbox; npm's own settings file can hold a login.
                    npm_config_cache=str(CACHE / "npm"), npm_config_userconfig=str(CACHE / "npmrc"), UV_CACHE_DIR=str(CACHE / "uv"),
                    PIP_CACHE_DIR=str(CACHE / "pip"), PIP_USE_DEPRECATED="legacy-certs")

    async def ensure_acp(self) -> None:
        if self.acp and self.acp.alive and self.acp_sid:
            return
        promoted = memory.promote_auto(self.meta["dir"])
        self.tool_key = None
        qh = self._qwen_home()
        env = dict(self.shell_env(), QWEN_HOME=str(qh), QWEN_CODE_MCP_TOOL_IDLE_TIMEOUT_MS=str(mcp_http.QWEN_WAITS), LUMA_PROJECT=self.meta["dir"], QWEN_SYSTEM_MD=str(qh / "system.md"),
                   # Wait for our MCP tools at start-up; otherwise the first model call goes out without them.
                   QWEN_CODE_LEGACY_MCP_BLOCKING="1",
                   **skills.project_env(self.meta["dir"], named=self.meta.get("named", [])))
        self.acp = AcpClient(self.on_request, self.on_notify)
        await self.acp.start(self._argv(), self.meta["dir"], env, str(self.dir / "qwen.stderr.log"))
        init = await self.acp.request("initialize", {"protocolVersion": 1, "clientCapabilities": {
            "fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}}, timeout=120)
        res = await self.acp.request("session/new", {"cwd": self.meta["dir"], "mcpServers": [
            {"type": "http", "name": mcp_http.MCP_NAME, "url": f"{self.address()}/mcp", "headers": []}]}, timeout=180)
        self.acp_sid = res["sessionId"]
        self.pictures_seen = {}  # mcp_http._seen: what this process has been shown
        self.meta.setdefault("acp_sessions", []).append({"id": self.acp_sid, "started": now()})
        self.meta["status"] = "active"
        self.save()
        await self.emit("acp_started", {"acp_session": self.acp_sid, "agent": init.get("agentInfo"),
                                        "sandbox": bool(self.d.sandbox and SRT.exists()),
                                        "memory_promoted": promoted})

    # -- ACP callbacks
    async def on_notify(self, method: str, params: dict) -> None:
        if method != "session/update":
            await self.emit("agent_notice", {"method": method})
            return
        u = params.get("update", {})
        k = u.get("sessionUpdate")
        if k == "usage_update":
            self.used_tokens = u.get("used", self.used_tokens)
        if k == "plan":
            pass  # the plan comes from the luma update_plan MCP tool
        if k == "available_commands_update":
            return  # large and static; not useful in the event log
        if k == "agent_message_chunk" and (c := COMPACTED.match((u.get("content") or {}).get("text") or "")):
            # Qwen Code says this inside the reply, worded like a warning. It's routine, and not the model talking.
            self.pictures_seen = {}  # the summary has no pictures in it, so the next check shows them again
            sizes = [f"{round(int(n) / 1000)}K" for n in re.findall(r"~?(\d+)", c["sizes"] or "")]
            await self.emit("notice", {"text": "Made room by summarising older history"
                                               + (f" ({sizes[0]} to {sizes[1]})" if len(sizes) == 2 else "") + ". The work carries on."})
            return
        if k == "tool_call" or (k == "agent_message_chunk" and (u.get("content") or {}).get("text", "").strip()):
            self.last_deny = None  # the model moved on after a refusal, so the turn didn't end on it
        checking = getattr(self, "held", None) is not None
        if checking and k == "agent_message_chunk":  # its words to a check are changes to the answer, see _settle
            self.held += (u.get("content") or {}).get("text") or ""
            return
        if checking and k == "tool_call":
            self.held += "\n"
        elif k == "tool_call":
            self.reply = ""  # keep only the text after the last tool call: the turn's answer
        elif k == "agent_message_chunk":
            self.reply = getattr(self, "reply", "") + ((u.get("content") or {}).get("text") or "")
        tid = u.get("toolCallId")
        if tid:
            t = self.tools.setdefault(tid, {})
            for key in ("title", "kind", "rawInput", "locations"):
                if u.get(key):
                    t[key] = u[key]
            if u.get("status") in ("completed", "failed"):
                raw = t.get("rawInput") or {}
                what = raw.get("command") or ", ".join(l.get("path", "") for l in t.get("locations") or []) \
                    or t.get("title", "")
                memory.log(self.meta["dir"], f"[{self.id}] {t.get('kind', 'tool')} {u['status']}: {what[:200]}")
                # a build tool's spec is the tool's own working file, not a result to link beside what it made
                if raw.get("spec_path") and ((u.get("_meta") or {}).get("toolName") or "").endswith("_build"):
                    self.spec_files.append(os.path.realpath(os.path.join(self.meta["dir"], raw["spec_path"])))
                shell = ((u.get("_meta") or {}).get("toolName") or "") == "run_shell_command" or t.get("kind") == "execute"
                if shell and proof.ran_something(cmd := str(raw.get("command") or "")):
                    self.runs = [*getattr(self, "runs", [])[-20:], {"at": time.time(), "ok": u["status"] == "completed", "cmd": cmd}]
                if u["status"] == "failed" and not getattr(self, "shell_hint", None):
                    # One at a time: the model reads the newest, on the call after the failure (gateway.fold).
                    if shell:
                        self.shell_hint = outputs.shell_hint(outputs.tool_text(u), self.meta["dir"], str(raw.get("command") or ""))
                if u["status"] == "completed" and t.get("kind") == "edit":
                    paths = [l.get("path") for l in t.get("locations") or [] if l.get("path")]
                    paths = paths or [raw.get(k) for k in ("file_path", "absolute_path", "path") if raw.get(k)][:1]
                    self.turn_files = getattr(self, "turn_files", []) + paths
        await self.emit("update", {"update": u})

    async def _settle(self, ended: bool) -> None:
        """The model has answered a check. Its changes go into the answer or the draft you're reading; anything else it said
        was for LumaCode. What the second reader found and nothing came of is told to you."""
        said, self.held = self.held, None
        points, self.points = getattr(self, "points", []), []
        changes = mend.blocks(said) if ended else []
        draft = self._drafted()
        made, lost = [], changes
        if draft:
            text, made, lost = mend.apply(draft["text"], [c for c in changes if c[0].strip()])
            lost += [c for c in changes if not c[0].strip()]
            if made:
                await drafts.change(self, draft, text)
        reply, edits, lost = mend.apply(getattr(self, "reply", ""), lost)
        left = [f"{old[:120]} → {new[:200]}" for old, new in lost]
        if points and ended and not (made or edits or lost or mend.stands(said)):
            acted = await asyncio.to_thread(memory.changed_since, self.meta["dir"], self.check_since)  # it mended the file instead
            left = [] if acted else points
        if said.strip() and not changes and not mend.stands(said):
            log.info("chat %s: answered a check in prose, not shown: %s", self.id, said.strip()[:200])
        self.reply = reply
        await self.emit("mend", {"state": "done", **({"text": reply, "edits": edits} if edits else {}), **({"left": left} if left else {})})

    def _drafted(self) -> dict | None:
        """The newest draft card of this turn."""
        since = getattr(self, "turn_since", 0)
        return next((d for d in reversed(self.meta.get("drafts") or []) if d.get("at", 0) >= since), None)

    async def on_request(self, method: str, params: dict) -> dict:
        if method == "session/request_permission":
            return await self.d.gateway(self, params)
        if method == "craft/drainMidTurnQueue":  # after each tool call: has the user said anything meanwhile?
            return {"messages": await self._take_queued(), "hasQueuedPrompt": False}
        await self.emit("agent_request", {"method": method})
        raise NotImplementedError(method)

    # -- prompts
    def gateway_card(self) -> str:
        """Focus card the gateway appends to agent-loop model calls."""
        goal = self.meta.get("goal") or self.meta.get("title") or self.last_request
        step = next((e.get("content", "") for e in getattr(self, "plan", []) if e.get("status") == "in_progress"),
                    "") or ""
        # A step the model set long ago and never ticked off isn't what it's doing now; saying so kept one chat
        # gathering for 140 calls after it had enough (1213-654c28).
        if step and getattr(self, "calls_this_turn", 0) - getattr(self, "plan_call", 0) > PLAN_STALE:
            step = f"{step if len(step) < 41 else step[:37] + '...'} (set long ago; if it's done, update the plan and move on)"
        step = pursue.card_line(self) or step
        return build_card(goal, step, self.meta.get("latest", ""))

    async def submit(self, text: str | None, attachments: list | None = None, run: dict | None = None) -> int:
        """Queue a message. run switches a goal and/or loop on with it (pursue.options)."""
        await self.queue.put((text, attachments or [], run) if run else (text, attachments or []) if attachments else text)
        if not self.worker or self.worker.done():
            self.worker = asyncio.create_task(self._work())
        return self.queue.qsize()

    async def stop(self) -> bool:
        """The user pressed Stop: end the turn, and the goal or loop it belongs to."""
        self.stop_asked, working = True, False
        if getattr(self, "aside", None):
            self.aside.cancel()
            working = True
        if self.acp and self.acp.alive and self.acp_sid:
            await self.acp.notify("session/cancel", {"sessionId": self.acp_sid})
            return True
        return working

    async def _work(self) -> None:
        while not self.queue.empty():
            item = await self.queue.get()
            text, atts, run = (*item, None)[:3] if isinstance(item, tuple) else (item, [], None)
            self.busy = True
            self.last_stop = None
            self.stop_asked = self.stuck = False
            self.turn_t0 = time.monotonic()
            self.d.keep_awake()
            before = self.before = asyncio.create_task(self._before())
            try:
                if text is not None:  # None: a run carries on where it was
                    await (self._run_prompt(text, atts, run) if run else self._run_prompt(text, atts) if atts else self._run_prompt(text))
                if self.meta.get("run"):
                    await self._pursue()
            except pursue.Stopped:
                await (pursue.finish(self, "stuck", "It kept repeating the same steps and got nothing new.") if self.stuck
                       else pursue.finish(self, "stopped", "You stopped it."))
            except Exception as e:
                log.exception("prompt failed")
                self.meta["error"] = str(e)[:500]
                self.save()
                await self.emit("error", {"message": str(e)[:500]})
                if pursue.live(self):
                    await pursue.finish(self, "failed", f"It ran into an error: {str(e)[:200]}")
            finally:
                if lim := self.__dict__.pop("plan_limit", None):
                    lim.stop()
                await self._after(before)
                self.busy = False
                self.d.keep_awake()
            try:
                self._tell_done()
            except Exception:
                log.exception("telling that a task ended failed")
        self.quiet_since = time.monotonic()
        self.d.schedule_standby()

    # -- what a task changed, and taking it back (undo.py)
    def _others(self) -> bool:
        """Whether another chat is working in this folder now; then what changed isn't all this one's doing."""
        return any(s is not self and s.busy and s.meta.get("dir") == self.meta["dir"] for s in list(getattr(self.d, "sessions", {}).values()))

    async def _before(self) -> int | None:
        self.shared = self._others()
        if self.meta.get("self") or self.meta.get("parent"):  # a git clone, which keeps the earlier versions; a helper's copy
            return None
        try:
            async with self.files_lock:
                return await asyncio.to_thread(undo.begin, self)
        except undo.TooBig:
            if not self.meta.get("undo_told"):
                self.meta["undo_told"] = True
                await self.emit("notice", {"text": "This folder is too big for LumaCode to keep earlier versions, so there's no Undo here"})
        except Exception as e:
            log.warning("undo of %s: %s", self.id, e)
        return None

    async def copied(self) -> None:
        """Nothing in the folder changes before the copies are there."""
        if t := getattr(self, "before", None):
            await asyncio.wait([t])

    async def _after(self, before) -> None:
        try:
            if (n := await before) is None:
                return
            async with self.files_lock:
                files = await asyncio.to_thread(undo.finish, self, n)
            if files:
                await self.emit("changes", {"turn": n, "count": len(files), "files": files[:100], "shared": self.shared or self._others()})
                await asyncio.to_thread(undo.trim, SESSIONS)
        except Exception as e:
            log.warning("undo of %s: %s", self.id, e)

    async def _pursue(self) -> None:
        """A goal or loop is on: check the work after each turn and send back what's missing, until it's done."""
        while pursue.live(self):
            if self.stop_asked or (self.last_stop == "cancelled" and not self.cut_off):
                raise pursue.Stopped
            self.cut_off = False
            if self.meta["run"].get("ultra"):
                return await ultra.work(self)
            if not self.queue.empty():
                return  # what the user just said is the next pass; the check follows it
            note = await pursue.next_note(self)
            if not note:
                return
            if self.stop_asked:
                raise pursue.Stopped
            if self._fresh():  # a new process hasn't read the guides this chat uses
                note = crafts.preamble("", [], project=self.meta["dir"],
                                       again=self.meta.get("crafts", []), chat=bool(self.meta.get("chat")))[0] + note
            run = self.meta["run"]
            try:
                await self._turn(note)
                run["crashes"] = 0
            except Exception as e:  # the agent process or the model server fell over: a run nobody watches tries again
                run["crashes"] = run.get("crashes", 0) + 1
                if run["crashes"] > pursue.CRASHES or self.stop_asked:
                    raise
                log.warning("run %s: turn failed, trying again: %s", self.id, e)
                await self.emit("notice", {"text": f"The model stopped with an error, trying again ({str(e)[:120]})"})
                self.last_stop = None
                await pursue.aside(self, asyncio.sleep(pursue.CRASH_WAIT))

    async def _heard(self, text: str, attachments: list, run: dict | None = None) -> str:
        """Take in a message from the user. Returns it as the model should see it."""
        self.last_request = text
        self.meta["last_request"] = text
        self.meta["last"] = now()  # when the chat was last used; the sidebar sorts by it
        self.meta.pop("error", None)
        # The first message is the goal; a later request is what counts now.
        if self.meta.setdefault("goal", text) != text and not go_ahead(text):
            self.meta["latest"] = text
        self.save()
        await self.emit("user", {"text": text, **({"attachments": attachments} if attachments else {}),
                                 **({"run": {"goal": run["goal"], "minutes": run["minutes"], **({"ultra": True} if run.get("ultra") else {})}} if run else {})})
        if attachments:
            root = Path(self.meta["dir"]).resolve()
            text += "\n\n[Attached files]\n" + await asyncio.to_thread(attached, attachments, root)
            shown = [a for a in attachments if Path(a).suffix.lower() in PICTURE_EXT]
            if shown:  # visual_review compares the work with them
                self.meta["pictures"] = (self.meta.get("pictures", []) + shown)[-6:]
                self.save()
        return text

    async def _take_queued(self) -> list[str]:
        """Messages typed while the model works, for its next call. One that starts a goal or loop waits for the turn to end."""
        items, out = [], []
        while not self.queue.empty():
            items.append(self.queue.get_nowait())
        while items and not (isinstance(items[0], tuple) and len(items[0]) > 2):
            it = items.pop(0)
            text, atts = it if isinstance(it, tuple) else (it, [])
            out.append("[The user says this while you work. Take it into account from here on.]\n" + await self._heard(text, atts))
        for it in items:
            self.queue.put_nowait(it)
        if out and getattr(self, "held", None) is not None:  # you spoke during a check: what it says next is for you
            await self._settle(False)
            self.reply = ""
            out[-1] += "\n[Answer the user in plain words. The rule about sending only changed words is over.]"
        return out

    async def wait_mcp(self, timeout: float = 10.0) -> None:
        """Hold the first prompt until Qwen Code has listed our MCP tools (else model call 1 lacks them)."""
        if self.mcp_waited:
            return
        self.mcp_waited = True
        t0 = time.monotonic()
        try:
            await asyncio.wait_for(self.mcp_ready.wait(), timeout)
            await self.emit("mcp_ready", {"wait_s": round(time.monotonic() - t0, 2)})
        except asyncio.TimeoutError:
            await self.emit("mcp_timeout", {"wait_s": round(time.monotonic() - t0, 2)})

    def _fresh(self) -> bool:
        """No Qwen Code process holds this chat: it's new, or the service or the process restarted."""
        return not (self.acp_sid and self.acp and self.acp.alive)

    async def _run_prompt(self, text: str, attachments: list | None = None, run: dict | None = None) -> None:
        if self.meta.get("parent"):  # an UltraCode helper: ultra.py wrote all it needs, and text is what a person sees of it
            await self.emit("user", {"text": text})
            return await self._turn(self.__dict__.pop("brief", text))
        attachments = list(attachments or [])
        self.meta["turns"] = self.meta.get("turns", 0) + 1
        self.meta.pop("first_looks", None)  # what this message changes gets fresh eyes again
        had = self.meta.get("crafts", [])
        model_text = await self._heard(text, attachments, run) + dates.hint(text)
        try:
            # Skills the user names (/news) get their folders and sites in the sandbox before Qwen Code starts.
            # min: a skill first named after the session's Qwen Code process started gets its guide but not its
            # sandbox sites until that process restarts; restart it when such a skill shows up if this bites.
            for n in crafts.named_skills(text):
                if n not in self.meta.setdefault("named", []):
                    self.meta["named"].append(n)
            # a fresh process hasn't read the guides this chat already uses
            guide, picked = crafts.preamble(text, [] if self._fresh() else had,
                                            attachments=attachments, project=self.meta["dir"],
                                            again=had if self._fresh() else (), chat=bool(self.meta.get("chat"))) if not self.meta.get("self") else ("", [])
        except OSError:
            guide, picked = "", []
        self.meta["crafts"] = had + [c for c in picked if c not in had]
        self.save()
        for c in picked:
            await self.emit("notice", {"text": f"Using the {c} guide"})
        if run:
            model_text += await (ultra if run.get("ultra") else pursue).begin(self, run)
            if self.stop_asked:
                raise pursue.Stopped
        root = Path(self.meta["dir"]).resolve()
        await self._turn(guide + model_text, text, await asyncio.to_thread(prompt_pictures, attachments, root))

    async def _turn(self, prompt: str, text: str = "", pictures: list[dict] | None = None) -> None:
        """One turn of the model. text is the user's message; empty when the harness is the one talking."""
        self.calls_this_turn = 0
        self.plan_call = 0
        self.repeats = None  # asking for the same thing again in a new turn is fine
        self.last_deny = None
        self.refused, self.follow_ups, self.sent_back, self.denied = 0, 0, False, 0
        asked = pursue.asks(self) if self._fresh() and self.meta.get("acp_sessions") else []
        said = (await asyncio.to_thread(pursue.history, self, self.last_request if text else "")
                if self._fresh() and self.meta.get("acp_sessions") and not self.__dict__.pop("no_recap", False) else "")
        if len(asked) > 1:  # chats from before "latest" was kept get it here
            self.meta.setdefault("latest", asked[-1])
        await self.ensure_acp()
        await self.wait_mcp()
        await asyncio.to_thread(self.forget_key)
        if undone := self.meta.pop("undone", None):
            prompt = undone + prompt
        prompt = pursue.recap(said) + (drafts.recap(self.meta) if said else "") + prompt
        memory.log(self.meta["dir"], f"[{self.id}] prompt: {(text or prompt)[:200]}")
        # What the last reply offered to do, so that "yes" can stand for it (wanted).
        self.offer = " ".join(re.findall(r"[^.?!\n]+\?", (getattr(self, "reply", "") or "")[-600:])[-2:]).strip() if text else getattr(self, "offer", "")
        self.reply, self.turn_files, self.spec_files, wall0 = "", [], [], time.time() - 1
        self.turn_since = wall0
        self.__dict__.pop("proof", None)
        t0 = time.monotonic()
        res = await self.acp.request("session/prompt", {"sessionId": self.acp_sid,
                                                        "prompt": [{"type": "text", "text": prompt}, *(pictures or [])]})
        stop = self.last_stop = await self._follow_up(text, res.get("stopReason"))
        secs = round(time.monotonic() - t0, 1)
        memory.log(self.meta["dir"], f"[{self.id}] turn ended: {stop} in {secs}s")
        try:
            memory.write_turn_state(self.meta["dir"], self.meta.get("goal", text), stop, self.reply,
                                    self.turn_files, getattr(self, "plan", []), since=wall0,
                                    latest=self.meta.get("latest", ""))
        except OSError as e:
            log.info("state: could not write: %s", e)
        if not pursue.live(self):  # a goal or loop links its files once, at the end
            if pages := proof.receipt(self):
                await self.emit("proof", {"state": "done", "pages": pages})
            await self.show_files(wall0)
        note_turn("run" if pursue.live(self) else "chat", secs)
        await self.emit("turn_end", {"stopReason": stop, "seconds": secs})

    async def show_files(self, since: float) -> None:
        """Links under the reply to what was made or changed, whether or not the model says where it is."""
        try:
            files = await asyncio.to_thread(outputs.to_open, self.meta["dir"], since, self.reply,
                                            drop=getattr(self, "spec_files", []))
        except OSError as e:
            return log.info("files: %s", e)
        if files:
            await self.emit("files", {"files": files})

    async def _follow_up(self, text: str, stop):
        """Keep a turn going when it ended on a refused tool call (Qwen Code ends the turn on any refusal), remind the
        model once about files the user asked for that it didn't write, and check what it made (proof.py)."""
        reminded = checked = mending = False
        self.follow_ups = 0
        while self.follow_ups < MAX_FOLLOW_UPS:
            if stop != "end_turn":
                return stop
            pictures = []
            deny, self.last_deny = getattr(self, "last_deny", None), None
            ran, self.ran = getattr(self, "ran", None), None
            if ran:
                note = ran
                self.follow_ups -= 1  # you asked for it, so it doesn't count as keeping the turn going
            elif deny:
                note = outputs.blocked_note(*deny)
                if not getattr(self, "sent_back", False):  # a reviewer refusal already has its own line
                    await self.emit("notice", {"text": "Told the model why a step was blocked so it can carry on"})
                self.sent_back = False
                self.denied = getattr(self, "denied", 0) + 1
                if hands_off() and self.denied <= MAX_DENIED:
                    self.follow_ups -= 1  # nobody was asked, so the agent gets more tries at another way
            elif self.meta.get("parent") or ultra.of(self):  # UltraCode checks the work itself
                return stop
            else:
                missing = [] if reminded else outputs.missing_outputs(text, Path(self.meta["dir"]))
                if missing:
                    reminded, names = True, ", ".join(missing)
                    note = outputs.reminder(missing)
                    await self.emit("notice", {"text": f"Asked the model to save {names}"})
                else:
                    # a goal or loop looks at the work itself after each pass
                    found = None if checked or pursue.live(self) or getattr(self, "stop_asked", False) else await Session._prove(self)
                    if found:
                        note, pictures = found
                    else:
                        note = "" if checked else await Session._second_look(self, text)
                        if not note:
                            return stop
                        checked = True
                    mending = True
            if ran or not (getattr(self, "reply", "").strip() or Session._drafted(self)):  # news for you, or there's no answer yet
                mending, note = False, note.replace(mend.FORM, "Then end with a short message to the user: what it is, and only what they must decide.")
            elif mending and mend.FORM not in note:
                note += "\n" + mend.FORM
            self.follow_ups += 1
            memory.log(self.meta["dir"], f"[{self.id}] follow-up: {note[:160]}")
            if mending:
                self.held, self.check_since = "", time.time()
                await self.emit("mend", {"state": "start"})
            stop = None
            try:
                res = await self.acp.request("session/prompt", {"sessionId": self.acp_sid,
                                                                "prompt": [{"type": "text", "text": note}, *pictures]})
                stop = res.get("stopReason")
            finally:
                if getattr(self, "held", None) is not None:
                    await self._settle(stop == "end_turn")
        return stop

    async def _prove(self) -> tuple[str, list[dict]] | None:
        try:
            return await proof.step(self)
        except Exception:  # our own trouble: the work is there, and losing its check mustn't lose it
            log.exception("chat %s: checking the work failed", self.id)
            return None

    async def _second_look(self, text: str) -> str:
        """What a second reader found wrong with the answer, as a note for the agent; "" when there's nothing."""
        reply = getattr(self, "reply", "")
        if not text or not second.on() or self.meta.get("self") or pursue.live(self) or self.stop_asked or not self.queue.empty():
            return ""
        since = getattr(self, "turn_since", 0)
        drafted = (self._drafted() or {}).get("text", "")
        files = await asyncio.to_thread(outputs.to_open, self.meta["dir"], since, reply, drop=getattr(self, "spec_files", []))
        seen = None
        if not second.worth_it(text, drafted or reply, self.meta.get("crafts"), files):
            if (seen := await asyncio.to_thread(proof.to_compare, self, text, files)) is None:
                return ""
        await self.emit("second", {"state": "reading"})
        self.flush()
        root, asked = self.meta["dir"], self.meta.get("model")
        earlier = await asyncio.to_thread(pursue.history, self, text, 8_000) if self.meta.get("turns", 0) > 1 else ""
        events = await asyncio.to_thread(second.tail, self._events) if self._events.exists() else []
        self.aside = asyncio.create_task(proof.compare(self, seen) if seen is not None else
                                         second.look(text, events, root, reply, drafted, model=asked, earlier=earlier, files=files, crafts=self.meta.get("crafts")))
        waiting = asyncio.create_task(self._next_message())
        try:
            await asyncio.wait({self.aside, waiting}, return_when=asyncio.FIRST_COMPLETED)
            if not self.aside.done():  # you've moved on, so this answer is no longer worth the wait
                self.aside.cancel()
                note, found = "", {}
            else:
                note, found = self.aside.result()
        except asyncio.CancelledError:
            if not self.stop_asked:
                raise
            note, found = "", {}
        except Exception:  # the answer is there already; losing its check mustn't lose it
            log.exception("chat %s: the second reader failed", self.id)
            note, found = "", {}
        finally:
            waiting.cancel()
            self.aside = None
        self.points = [str(p.get("wrong") if isinstance(p, dict) else p)[:400] for p in [*(found.get("limits") or []), *(found.get("problems") or [])]]
        await self.emit("second", {"state": "fixing" if note else "same", **{k: found[k] for k in ("limits", "problems", "found", "read_s", "search_s") if found.get(k)}})
        return note

    async def _next_message(self) -> None:
        while self.queue.empty():
            await asyncio.sleep(0.5)

    async def rewind(self) -> None:
        """Drop the last message and everything after it, and the agent's view of it: the next turn starts from before
        that message. Once its process is gone this log is the model's history, so cutting it is enough."""
        self.flush()
        lines = self._events.read_text().splitlines() if self._events.exists() else []
        cut = max((i for i, l in enumerate(lines) if '"type": "user"' in l[:200] and (_event(l) or {}).get("type") == "user"),
                  default=None)
        if cut is None:
            return
        kept = lines[:cut]
        tmp = self._events.with_suffix(".tmp")
        tmp.write_text("\n".join(kept) + "\n" if kept else "")
        os.replace(tmp, self._events)
        if not any('"type": "user"' in l[:200] for l in kept):
            self.meta.pop("goal", None)  # that was the first message, so the next one is the goal
            self.meta.pop("latest", None)
        old = (self.meta.get("acp_sessions") or [{}])[-1]
        if not old.get("ended"):
            old["ended"], old["end_reason"] = now(), "rewound"
        self.save()
        self.mcp_ready, self.mcp_waited = asyncio.Event(), False  # a new process has to list its tools again
        await self.end_acp("rewound")
        await self.emit("notice", {"text": "That turn was dropped, so this chat carries on from before your message."})

    async def end_acp(self, reason: str) -> None:
        if br := getattr(self.d, "browser", None):
            await br.close_chat(self.id)
        if pv := getattr(self, "preview", None):
            await pv.close()
        if self.acp:
            await self.acp.close()
        if self.acp_sid:
            await self.emit("acp_ended", {"acp_session": self.acp_sid, "reason": reason})
        self.acp, self.acp_sid = None, None


def going() -> Path:
    """Where a deleted chat's folder sits for the moment it takes to erase it."""
    return SESSIONS.parent / "sessions-deleting"


# ---- attachments ------------------------------------------------------------
ATTACH_MAX_FILE = 50 * 1024 * 1024    # any single file, uploaded or unpacked from a zip
ATTACH_MAX_ZIP = 200 * 1024 * 1024    # a .zip upload
ATTACH_MAX_REQ = 200 * 1024 * 1024    # one upload request in total
ZIP_MAX_UNPACKED = 1024 * 1024 * 1024  # all files unpacked from one zip (zip-bomb guard)
ZIP_MAX_FILES = 500
CONVERT_TIMEOUT = 60
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".tif", ".tiff", ".heic"}
TYPE_LABEL = {".pdf": "PDF", ".docx": "Word document", ".doc": "Word document", ".pptx": "PowerPoint deck",
              ".xlsx": "spreadsheet", ".xlsm": "spreadsheet", ".xls": "spreadsheet", ".csv": "CSV", ".txt": "text", ".md": "Markdown", ".json": "JSON", ".zip": "zip"}
HEIC_EXT = {".heic", ".heif"}
IMAGE_MAX_PX = 2048  # long edge after HEIC conversion; phone photos are 4032 px, which only costs vision tokens


def safe_name(name: str) -> str:
    import re
    import unicodedata
    from urllib.parse import unquote
    base = unicodedata.normalize("NFC", unquote(str(name or "")))
    base = re.split(r"[\\/]", base)[-1]
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    # keep letters and digits of every alphabet, plus combining marks that carry them
    keep = lambda c: c.isalnum() or c in "._- " or unicodedata.category(c).startswith("M")
    stem = "".join(c if keep(c) else "_" for c in stem).strip(" ._-")[:120] or "file"
    ext = "".join(c for c in ext if c.isalnum())[:10]
    return f"{stem}.{ext}" if ext else stem


def unique_path(folder: Path, name: str) -> Path:
    p = folder / name
    stem, ext = Path(name).stem, Path(name).suffix
    n = 2
    while p.exists():
        p = folder / f"{stem}-{n}{ext}"
        n += 1
    return p


def attach_type(name: str) -> str:
    ext = Path(name).suffix.lower()
    return "image" if ext in IMAGE_EXT else TYPE_LABEL.get(ext, ext.lstrip(".") or "file")


def make_sidecar(p: Path, root: Path) -> dict:
    """Write a text sidecar the model can read. Never raises; failures go in 'note'."""
    ext, out = p.suffix.lower(), {}
    rel = lambda q: str(Path(q).resolve().relative_to(root))  # noqa: E731
    try:
        if ext == ".pdf":
            txt = p.with_name(p.name + ".txt")
            r = subprocess.run(["pdftotext", "-layout", str(p), str(txt)], capture_output=True, timeout=CONVERT_TIMEOUT)
            if r.returncode or not txt.exists():
                raise RuntimeError("pdftotext failed: " + r.stderr.decode(errors="replace")[:200])
            out["sidecar"] = rel(txt)
            info = subprocess.run(["pdfinfo", str(p)], capture_output=True, text=True, timeout=CONVERT_TIMEOUT).stdout
            for line in info.splitlines():
                if line.startswith("Pages:"):
                    out["pages"] = int(line.split()[1])
        elif ext == ".docx":
            from .office.doc import doc_import
            import docx
            res = doc_import(str(p), str(root))
            txt = p.with_name(p.name + ".txt")
            txt.write_text("\n".join(b.text if hasattr(b, "text") else "\n".join("\t".join(c.text for c in r.cells) for r in b.rows)
                                     for b in docx.Document(str(p)).iter_inner_content()))
            out["sidecar"] = rel(txt)
            if res.get("path"):
                out["spec"] = rel(res["path"])
        elif ext == ".pptx":
            from .office.deck import deck_import
            res = deck_import(str(p), str(root))
            out["sidecar"] = rel(res["path"])
            out["pages"] = res.get("slides")
        elif ext in (".xlsx", ".xlsm", ".xls"):
            from .office import sheet_edit
            book = p
            if ext == ".xls":  # the old format is converted first; the new copy is also the one that can be edited
                from .office.xlsx_calc import soffice
                r = subprocess.run([soffice() or "soffice", "--headless", "--convert-to", "xlsx", "--outdir", str(p.parent), str(p)],
                                   capture_output=True, timeout=CONVERT_TIMEOUT)
                book = p.with_suffix(".xlsx")
                if r.returncode or not book.exists():
                    raise RuntimeError("LibreOffice could not convert the .xls file")
            made = sheet_edit.to_csv(str(book), str(root))
            if made:
                out["sidecar"] = made[0]
    except Exception as e:  # keep the file, report why
        out["note"] = f"no text extracted: {str(e)[:200]}"
    return out


def heic_to_jpeg(p: Path) -> Path:
    """Convert a HEIC/HEIF photo to JPEG with macOS sips (the vision model can't read HEIC); drop the original.
    Returns the JPEG path, or p unchanged if conversion fails."""
    out = unique_path(p.parent, p.stem + ".jpg")
    r = subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "85", "-Z", str(IMAGE_MAX_PX),
                        str(p), "--out", str(out)], capture_output=True, timeout=CONVERT_TIMEOUT)
    if r.returncode or not out.exists() or out.stat().st_size == 0:
        out.unlink(missing_ok=True)
        return p
    p.unlink(missing_ok=True)
    return out


def _zip_member_parts(name: str) -> list[str] | None:
    """Safe path parts for a zip member, or None to skip it (macOS junk, dotfiles, escapes)."""
    parts = [x for x in name.replace("\\", "/").split("/") if x not in ("", ".")]
    if not parts or ".." in parts or name.startswith(("/", "\\")) or ":" in parts[0]:
        return None
    if parts[0] == "__MACOSX" or any(x.startswith(".") for x in parts):
        return None
    return [safe_name(x) for x in parts]


def unpack_zip(zp: Path, root: Path) -> dict:
    """Unzip into attachments/<zip stem>/, convert HEIC to JPEG, add text sidecars, and write a manifest the
    prompt reads (<zip>.contents.json). Never raises; problems go in 'note' or 'skipped'."""
    import stat
    import zipfile
    from concurrent.futures import ThreadPoolExecutor
    rel = lambda q: str(Path(q).resolve().relative_to(root))  # noqa: E731
    try:
        zf = zipfile.ZipFile(zp)
    except (zipfile.BadZipFile, OSError) as e:
        return {"note": f"not a readable zip: {str(e)[:200]}"}
    dest = unique_path(zp.parent, safe_name(zp.stem))
    dest.mkdir()
    files, skipped, total = [], [], 0
    with zf:
        for m in zf.infolist():
            if m.is_dir():
                continue
            parts = _zip_member_parts(m.filename)
            if parts is None:
                raw = [x for x in m.filename.replace("\\", "/").split("/") if x not in ("", ".")]
                junk = raw and ".." not in raw and (raw[0] == "__MACOSX" or any(x.startswith(".") for x in raw))
                if not junk:
                    skipped.append(f"{m.filename} (unsafe path)")
                continue
            if stat.S_ISLNK(m.external_attr >> 16):
                skipped.append(f"{m.filename} (link)")
                continue
            if m.flag_bits & 0x1:
                skipped.append(f"{m.filename} (encrypted)")
                continue
            if m.file_size > ATTACH_MAX_FILE:
                skipped.append(f"{m.filename} (over 50 MB)")
                continue
            if len(files) >= ZIP_MAX_FILES or total + m.file_size > ZIP_MAX_UNPACKED:
                skipped.append(f"{m.filename} (zip limit reached)")
                continue
            out = dest.joinpath(*parts)
            if not out.resolve().is_relative_to(dest.resolve()):
                skipped.append(f"{m.filename} (unsafe path)")
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            out = unique_path(out.parent, out.name)
            n = 0
            try:
                with zf.open(m) as src, open(out, "wb") as f:
                    while chunk := src.read(1 << 16):
                        n += len(chunk)
                        if n > ATTACH_MAX_FILE:  # header lied about the size
                            raise ValueError("over 50 MB")
                        f.write(chunk)
            except Exception as e:  # noqa: BLE001 keep going with the other members
                out.unlink(missing_ok=True)
                skipped.append(f"{m.filename} ({str(e)[:80]})")
                continue
            total += n
            files.append(out)

    def finish(p: Path) -> dict:
        converted = p.suffix.lower() in HEIC_EXT
        if converted:
            p = heic_to_jpeg(p)
            converted = p.suffix.lower() == ".jpg"
        item = {"path": rel(p), "type": attach_type(p.name), **({"converted_from": "HEIC"} if converted else {})}
        if p.suffix.lower() == ".zip":
            item["note"] = "zip inside a zip; not unpacked"
        else:
            item.update(make_sidecar(p, root))
        return item
    with ThreadPoolExecutor(4) as ex:
        items = list(ex.map(finish, files))
    from . import ocr
    read = {rel(p) for p in ocr.add_sidecars([root / x["path"] for x in items if x["type"] == "image"])}
    for x in items:
        if x["path"] in read:
            x["sidecar"] = x["path"] + ".txt"
    items.sort(key=lambda x: x["path"])
    manifest = {"folder": rel(dest), "files": items, "skipped": skipped}
    zp.with_name(zp.name + ".contents.json").write_text(json.dumps(manifest, indent=1))
    res = {"folder": manifest["folder"], "files": len(items)}
    if n_conv := sum(1 for x in items if x.get("converted_from")):
        res["converted"] = n_conv
    if skipped:
        res["skipped"] = skipped
    return res


def prepare_upload(p: Path, root: Path) -> dict:
    """Make an uploaded file usable by the model: unzip a zip, convert a HEIC photo, or add a text sidecar."""
    ext = p.suffix.lower()
    if ext == ".zip":
        return unpack_zip(p, root)
    out = {}
    if ext in HEIC_EXT:
        j = heic_to_jpeg(p)
        if j == p:
            return {"note": "HEIC conversion failed; the model may not be able to read this photo"}
        p, out = j, {"name": j.name, "path": str(j.resolve().relative_to(root)), "converted_from": "HEIC"}
    if attach_type(p.name) == "image":
        from . import ocr
        if ocr.add_sidecars([p]):
            out["sidecar"] = str(p.resolve().relative_to(root)) + ".txt"
        return out
    return make_sidecar(p, root)


ZIP_LIST_MAX = 200


def describe_attachment(rel: str, root: Path) -> str:
    p = root / rel
    kind = attach_type(p.name)
    man = p.with_name(p.name + ".contents.json")
    if kind == "zip" and man.exists():
        try:
            m = json.loads(man.read_text())
        except ValueError:
            m = None
        if m:
            items = m.get("files", [])
            conv = sum(1 for x in items if x.get("converted_from"))
            head = f"- {rel} (zip, unpacked into {m['folder']}/: {len(items)} file{'s' if len(items) != 1 else ''}"
            head += f"; {conv} HEIC photo{'s' if conv != 1 else ''} converted to JPEG)" if conv else ")"
            lines = [head] + ["  " + describe_attachment(x["path"], root) for x in items[:ZIP_LIST_MAX]]
            if len(items) > ZIP_LIST_MAX:
                lines.append(f"  - ...and {len(items) - ZIP_LIST_MAX} more in {m['folder']}/")
            if m.get("skipped"):
                lines.append("  - skipped: " + "; ".join(m["skipped"][:20]))
            return "\n".join(lines)
    if kind == "image":
        if p.with_name(p.name + ".txt").exists():
            return f"- {rel} (image; its text, read by OCR, is in {rel}.txt; read_file shows the picture, for diagrams)"
        return f"- {rel} (image; look at it with read_file)"
    bits = [kind]
    sheets = sorted(q.name for q in p.parent.glob(glob.escape(p.stem) + ".*.csv")) if kind == "spreadsheet" else []
    if sheets:
        where = Path(rel).parent
        return (f"- {rel} (spreadsheet; its sheets as CSV: {', '.join(str(where / n) for n in sheets[:20])}; sheet_read "
                f"shows formulas and tables)")
    for side in (p.name + ".txt", p.name + ".csv", p.stem + ".deck.json"):
        q = p.with_name(side)
        if q.exists():
            if p.suffix.lower() == ".pdf":
                n = q.read_text(errors="replace").count("\f")
                if n:
                    bits.append(f"{n} page{'s' if n != 1 else ''}")
            tail = "; read_file shows the pages" if p.suffix.lower() == ".pdf" else ""
            return f"- {rel} ({', '.join(bits)}; text in {Path(rel).parent / side}{tail})"
    return f"- {rel} ({', '.join(bits)})"


# Attached text goes into the message itself: a letter to answer shouldn't need a search for where it is.
INLINE_ONE, INLINE_ALL = 12_000, 40_000  # characters, about 3,000 and 10,000 tokens
INLINE_EXT = {".txt", ".md", ".eml", ".vtt", ".srt"}
PICTURE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
PICTURES_SHOWN = 4


def attached(rels: list[str], root: Path) -> str:
    """The attached files as the model reads them: what each is, and its text when that isn't long."""
    out, left, shown = [], INLINE_ALL, 0
    for rel in rels:
        p = root / rel
        line = describe_attachment(rel, root)
        if p.suffix.lower() in PICTURE_EXT and shown < PICTURES_SHOWN:
            shown += 1
            line = f"- {rel} (picture {shown} below)"
        side = p if p.suffix.lower() in INLINE_EXT else p.with_name(p.name + ".txt")
        try:
            text = side.read_text(errors="replace").replace("\f", "\n").strip()
        except OSError:
            text = ""
        if text and len(text) <= min(INLINE_ONE, left):
            left -= len(text)
            line += f"\n  Its text, so there's no need to open it:\n<<<\n{text}\n>>>"
        out.append(line)
    return "\n".join(out)


def prompt_pictures(rels: list[str], root: Path) -> list[dict]:
    """Attached pictures for the prompt itself, so the model has them in view from the first word."""
    out = []
    for rel in [r for r in rels if Path(r).suffix.lower() in PICTURE_EXT][:PICTURES_SHOWN]:
        try:
            out.append({"type": "image", "mimeType": "image/jpeg", "data": base64.b64encode(mcp_http.small_jpeg(root / rel)).decode()})
        except Exception as e:  # a damaged picture: read_file can still say so
            log.info("picture %s: %s", rel, e)
    return out


# ---- daemon -----------------------------------------------------------------
PROJECTS_ROOT = Path.home() / "LumaCode"


def project_slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9-]", "", re.sub(r"\s+", "-", name.strip().lower()))
    s = re.sub(r"-{2,}", "-", s)[:48].strip("-")
    return s or "project"


def make_project_dir(name: str) -> Path:
    base = project_slug(name)
    PROJECTS_ROOT.mkdir(parents=True, exist_ok=True)
    d, n = PROJECTS_ROOT / base, 2
    while True:
        try:
            d.mkdir()
            return d
        except FileExistsError:
            d, n = PROJECTS_ROOT / f"{base}-{n}", n + 1


class MissingFolder(ValueError):
    """A folder path that isn't a folder. Said, not made, unless the request asked for it."""

    def __init__(self, d: str):
        super().__init__(f"No folder at {d}. Pick another, or let LumaCode make it.")
        self.dir = d


def hands_off() -> bool:
    """Whether LumaCode settles permissions itself. "approvals": "ask" in settings.json brings the questions back."""
    return (os.environ.get("LUMA_APPROVALS") or crafts.load_settings().get("approvals", "auto")) != "ask"


def wanted(s) -> list[str]:
    """The user's own words, newest last. A bare yes stands for the question it answers."""
    if getattr(s, "meta", {}).get("parent"):  # a helper's task is a model's words, not yours
        p = s.d.sessions.get(s.meta["parent"])
        return wanted(p) if p else []
    asks, last = pursue.asks(s), s.last_request or ""
    if last.strip() and not go_ahead(last) and (not asks or asks[-1] != last.strip()):
        asks.append(last.strip())
    if last.strip() and go_ahead(last) and getattr(s, "offer", ""):
        asks.append(s.offer)
    return asks


def born(s) -> float | None:
    try:
        return datetime.fromisoformat(s.meta["created"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return None


class Daemon:
    def __init__(self, token: str | None = None):
        self.token = token
        self.policy = load_policy()
        self.sessions: dict[str, Session] = {}
        self.damaged: list[str] = []  # chats whose record couldn't be read, moved to sessions-damaged
        self.waiters: dict[str, asyncio.Future] = {}
        self.pulse: Pulse | None = None
        self.late: dict[str, tuple] = {}  # questions a goal or loop stopped waiting for: approval id -> (chat, what it wants to do)
        self.sandbox = os.environ.get("LUMA_SANDBOX", "1") != "0"  # srt on by default
        self.started = now()
        self.tools = skills.available_tools()  # verdicts are recomputed against these at start
        self.browser = browser.Browser(DATA, lambda: bool((crafts.load_settings().get("browser") or {}).get("signed_in")),
                                       webproxy.BROWSER_PROXY_PORT)
        self.run_opts: dict = {}  # tests replace parts of a goal or loop run: checklist, look, judge, power

    def load(self) -> None:
        SESSIONS.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(going(), ignore_errors=True)  # a delete that a restart cut short
        for mp in sorted(SESSIONS.glob("*/meta.json")):
            try:
                self._load_one(mp)
            except OSError as e:  # a full disk or a busy file isn't damage
                log.warning("chat %s: %s", mp.parent.name, e)
            except (ValueError, KeyError, TypeError, AttributeError, IndexError) as e:
                self.sessions.pop(mp.parent.name, None)
                self._set_aside(mp.parent, e)
        # parked approvals whose waiter died with the old daemon
        for aid, a in approvals_state().items():
            if a.get("status") == "pending":
                approvals_append({"id": aid, "status": "expired", "resolved": now(), "by": "daemon restart"})

    def _load_one(self, mp: Path) -> None:
        meta = json.loads(mp.read_text())
        if meta["id"] != mp.parent.name:
            raise ValueError("its id isn't the name of its folder")
        s = Session(self, meta)
        self.sessions[s.id] = s
        s.join_saved()
        if meta.get("status") == "active" and meta.get("acp_sessions"):
            old = meta["acp_sessions"][-1]
            if not old.get("ended"):
                old["ended"] = now()
                old["end_reason"] = "daemon restart"
                meta["restarts"] = meta.get("restarts", 0) + 1
                s.save()
                with open(s.events, "a") as f:
                    f.write(json.dumps({"ts": now(), "type": "acp_ended", "acp_session": old["id"],
                                        "reason": "daemon restart; a fresh ACP session starts on next prompt"}) + "\n")

    def _set_aside(self, folder: Path, why: Exception) -> None:
        """One damaged chat mustn't stop the rest. Its folder is moved out of the way, never deleted."""
        home = SESSIONS.parent / "sessions-damaged"
        dest, n = home / folder.name, 2
        while dest.exists():
            dest, n = home / f"{folder.name}-{n}", n + 1
        self.damaged.append(folder.name)
        try:
            home.mkdir(exist_ok=True)
            folder.rename(dest)
            log.warning("chat %s can't be read (%s); moved to %s", folder.name, why, dest)
        except OSError as e:
            log.warning("chat %s can't be read (%s) or moved (%s); skipped", folder.name, why, e)

    def create(self, d: str, title: str = "", make: bool = True) -> Session:
        """A chat in folder `d`; without one it works in a folder of its own, which goes when the chat is deleted.
        A folder that isn't there is not made unless `make`: a misspelling should say so, not work in an empty place."""
        sid = time.strftime("%m%d") + "-" + uuid.uuid4().hex[:6]
        chat = not d
        d = os.path.realpath(os.path.expanduser(d or SESSIONS / sid / "work"))
        if not chat and not make and not os.path.isdir(d):
            raise MissingFolder(d)
        os.makedirs(d, exist_ok=True)
        memory.ensure_project(d, title)
        meta = {"id": sid, "dir": d, "title": title, "created": now(), "status": "idle", "turns": 0}
        if chat:
            meta["chat"] = True
        (SESSIONS / sid).mkdir(parents=True, exist_ok=True)
        s = Session(self, meta)
        s.save()
        self.sessions[sid] = s
        return s

    @staticmethod
    def can_send_back(s: Session) -> bool:
        """A reviewer refusal goes back to the model, not to the user, unless it's the second in a row, the turn
        has no follow-up left to carry the reason, or the request is a bare "yes, do it": the reviewer sees only
        the last message, so it can't tell what that agreed to."""
        # min: word count stands in for "bare go-ahead"; give the reviewer earlier user messages if it misfires.
        return (getattr(s, "refused", 0) == 0 and getattr(s, "follow_ups", 0) < MAX_FOLLOW_UPS
                and len((s.last_request or "").split()) > 5)

    async def settled(self, s: Session, tc: dict, d: Decision, rec: dict, pick) -> dict:
        """Hands-off approvals: gate.py says yes or no and nobody is asked. A no goes back to the agent with its reason."""
        m = s.meta.get("model")
        g = await gate.settle(s.ctx, tc, d, wanted(s), await models.route(self.policy["judge"], m), await models.route(self.policy.get("reviewer") or {}, m), born(s))
        rec.update({k: g[k] for k in ("judge", "reviewer") if g.get(k)}, **({"by": g["by"]} if g["by"] else {}), settled=g["reason"])
        audit({**rec, "final": g["final"]})
        judged = {"judge": g.get("judge")}
        await s.emit("permission", {"action": d.action, "policy": d.verdict, "reason": g["reason"], **judged, "final": g["final"], **({"by": g["by"]} if g["by"] else {})})
        memory.log(s.meta["dir"], f"[{s.id}] permission {g['final']}: {d.action[:160]} ({g['reason'][:80]})")
        if g["final"] == "allow" and g.get("job"):  # the sandbox would stop it, so LumaCode does it: your message asked for it
            worked, said = await g["job"].run()
            audit({**rec, "final": "ran outside", "worked": worked})
            await s.emit("ran_for_you", {"call": tc.get("toolCallId"), "action": g["job"].action, "ok": worked, "by": g["by"] or "rule", "said": said[-600:]})
            s.ran, s.last_deny = outside.note(g["job"], worked, said), None
            return pick("reject_once")
        if g["final"] == "allow":
            return pick("allow_once")
        await s.emit("sent_back", {"action": d.action, "reason": g["reason"], "seconds": (g.get("reviewer") or {}).get("seconds", 0)})
        s.sent_back, s.last_deny = True, (d.action, g["reason"])
        return pick("reject_once")

    async def gateway(self, s: Session, params: dict) -> dict:
        def _what(tc: dict) -> str:
            raw = tc.get("rawInput") if isinstance(tc.get("rawInput"), dict) else {}
            return raw["command"] if isinstance(raw.get("command"), str) else json.dumps(raw, sort_keys=True)

        await s.copied()
        tc = params.get("toolCall") or {}
        opts = params.get("options") or []

        def pick(kind: str) -> dict:
            o = next((o for o in opts if o.get("kind") == kind), None) or \
                next((o for o in opts if o.get("kind", "").startswith(kind.split("_")[0])), None)
            return {"outcome": {"outcome": "selected", "optionId": o["optionId"]}} if o else \
                {"outcome": {"outcome": "cancelled"}}

        job = None
        tool, passkey = mcp_http.browser_tool((tc.get("_meta") or {}).get("toolName") or tc.get("title") or ""), None
        try:
            if tool and s.meta.get("self"):
                d = Decision("deny", "LumaCode's work on itself never uses your browser. Use web_search and fetch_page", tool)
            elif tool:
                verdict, what, passkey = await self.browser.check(s, tool, tc.get("rawInput") or {})
                d = (Decision("park", "sending, paying and publishing always wait for you", what) if verdict == "stop"
                     else Decision("allow", "browsing", what))
            else:
                d = decide_tool(s.ctx, tc)
                if d.verdict in ("ask", "gray") and (job := outside.plan(s.ctx, tc)):
                    if job.look and (nothing := await job.look()):  # no use asking about it
                        s.ran, s.follow_ups = nothing, getattr(s, "follow_ups", 0) + 1
                        return pick("reject_once")
                    d = Decision("ask", job.reason, job.action)
                elif d.verdict in ("ask", "gray") and getattr(s, "follow_ups", 0) < MAX_FOLLOW_UPS and (alone := outside.joined(tc)):
                    s.ran, s.follow_ups = alone, getattr(s, "follow_ups", 0) + 1
                    return pick("reject_once")
        except ValueError as e:  # the browser can't do it at all; the tool call itself then says why
            d = Decision("allow", str(e)[:200], f"{tool}")
        except Exception as e:
            d = Decision("gray", f"policy error: {e}", json.dumps(tc.get("rawInput"))[:300])
        granted = d.verdict in ("ask", "gray") and not tool and _what(tc) in getattr(s, "granted", ())
        if granted:
            s.granted.remove(_what(tc))
            d = Decision("allow", "you approved it", d.action)
        rec = {"session": s.id, "tool": (tc.get("_meta") or {}).get("toolName"), "action": d.action,
               "policy": d.verdict, "reason": d.reason}
        if not tool and not granted and not s.meta.get("self") and hands_off() and not (job and job.card):
            return await Daemon.settled(self, s, tc, d, rec, pick)
        if granted:
            rec["by"] = "user"
        final, judged = d.verdict, None
        if d.verdict == "ask":
            final = "park"  # it leaves this Mac, so only the user can say yes
        elif d.verdict == "gray":
            judged = await judge(d.action, s.last_request, s.meta["dir"], await models.route(self.policy["judge"], s.meta.get("model")))
            rec["judge"] = judged
            final = "allow" if judged["verdict"] == "allow" else "park"
        reviewed = None
        rcfg = self.policy.get("reviewer") or {}
        if tool or d.verdict == "ask":
            rcfg = {}  # only the user can let anything be sent, paid or published
        if final == "park" and judged and judged.get("by"):
            rcfg = {}  # a cloud model has just said "ask"; asking the same one again isn't a second opinion
        if final == "park" and rcfg.get("enabled"):
            # d.action caps a shell command at 400 chars (it is the approval key); the reviewer needs the whole
            # script, or it escalates for "truncated, intent unclear" (stress run 4, 2026-12-10).
            raw = tc.get("rawInput") if isinstance(tc.get("rawInput"), dict) else {}
            full = f"shell in {s.meta['dir']}: {raw['command']}" if isinstance(raw.get("command"), str) else d.action
            reviewed = await review(full, s.last_request, s.meta["dir"], await models.route(rcfg, s.meta.get("model")))
            rec["reviewer"] = reviewed
            if reviewed["decision"] == "approve":
                final = "allow"
                rec["by"] = "reviewer"
                await s.emit("auto_approved", {"action": d.action, "reason": reviewed["reason"],
                                               "seconds": reviewed["seconds"]})
            elif reviewed["decision"] == "refuse" and Daemon.can_send_back(s):
                final = "deny"
                rec["by"] = "reviewer"
                s.refused = getattr(s, "refused", 0) + 1
                await s.emit("sent_back", {"action": d.action, "reason": reviewed["reason"],
                                           "seconds": reviewed["seconds"]})
        if final == "park" and s.meta.get("self"):
            final, d.reason = "deny", f"{d.reason}. Nobody is here at night to approve it. Find a way that stays inside this folder"
        if final == "park":
            aid = uuid.uuid4().hex[:8]
            shot = {"shot": await self.browser.picture(s)} if tool else dict(job.detail) if job else {}
            approvals_append({"id": aid, "status": "pending", "session": s.id, "created": now(),
                              "action": d.action, "reason": d.reason, "judge": judged,
                              "reviewer": reviewed, **shot})
            await s.emit("parked", {"approval": aid, "action": d.action, "reason": d.reason, "judge": judged,
                                    "reviewer": reviewed, **shot})
            fut = asyncio.get_running_loop().create_future()
            self.waiters[aid] = fut
            audit({**rec, "final": "park", "approval": aid})
            wait = RUN_WAIT if pursue.live(s) or s.meta.get("parent") else None
            if wait:
                # A loop doesn't stand still for an answer: a short wait to approve, then it finds another way.
                try:
                    decision = await asyncio.wait_for(fut, wait)
                    rec["by"] = "user"
                except asyncio.TimeoutError:
                    # The question stays open: a late yes is passed on to the chat, and counts for this one action.
                    self.waiters.pop(aid, None)
                    self.late[aid] = (s, _what(tc))
                    decision = "deny"
                    d.reason = "nobody has answered yet. Leave it, do what doesn't depend on it, and you'll be told when the user approves it"
            else:
                decision = await fut
                rec["by"] = "user"
            final = "allow" if decision == "approve" else "deny"
            rec["approval"] = aid
        audit({**rec, "final": final})
        await s.emit("permission", {"action": d.action, "policy": d.verdict, "reason": d.reason,
                                    "judge": judged, "final": final,
                                    **({"by": rec["by"]} if rec.get("by") else {})})
        memory.log(s.meta["dir"], f"[{s.id}] permission {final}: {d.action[:160]} ({d.reason[:80]})")
        if final == "allow" and job and rec.get("by") == "user":
            # The sandbox would stop it, so LumaCode does it, and tells the agent instead of letting it try.
            worked, said = await job.run()
            audit({**rec, "final": "ran outside", "worked": worked})
            await s.emit("ran_for_you", {"call": tc.get("toolCallId"), "action": job.action, "ok": worked, "said": said[-600:]})
            s.ran, s.last_deny, s.refused = outside.note(job, worked, said), None, 0
            return pick("reject_once")
        if final == "allow" and passkey and rec.get("by") == "user":
            self.browser.grant(s, passkey)
        if final == "allow":
            s.refused = 0
        if final == "deny":
            s.sent_back = rec.get("by") == "reviewer"
            why = "you declined it" if rec.get("by") == "user" else d.reason
            if s.sent_back:
                why = f"{reviewed['reason'].rstrip('.')}. If this step is the only way, tell the user what you need"
            s.last_deny = (d.action, why)
            if job and job.declined and rec.get("by") == "user":
                s.ran, s.last_deny, s.follow_ups = job.declined, None, getattr(s, "follow_ups", 0) + 1
        return pick("allow_once") if final == "allow" else pick("reject_once")

    def resolve_approval(self, aid: str, decision: str) -> dict:
        st = approvals_state().get(aid)
        if not st:
            raise web.HTTPNotFound(text=f"no approval {aid}")
        if st.get("status") != "pending":
            raise web.HTTPConflict(text=f"approval {aid} is {st.get('status')}")
        status = "approved" if decision == "approve" else "denied"
        approvals_append({"id": aid, "status": status, "resolved": now(), "by": "user"})
        fut = self.waiters.pop(aid, None)
        if fut and not fut.done():
            fut.set_result(decision)
        elif (asked := self.late.pop(aid, None)) and decision == "approve":
            s, what = asked
            s.granted = [*getattr(s, "granted", []), what]
            asyncio.get_running_loop().create_task(s.submit(f"I've now approved this, so go ahead with it: {st.get('action', '')}"))
        return {"id": aid, "status": status}

    # ---- HTTP ----------------------------------------------------------------
    def app(self) -> web.Application:
        r = web.RouteTableDef()

        def sess(req) -> Session:
            s = self.sessions.get(req.match_info["sid"])
            if not s:
                raise web.HTTPNotFound(text="no such session")
            return s

        def summary(s: Session) -> dict:
            m = s.meta
            return {"id": s.id, "dir": m["dir"], "title": m.get("title", ""), "created": m["created"],
                    "last": m.get("last") or m["created"],
                    "status": ("busy" if s.busy else ("active" if s.acp and s.acp.alive else
                                                       ("ended" if m.get("status") == "ended" else
                                                        # acp set but dead = exited without end_acp; or the last turn failed
                                                        "error" if (s.acp and not s.acp.alive) or m.get("error") else "idle"))),
                    "error": m.get("error") or ("agent process exited" if s.acp and not s.acp.alive else None),
                    "goal": m.get("goal", ""),
                    "turns": m.get("turns", 0), "restarts": m.get("restarts", 0),
                    "acp_sessions": len(m.get("acp_sessions", [])), "chat": bool(m.get("chat")), "self": bool(m.get("self")),
                    "model": m.get("model", ""), "effort": m.get("reasoning_effort", ""),
                    "run": pursue.public(m.get("run")), **({"parent": m["parent"]} if m.get("parent") else {}),
                    "usual": usual_secs("run" if pursue.live(s) else "chat"),
                    "queued": [t for t in ((i[0] if isinstance(i, tuple) else i) for i in getattr(s.queue, "_queue", ())) if t]
                    if getattr(s, "queue", None) else []}

        def apply_config(s: Session, b: dict) -> str | None:
            """Set a session's title, model and reasoning effort; returns an error message or None."""
            if ultra.of(s) and any(k in b and (b[k] or "") != s.meta.get(m, "") for k, m in (("model", "model"), ("effort", "reasoning_effort"))):
                return "the models stay as they are while UltraCode works"
            if "title" in b:
                t = " ".join(str(b["title"] or "").split())[:120]
                if t: s.meta["title"] = t
                else: s.meta.pop("title", None)  # empty title falls back to the goal-based display
            if "effort" in b:
                e = b["effort"]
                if e not in (None, "", *EFFORTS):
                    return f"effort must be one of {', '.join(EFFORTS)}"
                if e: s.meta["reasoning_effort"] = e
                else: s.meta.pop("reasoning_effort", None)
            if "model" in b:
                mdl = b["model"]
                if mdl is not None and not isinstance(mdl, str):
                    return "model must be a string"
                if mdl: s.meta["model"] = mdl[:120]
                else: s.meta.pop("model", None)
            s.save()
            return None

        async def status_now() -> dict:
            return {"ok": True, "pid": os.getpid(), "started": self.started,
                    "sessions": len(self.sessions), "damaged": len(self.damaged), "damaged_dir": str(SESSIONS.parent / "sessions-damaged"),
                    "sandbox": self.sandbox and SRT.exists(),
                    "home": str(Path.home()), "model": await self.model_status()}

        @r.get("/status")
        async def status(req):
            return web.json_response(await status_now())

        def parts() -> dict:
            name = lambda a: self.sessions[a["session"]].label() if a.get("session") in self.sessions else ""
            return {"approvals": [{**a, "title": name(a)} for a in self.pending()], "loops": loops_now(), **self_part()}

        def self_part() -> dict:
            if not (me := getattr(self, "self_work", None)):
                return {}
            files = [UI_DIR / n for n in UI_FILES]
            return {"self": {**me.state(), "questions": len(me.book.d["questions"]), "ui": str(max(f.stat().st_mtime_ns for f in files))}}

        yours = lambda: [s for s in self.sessions.values() if not s.meta.get("parent")]  # helpers' chats open from their run

        self.pulse = Pulse(lambda: {s.id: summary(s) for s in yours()}, parts, status_now)

        @r.get("/pulse")
        async def pulse(req):
            """Everything (since=0), or what changed since that answer, as soon as something does."""
            return web.json_response(await self.pulse.wait(int(req.query.get("since", 0)), req.query.get("boot", "")))

        @r.post("/projects")
        async def new_project(req):
            try:
                b = await req.json()
            except ValueError:
                b = None
            name = str((b or {}).get("name") or "").strip() if isinstance(b, dict) else ""
            if not name:
                return web.json_response({"error": "name is required"}, status=400)
            return web.json_response({"dir": str(make_project_dir(name))}, status=201)

        @r.get("/sessions")
        async def list_s(req):
            return web.json_response([summary(s) for s in yours()])

        @r.post("/sessions")
        async def new_s(req):
            b = await req.json()
            try:
                s = self.create(b.get("dir") or "", b.get("title", ""), make=bool(b.get("make")))
            except MissingFolder as e:
                return web.json_response({"error": str(e), "missing": e.dir}, status=400)
            except ValueError as e:
                return web.json_response({"error": str(e)}, status=400)
            if err := apply_config(s, {k: b[k] for k in ("model", "effort") if k in b}):
                return web.json_response({"error": err}, status=400)
            return web.json_response(summary(s), status=201)

        @r.get("/search")
        async def find_chats(req):
            newest = sorted(yours(), key=lambda s: s.meta.get("created") or "", reverse=True)
            return web.json_response(await asyncio.to_thread(search.find, [(s.id, s.events) for s in newest], req.query.get("q", "")[:200]))

        @r.post("/sessions/{sid}/config")
        async def config_s(req):
            s = sess(req)
            try:
                b = await req.json()
            except ValueError:
                b = None
            if not isinstance(b, dict):
                return web.json_response({"error": "body must be a JSON object"}, status=400)
            if err := apply_config(s, b):
                return web.json_response({"error": err}, status=400)
            return web.json_response(summary(s))

        def noted_in(d):
            """The folder a memory request names: one that a chat works in, or None for the profile."""
            if d is None:
                return None, False
            for s in self.sessions.values():
                if s.meta["dir"] == d:
                    return d, bool(s.meta.get("chat"))
            raise memory.MemoryError_("no chat works in that folder")

        @r.get("/memory")
        async def get_memory(req):
            def read():
                waiting = [{**p, "dir": None} for p in memory.read_proposals(None) if p["status"] == "needs-approval"]
                folders, seen = [], set()
                for s in list(self.sessions.values()):
                    d = s.meta["dir"]
                    if d in seen or not (Path(d) / ".luma").is_dir():
                        continue
                    seen.add(d)
                    waiting += [{**p, "dir": d, "chat": bool(s.meta.get("chat"))} for p in memory.read_proposals(d) if p["status"] == "needs-approval"]
                    if not s.meta.get("chat") and (lines := memory.folder_notes(d)):
                        folders.append({"dir": d, "lines": lines})
                return {"about": memory.about(), "waiting": waiting, "folders": folders, "file": str(memory.PROFILE)}
            return web.json_response(await asyncio.to_thread(read))

        @r.get("/sessions/{sid}/memory")
        async def session_memory(req):
            """Where the facts noted in this chat stand, by id, so its cards show what was answered elsewhere."""
            s = sess(req)
            return web.json_response({p["id"]: p["status"] for d in (s.meta["dir"], None) for p in memory.read_proposals(d)})

        @r.post("/memory")
        async def change_memory(req):
            """{add} a line about the user, {forget, section, dir} one, or answer {id, accept, dir} a proposal."""
            try:
                b = await req.json()
                if not isinstance(b, dict):
                    raise memory.MemoryError_("send an object")
                d, chat = noted_in(b.get("dir"))
                if "add" in b:
                    memory.add_to_profile(memory.validate_line(b["add"]))
                elif "forget" in b:
                    memory.forget(d, str(b.get("section") or ""), str(b["forget"]))
                elif not isinstance(b.get("accept"), bool):
                    raise memory.MemoryError_("accept must be true or false")
                else:
                    memory.resolve(d, str(b.get("id")), b["accept"], chat)
            except (ValueError, OSError) as e:
                return web.json_response({"error": str(e)}, status=400)
            return web.json_response({"ok": True})

        @r.delete("/sessions/{sid}")
        async def delete_s(req):
            # Erases the chat's folder: history, pictures and, for a chat without a folder, every file it made.
            # A project folder is never touched. The interface waits out an Undo before it calls this.
            s = sess(req)
            if s.busy:
                return web.json_response({"error": "stop the session before deleting it"}, status=409)
            for x in [s, *(x for x in list(self.sessions.values()) if x.meta.get("parent") == s.id)]:  # with its helpers
                await x.end_acp("deleted by user")
                self.sessions.pop(x.id, None)
                if x.dir.exists():
                    gone = going()
                    gone.mkdir(parents=True, exist_ok=True)
                    x.dir.rename(gone / x.id)
                    await asyncio.to_thread(shutil.rmtree, gone / x.id, ignore_errors=True)
            return web.json_response({"deleted": s.id})

        @r.get("/sessions/{sid}")
        async def get_s(req):
            s = sess(req)
            return web.json_response({**summary(s), "preview_base": f"http://{GW_HOST}:{GW_PORT}/p/{preview_key(s)}/"})

        @r.post("/sessions/{sid}/open")
        async def open_path(req):
            s = sess(req)
            b = await req.json()
            p = s.project_path(str(b.get("path") or ""))
            if p is None:
                return web.json_response({"ok": False, "error": "path not in project"}, status=400)
            app = b.get("app")
            if app:
                offered = (await asyncio.to_thread(apps.list_apps, p))["apps"]
                if not (isinstance(app, str) and app.endswith(".app") and app in {a["path"] for a in offered}):
                    return web.json_response({"ok": False, "error": "app not offered for this file"}, status=400)
                argv = ["open", "-a", app, str(p)]
            else:
                argv = ["open", "-R", str(p)] if b.get("reveal") else ["open", str(p)]
            r = await asyncio.to_thread(subprocess.run, argv, check=False, capture_output=True)
            return web.json_response({"ok": r.returncode == 0})

        @r.post("/sessions/{sid}/app")
        async def run_app(req):
            """The app a chat has built, for the user: start it if need be and open it in their browser, or stop it."""
            s = sess(req)
            b, app = await req.json(), s.meta.get("app")
            pv = preview.of(s)
            if b.get("do") == "stop":
                await pv.stop()
            elif app:
                try:
                    if not (pv.server and pv.server.alive):
                        async with pv.lock:  # the model may be starting it at this moment; serve() keeps one that runs
                            await pv.serve(app["command"], app["port"], app.get("more_ports"))
                except ValueError as e:
                    return web.json_response({"ok": False, "error": str(e)}, status=400)
                await asyncio.to_thread(subprocess.run, ["open", pv.server.url], check=False, capture_output=True)
            else:
                return web.json_response({"ok": False, "error": "this chat has no app"}, status=400)
            return web.json_response({"ok": True, "running": bool(pv.server and pv.server.alive)})

        @r.post("/sessions/{sid}/exists")
        async def exists(req):
            s = sess(req)
            b = await req.json()
            paths = b.get("paths")
            if not isinstance(paths, list) or len(paths) > 200:
                return web.json_response({"error": "paths must be a list of at most 200"}, status=400)
            found = {}
            for x in paths:
                if not isinstance(x, str) or not x:
                    continue
                rel = urllib.parse.unquote(x[7:]) if x.startswith("file://") else x
                p = s.project_path(os.path.expanduser(rel) if rel.startswith("~/") else rel)
                if p is not None and (p.is_file() or p.suffix == ".app"):
                    found[x] = str(p)
            return web.json_response({"found": found})

        @r.get("/sessions/{sid}/text")
        async def read_text(req):
            """First 200 KB of a project text file, for the preview pane (same origin as the UI)."""
            s = sess(req)
            p = s.project_path(req.query.get("path", ""))
            if p is None or not p.is_file():
                return web.json_response({"error": "not in project"}, status=404)
            cap = 200 * 1024
            with open(p, "rb") as f:
                raw = f.read(cap + 1)
            return web.json_response({"text": raw[:cap].decode("utf-8", "replace"), "truncated": len(raw) > cap})

        @r.get("/sessions/{sid}/changes/{turn:\\d+}")
        async def changes(req):
            s = sess(req)
            try:
                return web.json_response(await asyncio.to_thread(undo.review, s, int(req.match_info["turn"])))
            except LookupError as e:
                return web.json_response({"error": e.args[0]}, status=404)

        @r.post("/sessions/{sid}/changes/{turn:\\d+}/undo")
        async def undo_turn(req):
            s, n = sess(req), int(req.match_info["turn"])
            if s.busy:
                return web.json_response({"error": "Wait until this task is finished, or stop it first."}, status=409)
            try:
                async with s.files_lock:
                    out = await asyncio.to_thread(undo.swap, s, n)
            except LookupError as e:
                return web.json_response({"error": e.args[0]}, status=404)
            if out["done"]:
                # The model remembers the files as it left them.
                s.meta["undone"] = (f"[LumaCode] The user pressed {'Undo' if out['undone'] else 'Redo'} on the files of an earlier task, "
                                    "so they may not be as you left them. Read a file again before you change it.\n\n")
                s.save()
                await s.emit("undo", {"turn": n, **out})
            return web.json_response(out)

        @r.post("/sessions/{sid}/render")
        async def render_file(req):
            s = sess(req)
            b = await req.json()
            p = s.project_path(str(b.get("path") or ""))
            if p is None or not p.is_file():
                return web.json_response({"ok": False, "error": "path not in project"}, status=400)
            kind, fn = renderer(p.suffix)
            if not fn:
                return web.json_response({"ok": False, "error": "not a renderable file"}, status=400)
            try:
                out = await asyncio.to_thread(fn, p, Path(s.meta["dir"]).resolve())
            except ValueError as e:
                return web.json_response({"ok": False, "error": str(e)})
            return web.json_response({"ok": True, "kind": kind, "pngs": [str(Path(x).resolve()) for x in out.get("pngs") or []]})

        @r.get("/sessions/{sid}/apps")
        async def file_apps(req):
            s = sess(req)
            p = s.project_path(req.query.get("path") or "")
            if p is None:
                return web.json_response({"error": "path not in project"}, status=400)
            return web.json_response(await asyncio.to_thread(apps.list_apps, p))

        @r.post("/sessions/{sid}/prompt")
        async def prompt(req):
            s = sess(req)
            b = await req.json()
            if s.meta.get("parent"):
                return web.json_response({"error": "this is a helper's chat; write in the main one"}, status=409)
            if b.get("rewind"):  # the message went back in the box: the turn after it is dropped, not answered
                if s.busy or s.queue.qsize():
                    return web.json_response({"error": "it's still working; wait for it to finish"}, status=409)
                await s.rewind()
            atts = b.get("attachments") or []
            if not isinstance(atts, list):
                return web.json_response({"error": "attachments must be a list"}, status=400)
            root = Path(s.meta["dir"]).resolve()
            clean = []
            for a in atts:
                p = s.project_path(str(a)) if isinstance(a, str) and a else None
                if p is None or not p.is_file():
                    return web.json_response({"error": f"attachment not in project: {a}"}, status=400)
                clean.append(str(p.relative_to(root)))
            try:
                if b.get("ultra") and (b.get("loop") or pursue.live(s)):
                    raise ValueError("UltraCode can't be combined with a loop" if b.get("loop") else "something is already running in this chat; stop it first")
                run = await asyncio.to_thread(ultra.options, b["ultra"], s) if b.get("ultra") else pursue.options(b)
            except ValueError as e:
                return web.json_response({"error": str(e)}, status=400)
            if run:
                d = os.path.realpath(s.meta["dir"])
                if any(o is not s and pursue.live(o) and os.path.realpath(o.meta["dir"]) == d for o in self.sessions.values()):
                    return web.json_response({"error": "another loop is already working in this folder"}, status=409)
            q = await (s.submit(b["text"], clean, run) if run else s.submit(b["text"], clean) if clean else s.submit(b["text"]))
            return web.json_response({"queued": q}, status=202)

        @r.post("/sessions/{sid}/run")
        async def run_action(req):
            """extend a goal or loop that's going, resume one that isn't, or restore the last version that worked."""
            s, b = sess(req), await req.json()
            run, act = s.meta.get("run"), b.get("action")
            if not run:
                return web.json_response({"error": "no goal or loop in this chat"}, status=404)
            try:
                m = (pursue.options({"loop": True, "minutes": b["minutes"]}) or {}).get("minutes") if b.get("minutes") is not None else None
            except ValueError as e:
                return web.json_response({"error": str(e)}, status=400)
            if act in ("review", "start") and await ultra.act(s, act):
                pass
            elif act == "extend" and pursue.live(s) and m and not run.get("ultra"):
                await pursue.tell(s, deadline=run["deadline"] + m * 60, minutes=(run["minutes"] or pursue.GOAL_CAP) + m)
            elif act == "resume" and not s.busy and not pursue.live(s) and not (run.get("ultra") and run["status"] == "done"):
                await pursue.resume(s, m)
                await s.submit(None, run={"resume": True})
            elif act == "restore" and not s.busy and run.get("good"):
                if not await asyncio.to_thread(pursue.restore, s, run["good"]):
                    return web.json_response({"error": "the earlier version couldn't be put back"}, status=500)
                await s.emit("notice", {"text": "Went back to the last version that passed its check"})
            else:
                return web.json_response({"error": "that isn't possible right now"}, status=409)
            return web.json_response(summary(s))

        @r.post("/sessions/{sid}/attachments")
        async def attach(req):
            s = sess(req)
            root = Path(s.meta["dir"]).resolve()
            folder = root / "attachments"
            folder.mkdir(exist_ok=True)
            reader = await req.multipart()
            out, total, written = [], 0, []
            while (part := await reader.next()) is not None:
                if not part.filename:
                    continue
                dest = unique_path(folder, safe_name(part.filename))
                size, too_big = 0, False
                with open(dest, "wb") as f:
                    while chunk := await part.read_chunk(1 << 16):
                        size += len(chunk)
                        total += len(chunk)
                        if size > (ATTACH_MAX_ZIP if dest.suffix.lower() == ".zip" else ATTACH_MAX_FILE) \
                                or total > ATTACH_MAX_REQ:
                            too_big = True
                            break
                        f.write(chunk)
                written.append(dest)
                if too_big:
                    for w in written:
                        w.unlink(missing_ok=True)
                    cap = ("200 MB for a zip" if dest.suffix.lower() == ".zip" else "50 MB per file") \
                        if total <= ATTACH_MAX_REQ else "200 MB per upload"
                    return web.json_response({"error": f"{part.filename} is too large ({cap})"}, status=413)
                out.append((dest, size))
            res = []
            for dest, size in out:
                item = {"name": dest.name, "path": str(dest.relative_to(root)), "size": size, "type": attach_type(dest.name)}
                item.update(await asyncio.to_thread(prepare_upload, dest, root))
                item["type"] = attach_type(item["name"])
                res.append(item)
            return web.json_response(res)

        @r.get("/sessions/{sid}/events")
        async def events(req):
            s = sess(req)
            since = int(req.query.get("since", 0))
            lines = s.events.read_text().splitlines() if s.events.exists() else []
            return web.json_response({"next": len(lines), "events": [e for l in lines[since:] if (e := _event(l))]})

        @r.get("/sessions/{sid}/stream")
        async def stream(req):
            s = sess(req)
            ws = web.WebSocketResponse(heartbeat=30, protocols=("luma",))
            await ws.prepare(req)
            since, first = int(req.query.get("since", 0)), _Hold()
            saved = s.events.read_text().splitlines()[since:] if s.events.exists() else []
            s.subscribers.add(first)
            try:
                for l in saved:
                    await ws.send_str(l)
                while first.late:
                    await ws.send_json(first.late.pop(0))
            finally:
                s.subscribers.discard(first)
            s.subscribers.add(ws)
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        b = json.loads(msg.data)
                    except json.JSONDecodeError:
                        continue
                    if b.get("type") == "prompt":
                        await s.submit(b["text"])
                    elif b.get("type") in ("approve", "deny"):
                        self.resolve_approval(b["id"], b["type"])
            s.subscribers.discard(ws)
            return ws

        @r.get("/approvals")
        async def approvals(req):
            st = req.query.get("status")
            items = [a for a in approvals_state().values() if not st or a.get("status") == st]
            return web.json_response(items)

        @r.post("/approvals/{aid}")
        async def decide(req):
            b = await req.json()
            if b.get("decision") not in ("approve", "deny"):
                raise web.HTTPBadRequest(text="decision must be approve or deny")
            return web.json_response(self.resolve_approval(req.match_info["aid"], b["decision"]))

        @r.post("/sessions/{sid}/cancel")
        async def cancel(req):
            return web.json_response({"cancelled": await Session.stop(sess(req))})

        mimes = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml"}

        def ui_file(path: Path) -> web.Response:
            if not path.is_file():
                raise web.HTTPNotFound(text="not found")
            return web.Response(body=path.read_bytes(), content_type=mimes.get(path.suffix, "application/octet-stream"),
                                charset="utf-8" if path.suffix in mimes else None, headers=UI_HEADERS)

        @r.get("/ui")
        async def ui_index(req):
            return ui_file(UI_DIR / "index.html")

        @r.get("/ui/vendor/{name}")
        async def ui_vendor(req):
            rel = VENDOR_FILES.get(req.match_info["name"])
            if not rel:
                raise web.HTTPNotFound(text="not found")
            return ui_file(VENDOR_NM / rel)

        @r.get("/ui/{name}")
        async def ui_static(req):
            name = req.match_info["name"]
            if name not in UI_FILES:
                raise web.HTTPNotFound(text="not found")
            return ui_file(UI_DIR / name)

        @r.post("/sessions/{sid}/end")
        async def end(req):
            s = sess(req)
            if pursue.live(s):
                await Session.stop(s)
                await asyncio.wait({s.worker}, timeout=10)
            await s.end_acp("ended by user")
            s.meta["status"] = "ended"
            s.save()
            return web.json_response(summary(s))

        @r.post("/shutdown")
        async def shutdown(req):
            asyncio.get_running_loop().call_later(0.2, lambda: os.kill(os.getpid(), signal.SIGTERM))
            return web.json_response({"ok": True})

        @r.get("/upkeep")
        async def upkeep_get(req):
            return web.json_response(upkeep.last())

        @r.post("/upkeep")
        async def upkeep_run(req):
            return web.json_response(await asyncio.to_thread(upkeep.run, self.tools))

        @r.get("/settings")
        async def settings_get(req):
            return web.json_response(prefs(crafts.load_settings()))

        def prefs(cur: dict) -> dict:
            return {"voice_skill": cur.get("voice_skill"), "approvals": "ask" if cur.get("approvals") == "ask" else "auto",
                    "second_look": cur.get("second_look", True) is not False}

        @r.post("/settings")
        async def settings_set(req):
            try:
                b = await req.json()
            except ValueError:
                b = None
            if not isinstance(b, dict):
                return web.json_response({"error": "body must be a JSON object"}, status=400)
            unknown = set(b) - {"voice_skill", "approvals", "second_look"}
            if unknown:
                return web.json_response({"error": f"unknown keys: {', '.join(sorted(unknown))}"}, status=400)
            cur = crafts.load_settings()
            if "voice_skill" in b:
                v = b["voice_skill"]
                if v is not None and not isinstance(v, str):
                    return web.json_response({"error": "voice_skill must be a string or null"}, status=400)
                cur["voice_skill"] = v or None
            if b.get("approvals", "auto") not in ("auto", "ask"):
                return web.json_response({"error": "approvals must be auto or ask"}, status=400)
            if not isinstance(b.get("second_look", True), bool):
                return web.json_response({"error": "second_look must be true or false"}, status=400)
            cur.update({k: b[k] for k in ("approvals", "second_look") if k in b})
            crafts.save_settings(cur)
            return web.json_response(prefs(cur))

        @r.get("/loops")
        async def loop_list(req):
            return web.json_response(loops_now())

        def loops_now() -> list[dict]:
            """The goals and loops at work, for the Mac app's menu and its question when you quit."""
            return [{"id": f"run-{s.id}", "session": s.id, "dir": s.meta["dir"], "goal": s.meta.get("goal", ""), "title": " ".join((s.meta.get("title") or s.meta.get("goal") or "").split())[:80],
                      "status": "running", "phase": run["phase"], "started": run["started"], "deadline": run["deadline"], "minutes": run["minutes"]}
                    for s in self.sessions.values() if (run := pursue.live(s))]

        @r.post("/loops/{lid}/stop")
        async def loop_stop(req):
            s = self.sessions.get(req.match_info["lid"].removeprefix("run-"))
            if not s:
                raise web.HTTPNotFound(text="no such loop")
            await s.stop()
            if s.worker and not s.worker.done():
                await asyncio.wait({s.worker}, timeout=5)
            return web.json_response({"stopping": True, "status": (s.meta.get("run") or {}).get("status")})

        @r.post("/wake")
        async def wake(req):
            b = await req.json() if req.can_read_body else {}
            self._waking = asyncio.create_task(self.wake(self.sessions.get((b or {}).get("session"))))
            return web.json_response({"ok": True}, status=202)

        @r.get("/health")
        async def health(req):
            return web.json_response({"ok": True})

        token = self.token or ensure_token()

        @web.middleware
        async def guard(req, handler):
            if req.host not in ALLOWED_HOSTS:
                return web.json_response({"error": "bad host"}, status=403)
            origin = req.headers.get("Origin")
            if origin is not None and origin not in {"http://" + h for h in ALLOWED_HOSTS}:
                return web.json_response({"error": "bad origin"}, status=403)
            if req.method == "GET" and (req.path == "/health" or req.path == "/ui" or req.path.startswith("/ui/")):
                return await handler(req)
            got = req.headers.get("X-Luma-Token")
            if got is None and req.headers.get("Upgrade", "").lower() == "websocket" and req.path.endswith("/stream"):
                protos = [p.strip() for p in req.headers.get("Sec-WebSocket-Protocol", "").split(",")]
                got = next((p[len("luma-token."):] for p in protos if p.startswith("luma-token.")), None)
            if not got or not secrets.compare_digest(got, token):
                return web.json_response({"error": "unauthorized"}, status=401)
            return await handler(req)

        app = web.Application(middlewares=[guard])
        settings_api.add_routes(r, self)
        skills_api.add_routes(r, self)
        self_api.add_routes(r, self)
        app.add_routes(r)
        app.on_shutdown.append(self._on_shutdown)
        return app

    def with_gateway(self, app: web.Application) -> web.Application:
        """Run the model gateway (7789) alongside the control app."""
        self.gw = Gateway(self)

        async def gw_start(_):
            await self.gw.start()
            try:
                await webproxy.start(webproxy.BROWSER_PROXY_PORT, strict=True)
            except OSError as e:
                log.warning("browser proxy not started, so the browser can't open pages: %s", e)
            try:
                self.webproxy = await webproxy.start()
            except OSError as e:
                self.webproxy = None
                log.warning("web proxy not started: %s", e)
            for s in list(self.sessions.values()):
                try:
                    if await pursue.after_restart(s):
                        await pursue.resume(s, keep_clock=True)
                        await s.submit(None, run={"resume": True})
                except Exception:
                    log.exception("goal or loop resume failed")

            self._tidying = asyncio.create_task(self._tidy())
            self.self_work = self_work.Improver(self)
            self._improving = asyncio.create_task(self.self_work.run())
            self._upkeeping = asyncio.create_task(self._upkeep())

        async def gw_stop(_):
            self._tidying.cancel()
            self._upkeeping.cancel()
            self.self_work.awake.keep(False)
            await self.gw.stop()
            if getattr(self, "webproxy", None):
                self.webproxy.close()
        app.on_startup.append(gw_start)
        app.on_cleanup.append(gw_stop)
        return app

    def schedule_standby(self, after: float | None = None) -> None:
        """Once no session is working, ask the model server to hand back the model's
        memory (Splash keeps serving and reloads on the next request), so it idles at standby size."""
        if getattr(self, "_standby", None):
            self._standby.cancel()
        self._standby = asyncio.get_running_loop().create_task(self._standby_after(STANDBY_AFTER if after is None else after))

    async def _upkeep(self) -> None:
        await asyncio.sleep(600)
        while True:
            if crafts.load_settings().get("upkeep", True) is False:
                await asyncio.sleep(3600); continue
            if not self._all_idle():
                await asyncio.sleep(1800); continue
            try:
                await asyncio.to_thread(upkeep.run, self.tools)
            except Exception:
                log.exception("upkeep failed")
            await asyncio.sleep(86400)

    def _all_idle(self) -> bool:
        me = getattr(self, "self_work", None)  # its trial runs use the model without a chat here
        return not any(getattr(s, "busy", False) for s in self.sessions.values()) and not (me and me.working)

    async def wake(self, s: Session | None = None) -> None:
        """You're about to type: have the model back in memory by the time you press Enter. Never loads another model."""
        gw = getattr(self, "gw", None)
        m = gw and gw._model(s or SimpleNamespace(meta={}))
        if not gw or not getattr(self, "model_off", True) or gw.gate.busy or m.get("cloud"):
            return
        if await asyncio.to_thread(memory_short) or (m.get("load") and not await models.answers(m)) or gw.gate.busy:
            return
        await gw.gate.acquire()
        self.model_off = False
        try:
            async with gw._client().post(m["url"] + "/chat/completions", json={
                    "model": m["id"], "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1},
                    timeout=aiohttp.ClientTimeout(total=60)) as r:
                await r.read()
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            log.info("wake: %s", e)
        finally:
            gw.gate.release()
            self.schedule_standby()

    def pending(self) -> list[dict]:
        """Approvals waiting for an answer; the file is read again only when it changed."""
        try:
            at = APPROVALS.stat().st_mtime_ns
        except OSError:
            at = 0
        if getattr(self, "_pending", (None,))[0] != at:
            self._pending = (at, [a for a in approvals_state().values() if a.get("status") == "pending"])
        return self._pending[1]

    def keep_awake(self) -> None:
        """The Mac doesn't idle to sleep in the middle of a task. (A goal or loop has done this itself all along.)"""
        on, p = not self._all_idle(), getattr(self, "caff", None)
        if on and not p:
            try:
                self.caff = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass
        elif p and not on:
            p.terminate()
            p.wait()
            self.caff = None

    async def close_idle(self) -> None:
        """Close the helper processes of chats nobody has used for a while. The next message starts them again."""
        after = IDLE_CLOSE_SHORT if await asyncio.to_thread(memory_short) else IDLE_CLOSE
        for s in list(self.sessions.values()):
            if (s.acp and not s.busy and s.queue.empty() and not pursue.live(s)
                    and time.monotonic() - getattr(s, "quiet_since", time.monotonic()) > after):
                await s.end_acp("idle")

    async def _tidy(self) -> None:
        while True:
            await asyncio.sleep(60)
            try:
                await self.close_idle()
            except Exception:
                log.exception("closing idle chats failed")

    async def _standby_after(self, delay: float, tries: int = 180) -> None:
        end = time.monotonic() + delay
        while (left := end - time.monotonic()) > 0:
            await asyncio.sleep(min(5, left))
            if await asyncio.to_thread(memory_short):
                break
        gw = getattr(self, "gw", None)
        if not gw:
            return
        # Splash answers 409 while any request is still running (a cancelled one winding down, a background call),
        # so try again each second for up to 3 minutes, unless a task starts meanwhile.
        for _ in range(tries):
            if not self._all_idle():
                return
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as c:
                    async with c.post((gw.upstream or (await models.up())["url"]) + "/memory/release") as r:
                        log.info("standby: model memory release -> %s", r.status)
                        if r.status != 409:
                            self.model_off = r.status == 200
                            return
            except Exception as e:
                log.info("standby: release failed: %s", e)
                return
            await asyncio.sleep(1)

    async def model_status(self) -> dict:
        """The models a chat can pick: which are loaded, and whether a call is backing off now."""
        out = {"reachable": None, "models": [], "waiting": time.monotonic() < getattr(self, "model_wait_until", 0)}
        return {**out, **await models.status()} if getattr(self, "gw", None) else out

    async def close_streams(self) -> None:
        """Tell every open browser stream we are going away, so shutdown does not wait on them."""
        wss = [ws for s in self.sessions.values() for ws in list(s.subscribers) if hasattr(ws, "close")]
        for s in self.sessions.values():
            s.subscribers.clear()
        if wss:
            await asyncio.gather(*(ws.close(code=WSCloseCode.GOING_AWAY, message=b"daemon stopping") for ws in wss),
                                 return_exceptions=True)

    async def _on_shutdown(self, app) -> None:
        if self.pulse:
            self.pulse.close()
        if getattr(self, "_improving", None):
            self._improving.cancel()
            await self.self_work.close()
        try:
            await asyncio.wait_for(self.browser.close(), 10)
        except Exception:
            log.exception("the browser didn't close cleanly")
        for s in list(self.sessions.values()):
            if getattr(s, "busy", False):
                try:
                    secs = round(time.monotonic() - (getattr(s, "turn_t0", None) or time.monotonic()), 1)
                    s.meta["error"] = "interrupted by daemon restart"
                    s.save()
                    await s.emit("turn_end", {"stopReason": "interrupted", "seconds": secs})
                except Exception:
                    log.exception("interrupt notice failed")
            getattr(s, "flush", lambda: None)()
        await self.close_streams()
        workers = [s.worker for s in self.sessions.values() if getattr(s, "worker", None) and not s.worker.done()]
        for w in workers:
            w.cancel()
        if workers:
            await asyncio.gather(*workers, return_exceptions=True)
        closes = [s.acp.close() for s in self.sessions.values() if s.acp]
        closes += [s.preview.close() for s in self.sessions.values() if getattr(s, "preview", None)]
        if closes:
            await asyncio.gather(*closes, return_exceptions=True)  # keep status active so the next start re-injects and resumes


def trim_cache() -> None:
    size = sum(f.stat().st_blocks * 512 for f in CACHE.rglob("*") if f.is_file() and not f.is_symlink()) if CACHE.is_dir() else 0
    if size > CACHE_MAX:
        shutil.rmtree(CACHE, ignore_errors=True)
    CACHE.mkdir(parents=True, exist_ok=True)


def log_to_file() -> None:
    """At most 4 MB of log. It used to be one file that nobody trimmed, 80 MB in a week, nearly all of it requests."""
    if LOG_FILE.exists() and LOG_FILE.stat().st_size > 5_000_000:
        with open(LOG_FILE, "rb") as f:
            f.seek(-1_000_000, os.SEEK_END)
            tail = f.read()
        LOG_FILE.write_bytes(tail[tail.find(b"\n") + 1:])
    out = logging.StreamHandler() if sys.stderr.isatty() else logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=1)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", handlers=[out])


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    log_to_file()
    from .config import ensure_profile, with_homebrew
    os.environ["PATH"] = with_homebrew(os.environ.get("PATH", ""))
    ensure_profile()
    d = Daemon()
    d.load()
    try:
        skills.ensure_builtins(available=d.tools)
        skills.ensure_adapted()
        threading.Thread(target=trim_cache, daemon=True).start()
        undo.clean(SESSIONS)
        threading.Thread(target=clones.share_skills, args=(DATA, Path.home() / ".claude"), daemon=True).start()
    except Exception:
        logging.exception("builtin skill install failed")
    pidf = DATA / "lumad.pid"
    pidf.write_text(str(os.getpid()))
    try:
        web.run_app(d.with_gateway(d.app()), host=HOST, port=PORT, shutdown_timeout=3.0, access_log=None, print=lambda *_: log.info("lumad listening on %s:%s", HOST, PORT))
    finally:
        try:
            if pidf.read_text().strip() == str(os.getpid()):
                pidf.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    main()
