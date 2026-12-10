"""lumad: the harness daemon. HTTP + WebSocket API on 127.0.0.1:7788.

Each session is a project folder plus one Qwen Code ACP subprocess. The daemon is
the ACP client and answers every session/request_permission through the gateway.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re

import signal
import secrets
import subprocess
import time
import uuid
from pathlib import Path

import aiohttp
from aiohttp import WSCloseCode, WSMsgType, web

from . import crafts, memory, outputs, skills
from .acp import AcpClient
from .config import (ALLOWED_HOSTS, TOKEN_FILE, ensure_token, APPROVALS, AUDIT, CONTEXT_FILE, DATA, HARNESS, HOST, PORT, PYTHON, QWEN_HOME_TEMPLATE,
                     QWEN_SH, SESSIONS, SRT)
from .focus import focus_card
from . import kinds, mcp_http, webproxy
CONTEXT_WINDOW = 131072  # the model's real limit
COMPACT_AT = 0.85
from .gateway import GW_HOST, GW_PORT, Gateway, build_card
from .judge import judge
from .policy import Ctx, Decision, decide_tool, load_policy

STANDBY_AFTER = 10  # seconds of quiet after a finished turn before the model is released (a stopped turn: at once)
log = logging.getLogger("lumad")
MAX_TURNS = 50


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
            out.setdefault(r["id"], {}).update(r)
    return out


def approvals_append(rec: dict) -> None:
    with open(APPROVALS, "a") as f:
        f.write(json.dumps(rec) + "\n")


def notify(title: str, body: str) -> None:
    """Phase 4 will send ntfy with signed Approve/Deny; for now it only logs."""
    log.warning("NOTIFY %s: %s", title, body)


# ---- sessions ---------------------------------------------------------------
UI_DIR = Path(__file__).resolve().parent.parent / "ui"
VENDOR_NM = Path(__file__).resolve().parent.parent / "vendor" / "node_modules"
VENDOR_FILES = {"marked.min.js": "marked/lib/marked.umd.js", "purify.min.js": "dompurify/dist/purify.min.js",
                "highlight.min.js": "@highlightjs/cdn-assets/highlight.min.js",
                "hl-light.min.css": "@highlightjs/cdn-assets/styles/github.min.css",
                "hl-dark.min.css": "@highlightjs/cdn-assets/styles/github-dark.min.css"}
UI_HEADERS = {"Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob: http://127.0.0.1:7789; "
              "frame-src http://127.0.0.1:7789; connect-src 'self' ws://127.0.0.1:7788 ws://localhost:7788; frame-ancestors 'none'",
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


class Session:
    def __init__(self, daemon: "Daemon", meta: dict):
        self.d = daemon
        self.meta = meta
        self.dir = SESSIONS / meta["id"]
        self.events = self.dir / "events.jsonl"
        self.acp: AcpClient | None = None
        self.acp_sid: str | None = None
        self.queue: asyncio.Queue = asyncio.Queue()
        self.worker: asyncio.Task | None = None
        self.subscribers: set[web.WebSocketResponse] = set()
        self.tools: dict[str, dict] = {}
        self.last_request = meta.get("last_request", "")
        self.used_tokens = 0
        self.ctx = Ctx(meta["dir"], daemon.policy)
        self.busy = False
        self.mcp_ready = asyncio.Event()  # set when Qwen Code's tools/list reaches our /mcp
        self.mcp_waited = False
        self.listeners: list = []  # loop engine hooks: fn(kind, data) on every event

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
        (self.dir / "meta.json").write_text(json.dumps(self.meta, indent=1))

    def nevents(self) -> int:
        return sum(1 for _ in open(self.events)) if self.events.exists() else 0

    async def emit(self, kind: str, data: dict) -> None:
        ev = {"ts": now(), "type": kind, **data}
        with open(self.events, "a") as f:
            f.write(json.dumps(ev) + "\n")
        for cb in list(self.listeners):
            try:
                cb(kind, data)
            except Exception:
                log.exception("listener failed")
        dead = []
        for ws in self.subscribers:
            try:
                await ws.send_json(ev)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.subscribers.discard(ws)

    # -- ACP lifecycle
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
            mp["baseUrl"] = f"http://{GW_HOST}:{GW_PORT}/s/{self.id}/v1"
        kind = self.meta.get("kind", "build")
        # per-kind allow-list: only these built-ins exist (no tool_search/tool_call, so nothing is deferred)
        s["tools"]["core"] = mcp_http.core(kind)
        s["tools"]["exclude"] = mcp_http.excluded(kind)
        s["model"]["skipStartupContext"] = True
        for mp in s.get("modelProviders", {}).get("openai", []):
            mp.setdefault("generationConfig", {})["contextWindowSize"] = CONTEXT_WINDOW
        # Qwen's own summary is a last resort: compact only near 0.85 of the real window
        s["model"]["chatCompression"] = {"contextPercentageThreshold": COMPACT_AT}
        s.setdefault("context", {})["autoCompactThreshold"] = COMPACT_AT
        s["mcpServers"] = {mcp_http.MCP_NAME: {"httpUrl": f"http://{GW_HOST}:{GW_PORT}/s/{self.id}/mcp",
                                               "trust": True, "alwaysLoadTools": True, "timeout": 30000}}
        (qh / "system.md").write_text(mcp_http.render_prompt(kind))
        skills.place(qh, kind, project=self.meta["dir"], named=self.meta.get("named", []))
        # only skills LumaCode placed (user level); skip Qwen Code's bundled, project and extension skills
        s["skills"] = {"disabledLevels": ["project", "extension", "bundled"]}
        s["memory"] = {"enableManagedAutoMemory": False, "enableManagedAutoDream": False, "enableAutoSkill": False}
        # Qwen Code's "suggested next prompt" re-reads the whole conversation after every turn (67 s on a 57K-token
        # news run), keeping the model busy so it can't go to standby; LumaCode's UI never shows the suggestion.
        s.setdefault("ui", {})["enableFollowupSuggestions"] = False
        (qh / "settings.json").write_text(json.dumps(s, indent=1))
        # frozen per session: profile, then project card, then task state
        (qh / CONTEXT_FILE).write_text(mcp_http.startup_line(self.meta["dir"]) + memory.build_context(self.meta["dir"]))
        return qh

    def _argv(self) -> list[str]:
        base = [str(QWEN_SH), "--acp", "--approval-mode", "default"]
        if self.d.sandbox and SRT.exists():
            # 127.0.0.1 goes through srt's proxy (not NO_PROXY), so the allow-list admits 7789 and refuses 7788
            return [str(SRT), "--settings", str(self._srt_settings()), "--",
                    "/usr/bin/env", "NO_PROXY=localhost,::1", "no_proxy=localhost,::1"] + base
        return base

    def _srt_settings(self) -> Path:
        p = self.dir / "srt.json"
        pol = self.d.policy
        web_hosts = skills.project_hosts(self.meta.get("kind", "build"), named=self.meta.get("named", []))
        cfg = {
            # allowLocalBinding off: no direct localhost; srt's allow-list proxy admits only 7789 of our ports.
            # An enabled skill may also reach the hosts its own scripts and config name (the news skill: its feeds).
            "network": {"allowedDomains": [f"{GW_HOST}:{GW_PORT}"] + [d for d in pol["network"]["allowed_domains"] if not d.endswith(":7788")]
                        + [h for h in web_hosts if h not in ("127.0.0.1", "localhost")],
                        "deniedDomains": ["169.254.169.254", "127.0.0.1:7788", "localhost:7788"],
                        "allowLocalBinding": False},
            "filesystem": {
                "denyRead": [os.path.expanduser(x) for x in ("~/.ssh", "~/.aws", "~/.gnupg", "~/Library/Keychains")]
                            + [str(TOKEN_FILE)],
                "allowWrite": [self.meta["dir"], str(self.dir), "/tmp", "/private/tmp",
                               os.path.realpath(os.environ.get("TMPDIR", "/tmp"))],
                "denyWrite": [os.path.join(self.meta["dir"], ".git/hooks"),
                              os.path.join(self.meta["dir"], ".luma/state.md"),
                              os.path.join(self.meta["dir"], ".luma/project.md"),
                              os.path.expanduser("~/Library/LaunchAgents")],
            },
        }
        # A skill that reads the web (its scripts fetch feeds, then whatever articles and pictures those link to)
        # gets the open web through LumaCode's proxy: public sites on 80/443 only, nothing on this Mac or the LAN.
        if web_hosts and getattr(self.d, "webproxy", None):
            cfg["network"]["httpProxyPort"] = webproxy.WEB_PROXY_PORT
        p.write_text(json.dumps(cfg, indent=1))
        return p

    async def ensure_acp(self) -> None:
        if self.acp and self.acp.alive and self.acp_sid:
            return
        promoted = memory.promote_auto(self.meta["dir"])
        qh = self._qwen_home()
        env = dict(os.environ, QWEN_HOME=str(qh), LUMA_PROJECT=self.meta["dir"], QWEN_SYSTEM_MD=str(qh / "system.md"),
                   **skills.project_env(self.meta["dir"], self.meta.get("kind", "build"), named=self.meta.get("named", [])))
        self.acp = AcpClient(self.on_request, self.on_notify)
        await self.acp.start(self._argv(), self.meta["dir"], env, str(self.dir / "qwen.stderr.log"))
        init = await self.acp.request("initialize", {"protocolVersion": 1, "clientCapabilities": {
            "fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}}, timeout=120)
        res = await self.acp.request("session/new", {"cwd": self.meta["dir"], "mcpServers": [
            {"type": "http", "name": mcp_http.MCP_NAME, "url": f"http://{GW_HOST}:{GW_PORT}/s/{self.id}/mcp", "headers": []}]}, timeout=180)
        self.acp_sid = res["sessionId"]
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
        if k == "tool_call" or (k == "agent_message_chunk" and (u.get("content") or {}).get("text", "").strip()):
            self.last_deny = None  # the model moved on after a refusal, so the turn didn't end on it
        if k == "tool_call":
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
                if u["status"] == "completed" and t.get("kind") == "edit":
                    paths = [l.get("path") for l in t.get("locations") or [] if l.get("path")]
                    paths = paths or [raw.get(k) for k in ("file_path", "absolute_path", "path") if raw.get(k)][:1]
                    self.turn_files = getattr(self, "turn_files", []) + paths
        await self.emit("update", {"update": u})

    async def on_request(self, method: str, params: dict) -> dict:
        if method == "session/request_permission":
            return await self.d.gateway(self, params)
        await self.emit("agent_request", {"method": method})
        raise NotImplementedError(method)

    # -- prompts
    def focus(self) -> str:
        goal = self.meta.get("title") or memory.section_first(self.meta["dir"], "Goal") or self.last_request
        step = memory.section_first(self.meta["dir"], "Now") or "the user's message above"
        turns = self.meta.get("turns", 0)
        budget = f"turn {turns}/{MAX_TURNS}, context {self.used_tokens // 1000}K of 128K"
        return focus_card(goal, step, None, budget)

    def gateway_card(self) -> str:
        """Focus card the gateway appends to agent-loop model calls."""
        goal = self.meta.get("goal") or self.meta.get("title") or self.last_request
        now_ = next((e.get("content", "") for e in getattr(self, "plan", []) if e.get("status") == "in_progress"),
                    "") or self.last_request
        return build_card(goal, now_, getattr(self, "calls_this_turn", 1), self.used_tokens)

    async def submit(self, text: str, attachments: list | None = None) -> int:
        await self.queue.put((text, attachments or []) if attachments else text)
        if not self.worker or self.worker.done():
            self.worker = asyncio.create_task(self._work())
        return self.queue.qsize()

    async def _work(self) -> None:
        while not self.queue.empty():
            item = await self.queue.get()
            text, atts = item if isinstance(item, tuple) else (item, [])
            self.busy = True
            self.last_stop = None
            self.turn_t0 = time.monotonic()
            try:
                await (self._run_prompt(text, atts) if atts else self._run_prompt(text))
            except Exception as e:
                log.exception("prompt failed")
                self.meta["error"] = str(e)[:500]
                self.save()
                await self.emit("error", {"message": str(e)[:500]})
            finally:
                self.busy = False
        # Stopped by the user: hand the model's memory back now, not after the usual short wait.
        self.d.schedule_standby(0 if getattr(self, "last_stop", None) == "cancelled" else None)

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

    async def _run_prompt(self, text: str, attachments: list | None = None) -> None:
        attachments = list(attachments or [])
        self.last_request = text
        self.meta["last_request"] = text
        self.meta.pop("error", None)
        self.meta.setdefault("goal", text)
        self.calls_this_turn = 0
        self.last_deny = None
        self.meta["turns"] = self.meta.get("turns", 0) + 1
        try:
            # Skills the user names (/news) get their folders and sites in the sandbox before Qwen Code starts.
            # min: a skill first named after the session's Qwen Code process started gets its guide but not its
            # sandbox sites until that process restarts; restart it when such a skill shows up if this bites.
            for n in crafts.named_skills(text):
                if n not in self.meta.setdefault("named", []):
                    self.meta["named"].append(n)
            guide, picked = crafts.preamble(text, self.meta.get("kind", "build"), self.meta.get("crafts", []),
                                          attachments=attachments, project=self.meta["dir"])
        except OSError:
            guide, picked = "", []
        if picked:
            self.meta["crafts"] = self.meta.get("crafts", []) + picked
        self.save()
        await self.emit("user", {"text": text, **({"attachments": attachments} if attachments else {})})
        model_text = text
        if attachments:
            root = Path(self.meta["dir"]).resolve()
            model_text += "\n\n[Attached files]\n" + "\n".join(describe_attachment(a, root) for a in attachments)
        for c in picked:
            await self.emit("notice", {"text": f"Using the {c} guide"})
        await self.ensure_acp()
        await self.wait_mcp()
        card = ""  # focus card now rides on model calls via the gateway
        if self.meta.get("resumed_note"):
            card = "\n\n" + self.meta.pop("resumed_note")
        memory.log(self.meta["dir"], f"[{self.id}] prompt: {text[:200]}")
        self.reply, self.turn_files, wall0 = "", [], time.time() - 1
        t0 = time.monotonic()
        res = await self.acp.request("session/prompt", {"sessionId": self.acp_sid,
                                                        "prompt": [{"type": "text", "text": guide + model_text + card}]})
        stop = self.last_stop = await self._follow_up(text, res.get("stopReason"))
        secs = round(time.monotonic() - t0, 1)
        memory.log(self.meta["dir"], f"[{self.id}] turn ended: {stop} in {secs}s")
        try:
            memory.write_turn_state(self.meta["dir"], self.meta.get("goal", text), stop, self.reply,
                                    self.turn_files, getattr(self, "plan", []), since=wall0)
        except OSError as e:
            log.info("state: could not write: %s", e)
        await self.emit("turn_end", {"stopReason": stop, "seconds": secs})

    async def _follow_up(self, text: str, stop):
        """Keep a turn going when it ended on a refused tool call (Qwen Code ends the turn on any refusal),
        and remind the model once about files the user asked for that it didn't write."""
        reminded = False
        for _ in range(3):
            if stop != "end_turn":
                return stop
            deny, self.last_deny = getattr(self, "last_deny", None), None
            if deny:
                note = outputs.blocked_note(*deny)
                await self.emit("notice", {"text": "Told the model why a step was blocked so it can carry on"})
            else:
                missing = [] if reminded else outputs.missing_outputs(text, Path(self.meta["dir"]))
                if not missing:
                    return stop
                reminded, names = True, ", ".join(missing)
                note = outputs.reminder(missing)
                await self.emit("notice", {"text": f"Asked the model to save {names}"})
            memory.log(self.meta["dir"], f"[{self.id}] follow-up: {note[:160]}")
            res = await self.acp.request("session/prompt", {"sessionId": self.acp_sid,
                                                            "prompt": [{"type": "text", "text": note}]})
            stop = res.get("stopReason")
        return stop

    async def end_acp(self, reason: str) -> None:
        if self.acp:
            await self.acp.close()
        if self.acp_sid:
            await self.emit("acp_ended", {"acp_session": self.acp_sid, "reason": reason})
        self.acp, self.acp_sid = None, None


# ---- attachments ------------------------------------------------------------
ATTACH_MAX_FILE = 50 * 1024 * 1024
ATTACH_MAX_REQ = 200 * 1024 * 1024
CONVERT_TIMEOUT = 60
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".tif", ".tiff", ".heic"}
TYPE_LABEL = {".pdf": "PDF", ".docx": "Word document", ".doc": "Word document", ".pptx": "PowerPoint deck",
              ".xlsx": "spreadsheet", ".xls": "spreadsheet", ".csv": "CSV", ".txt": "text", ".md": "Markdown", ".json": "JSON"}


def safe_name(name: str) -> str:
    import re
    from urllib.parse import unquote
    base = re.split(r"[\\/]", unquote(str(name or "")))[-1]
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", stem).strip(" ._-")[:120] or "file"
    ext = re.sub(r"[^A-Za-z0-9]+", "", ext)[:10]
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
            txt.write_text("\n".join(par.text for par in docx.Document(str(p)).paragraphs))
            out["sidecar"] = rel(txt)
            if res.get("path"):
                out["spec"] = rel(res["path"])
        elif ext == ".pptx":
            from .office.deck import deck_import
            res = deck_import(str(p), str(root))
            out["sidecar"] = rel(res["path"])
            out["pages"] = res.get("slides")
        elif ext in (".xlsx", ".xls"):
            # min: first sheet only, via soffice
            soffice = "/opt/homebrew/bin/soffice" if Path("/opt/homebrew/bin/soffice").exists() else "soffice"
            r = subprocess.run([soffice, "--headless", "--convert-to", "csv", "--outdir", str(p.parent), str(p)],
                               capture_output=True, timeout=CONVERT_TIMEOUT)
            made = p.with_suffix(".csv")
            if r.returncode or not made.exists():
                raise RuntimeError("soffice csv conversion failed")
            csv = p.with_name(p.name + ".csv")
            made.replace(csv)
            out["sidecar"] = rel(csv)
            out["note"] = "first sheet only"
    except Exception as e:  # keep the file, report why
        out["note"] = f"no text extracted: {str(e)[:200]}"
    return out


def describe_attachment(rel: str, root: Path) -> str:
    p = root / rel
    kind = attach_type(p.name)
    if kind == "image":
        return f"- {rel} (image; look at it with read_file)"
    bits = [kind]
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


class Daemon:
    def __init__(self, token: str | None = None):
        self.token = token
        self.policy = load_policy()
        self.sessions: dict[str, Session] = {}
        self.waiters: dict[str, asyncio.Future] = {}
        self.sandbox = os.environ.get("LUMA_SANDBOX", "1") != "0"  # srt on by default
        self.started = now()
        self.tools = skills.available_tools()  # verdicts are recomputed against these at start
        self.loops: dict = {}  # id -> loop.Loop
        self.loop_tasks: dict = {}
        self.loop_runner = None  # tests inject a fake; default is loop.SessionRunner(self)
        self.loop_opts: dict = {}  # extra Loop kwargs (tests)

    def load(self) -> None:
        SESSIONS.mkdir(parents=True, exist_ok=True)
        for mp in sorted(SESSIONS.glob("*/meta.json")):
            meta = json.loads(mp.read_text())
            s = Session(self, meta)
            self.sessions[s.id] = s
            if meta.get("status") == "active" and meta.get("acp_sessions"):
                old = meta["acp_sessions"][-1]
                if not old.get("ended"):
                    old["ended"] = now()
                    old["end_reason"] = "daemon restart"
                    meta["restarts"] = meta.get("restarts", 0) + 1
                    meta["resumed_note"] = ("[resumed] The harness restarted; memory above is current. "
                                            f"Last request: {meta.get('last_request', '')[:150]}")
                    s.save()
                    with open(s.events, "a") as f:
                        f.write(json.dumps({"ts": now(), "type": "acp_ended", "acp_session": old["id"],
                                            "reason": "daemon restart; a fresh ACP session starts on next prompt"}) + "\n")
        # parked approvals whose waiter died with the old daemon
        for aid, a in approvals_state().items():
            if a.get("status") == "pending":
                approvals_append({"id": aid, "status": "expired", "resolved": now(), "by": "daemon restart"})

    def create(self, d: str, title: str = "", kind: str = "build", picked: dict | None = None) -> Session:
        kind = mcp_http.kind_of(kind)
        d = os.path.realpath(os.path.expanduser(d))
        os.makedirs(d, exist_ok=True)
        memory.ensure_project(d, title)
        sid = time.strftime("%m%d") + "-" + uuid.uuid4().hex[:6]
        meta = {"id": sid, "dir": d, "title": title, "created": now(), "status": "idle", "turns": 0, "kind": kind}
        (SESSIONS / sid).mkdir(parents=True)
        s = Session(self, meta)
        s.save()
        self.sessions[sid] = s
        ev = {"ts": now(), "type": "kind", "kind": kind, "source": "picker" if picked else "explicit"}
        if picked:
            ev.update({k: picked[k] for k in ("probs", "seconds", "error") if k in picked})
        with open(s.events, "a") as f:
            f.write(json.dumps(ev) + "\n")
        return s

    async def gateway(self, s: Session, params: dict) -> dict:
        tc = params.get("toolCall") or {}
        opts = params.get("options") or []

        def pick(kind: str) -> dict:
            o = next((o for o in opts if o.get("kind") == kind), None) or \
                next((o for o in opts if o.get("kind", "").startswith(kind.split("_")[0])), None)
            return {"outcome": {"outcome": "selected", "optionId": o["optionId"]}} if o else \
                {"outcome": {"outcome": "cancelled"}}

        try:
            d: Decision = decide_tool(s.ctx, tc)
        except Exception as e:
            d = Decision("gray", f"policy error: {e}", json.dumps(tc.get("rawInput"))[:300])
        rec = {"session": s.id, "tool": (tc.get("_meta") or {}).get("toolName"), "action": d.action,
               "policy": d.verdict, "reason": d.reason}
        final, judged = d.verdict, None
        if d.verdict == "gray":
            judged = await judge(d.action, s.last_request, s.meta["dir"], self.policy["judge"])
            rec["judge"] = judged
            final = "allow" if judged["verdict"] == "allow" else "park"
        if final == "park":
            aid = uuid.uuid4().hex[:8]
            approvals_append({"id": aid, "status": "pending", "session": s.id, "created": now(),
                              "action": d.action, "reason": d.reason, "judge": judged})
            notify("Approval needed", f"{s.id}: {d.action[:120]}")
            await s.emit("parked", {"approval": aid, "action": d.action, "reason": d.reason, "judge": judged})
            fut = asyncio.get_running_loop().create_future()
            self.waiters[aid] = fut
            audit({**rec, "final": "park", "approval": aid})
            decision = await fut
            final = "allow" if decision == "approve" else "deny"
            rec["approval"] = aid
            rec["by"] = "user"
        audit({**rec, "final": final})
        await s.emit("permission", {"action": d.action, "policy": d.verdict, "reason": d.reason,
                                    "judge": judged, "final": final})
        memory.log(s.meta["dir"], f"[{s.id}] permission {final}: {d.action[:160]} ({d.reason[:80]})")
        if final == "deny":
            s.last_deny = (d.action, "you declined it" if rec.get("by") == "user" else d.reason)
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
        return {"id": aid, "status": status}

    # ---- HTTP ----------------------------------------------------------------
    # -- loops
    def loop_index_path(self) -> Path:
        return DATA / "loops.json"

    def _loop_index(self) -> dict:
        p = self.loop_index_path()
        return json.loads(p.read_text()) if p.exists() else {}

    def start_loop(self, lp) -> None:
        from . import loop as loopmod  # noqa: F401
        self.loops[lp.id] = lp
        idx = self._loop_index()
        idx[lp.id] = lp.root
        try:
            self.loop_index_path().parent.mkdir(parents=True, exist_ok=True)
            self.loop_index_path().write_text(json.dumps(idx, indent=1))
        except OSError:
            log.exception("loop index write failed")
        self.loop_tasks[lp.id] = asyncio.create_task(lp.run())

    def make_loop(self, d: str, **kw):
        from .loop import Loop, SessionRunner, splash_judge
        jcfg = self.policy.get("judge", {})

        async def judge(state):
            return await splash_judge(jcfg["url"], jcfg.get("model", "qwen4-35b-a3b"), state)
        opts = {"judge": judge if jcfg.get("url") else None, **self.loop_opts, **kw}
        return Loop(d, self.loop_runner or SessionRunner(self), **opts)

    async def resume_loops(self) -> None:
        for lid, d in self._loop_index().items():
            sp = Path(d) / ".luma" / "loops" / lid / "state.json"
            try:
                st = json.loads(sp.read_text())
            except (OSError, ValueError):
                continue
            lp = self.make_loop(d, id=lid)
            if st.get("status") not in ("running", "paused", "setup"):
                self.loops[lid] = lp  # finished: listed with its report, not run
                continue
            if time.time() >= st.get("deadline", 0):
                lp.state["status"] = "stopped"
                lp.state["error"] = "past deadline at daemon restart"
                lp.save()
                lp.report()
                self.loops[lid] = lp
            else:
                self.start_loop(lp)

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
                    "status": ("busy" if s.busy else ("active" if s.acp and s.acp.alive else
                                                       ("ended" if m.get("status") == "ended" else
                                                        # acp set but dead = exited without end_acp; or the last turn failed
                                                        "error" if (s.acp and not s.acp.alive) or m.get("error") else "idle"))),
                    "error": m.get("error") or ("agent process exited" if s.acp and not s.acp.alive else None),
                    "goal": m.get("goal", ""),
                    "turns": m.get("turns", 0), "restarts": m.get("restarts", 0),
                    "acp_sessions": len(m.get("acp_sessions", [])), "kind": m.get("kind", "")}

        @r.get("/status")
        async def status(req):
            return web.json_response({"ok": True, "pid": os.getpid(), "started": self.started,
                                      "sessions": len(self.sessions), "sandbox": self.sandbox and SRT.exists(),
                                      "home": str(Path.home()), "model": await self.model_status()})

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
            return web.json_response([summary(s) for s in self.sessions.values()])

        @r.post("/sessions")
        async def new_s(req):
            b = await req.json()
            picked = None
            named = [n for n in crafts.named_skills(b.get("request") or "") if skills.BUILTIN_KINDS.get(n)]
            if not b.get("kind") and named:
                b["kind"] = skills.BUILTIN_KINDS[named[0]][0]
            if not b.get("kind") and (b.get("request") or b.get("title")):
                picked = await kinds.pick(b.get("request") or b.get("title"), self.policy["judge"])
            try:
                s = self.create(b["dir"], b.get("title", ""), b.get("kind") or (picked or {}).get("kind") or "build", picked)
            except ValueError as e:
                return web.json_response({"error": str(e)}, status=400)
            return web.json_response(summary(s), status=201)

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
            argv = ["open", "-R", str(p)] if b.get("reveal") else ["open", str(p)]
            r = await asyncio.to_thread(subprocess.run, argv, check=False, capture_output=True)
            return web.json_response({"ok": r.returncode == 0})

        @r.post("/sessions/{sid}/prompt")
        async def prompt(req):
            s = sess(req)
            b = await req.json()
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
            q = await (s.submit(b["text"], clean) if clean else s.submit(b["text"]))
            return web.json_response({"queued": q}, status=202)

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
                        if size > ATTACH_MAX_FILE or total > ATTACH_MAX_REQ:
                            too_big = True
                            break
                        f.write(chunk)
                written.append(dest)
                if too_big:
                    for w in written:
                        w.unlink(missing_ok=True)
                    cap = "50 MB per file" if size > ATTACH_MAX_FILE else "200 MB per upload"
                    return web.json_response({"error": f"{part.filename} is too large ({cap})"}, status=413)
                out.append((dest, size))
            res = []
            for dest, size in out:
                item = {"name": dest.name, "path": str(dest.relative_to(root)), "size": size, "type": attach_type(dest.name)}
                item.update(await asyncio.to_thread(make_sidecar, dest, root))
                res.append(item)
            return web.json_response(res)

        @r.get("/sessions/{sid}/events")
        async def events(req):
            s = sess(req)
            since = int(req.query.get("since", 0))
            lines = s.events.read_text().splitlines() if s.events.exists() else []
            return web.json_response({"next": len(lines), "events": [json.loads(l) for l in lines[since:]]})

        @r.get("/sessions/{sid}/stream")
        async def stream(req):
            s = sess(req)
            ws = web.WebSocketResponse(heartbeat=30, protocols=("luma",))
            await ws.prepare(req)
            since = int(req.query.get("since", 0))
            if s.events.exists():
                for l in s.events.read_text().splitlines()[since:]:
                    await ws.send_str(l)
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
            s = sess(req)
            if s.acp and s.acp.alive and s.acp_sid:
                await s.acp.notify("session/cancel", {"sessionId": s.acp_sid})
                return web.json_response({"cancelled": True})
            return web.json_response({"cancelled": False})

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
            if name not in ("index.html", "app.css", "app.js"):
                raise web.HTTPNotFound(text="not found")
            return ui_file(UI_DIR / name)

        @r.post("/sessions/{sid}/end")
        async def end(req):
            s = sess(req)
            await s.end_acp("ended by user")
            s.meta["status"] = "ended"
            s.save()
            return web.json_response(summary(s))

        @r.post("/shutdown")
        async def shutdown(req):
            asyncio.get_running_loop().call_later(0.2, lambda: os.kill(os.getpid(), signal.SIGTERM))
            return web.json_response({"ok": True})

        def skill_list():
            reg = skills.load_registry()
            found = {s.name: s for s in skills.discover(available=self.tools)}
            out = []
            for name in sorted(set(found) | set(reg)):
                s, e = found.get(name), reg.get(name, {})
                req = s.required if s else []
                out.append({"name": name, "source": s.source if s else e.get("source"),
                            "description": s.description if s else e.get("description", ""),
                            "verdict": s.verdict if s else "unknown", "missing": s.missing if s else [],
                            "kinds": e.get("kinds", []), "installed": name in reg,
                            "enabled": name in reg and bool(e.get("kinds")),
                            "allowed_kinds": [k for k in mcp_http.KINDS if not skills.kind_refusal(req, k, self.tools)],
                            "update_available": bool(s and e and e.get("source_hash") != s.hash),
                            "refused": {k: skills.kind_refusal(req, k, self.tools) for k in mcp_http.KINDS
                                        if skills.kind_refusal(req, k, self.tools)},
                            "desc_tokens": s.desc_tokens if s else None, "body_tokens": s.body_tokens if s else None})
            return out, found

        @r.get("/skills")
        async def skills_ls(req):
            return web.json_response(skill_list()[0])

        @r.post("/skills/{name}/{action}")
        async def skills_act(req):
            name, action = req.match_info["name"], req.match_info["action"]
            found = {s.name: s for s in skills.discover(available=self.tools)}
            try:
                if action == "kinds":
                    b = await req.json()
                    return web.json_response({"name": name, "kinds": skills.set_kinds(name, list(b.get("kinds") or []), available=self.tools)})
                if action == "remove":
                    t = skills.remove(name)
                    return web.json_response({"name": name, "trash": str(t) if t else None})
                if action not in ("install", "update"):
                    raise web.HTTPNotFound(text=f"unknown action {action}")
                if name not in found:
                    raise ValueError(f"no skill named {name}")
                sk = found[name]
                if action == "install":
                    return web.json_response({"name": name, "path": str(skills.install(sk, available=self.tools))})
                return web.json_response({"name": name, "updated": skills.update(sk, available=self.tools)})
            except ValueError as e:
                return web.json_response({"error": str(e)}, status=400)

        @r.get("/settings")
        async def settings_get(req):
            return web.json_response({"voice_skill": crafts.load_settings().get("voice_skill")})

        @r.post("/settings")
        async def settings_set(req):
            try:
                b = await req.json()
            except ValueError:
                b = None
            if not isinstance(b, dict):
                return web.json_response({"error": "body must be a JSON object"}, status=400)
            unknown = set(b) - {"voice_skill"}
            if unknown:
                return web.json_response({"error": f"unknown keys: {', '.join(sorted(unknown))}"}, status=400)
            cur = crafts.load_settings()
            if "voice_skill" in b:
                v = b["voice_skill"]
                if v is not None and not isinstance(v, str):
                    return web.json_response({"error": "voice_skill must be a string or null"}, status=400)
                cur["voice_skill"] = v or None
            crafts.save_settings(cur)
            return web.json_response({"voice_skill": cur.get("voice_skill")})

        @r.post("/loops")
        async def loop_new(req):
            b = await req.json()
            try:
                hours = float(b.get("hours", 1))
                if not b.get("dir") or not b.get("goal") or not (0.1 <= hours <= 12):
                    raise ValueError("need dir, goal and hours in 0.1-12")
                d = os.path.realpath(os.path.expanduser(b["dir"]))
                if not os.path.isdir(d):
                    raise ValueError("dir does not exist")
            except (ValueError, TypeError) as e:
                return web.json_response({"error": str(e)}, status=400)
            busy = [l for l in self.loops.values() if l.root == d and l.state["status"] in ("setup", "running", "paused")]
            if busy:
                return web.json_response({"error": f"loop {busy[0].id} already active here"}, status=409)
            lp = self.make_loop(d, goal=b["goal"], hours=hours, kind=mcp_http.kind_of(b.get("kind") or "build"),
                                check=b.get("check"), main=b.get("main"))
            self.start_loop(lp)
            return web.json_response({"id": lp.id}, status=201)

        @r.get("/loops")
        async def loop_list(req):
            return web.json_response([l.summary() for l in self.loops.values()])

        def the_loop(req):
            lp = self.loops.get(req.match_info["lid"])
            if not lp:
                raise web.HTTPNotFound(text="no such loop")
            return lp

        @r.get("/loops/{lid}")
        async def loop_get(req):
            from .loop import dumps_strict
            return web.json_response(the_loop(req).detail(), dumps=dumps_strict)

        @r.post("/loops/{lid}/stop")
        async def loop_stop(req):
            lp = the_loop(req)
            lp.stop()
            return web.json_response({"stopping": True, "status": lp.state["status"]})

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
        app.add_routes(r)
        app.on_shutdown.append(self._on_shutdown)
        return app

    def with_gateway(self, app: web.Application) -> web.Application:
        """Run the model gateway (7789) alongside the control app."""
        self.gw = Gateway(self)

        async def gw_start(_):
            await self.gw.start()
            try:
                self.webproxy = await webproxy.start()
            except OSError as e:
                self.webproxy = None
                log.warning("web proxy not started: %s", e)
            try:
                await self.resume_loops()
            except Exception:
                log.exception("loop resume failed")

        async def gw_stop(_):
            await self.gw.stop()
            if getattr(self, "webproxy", None):
                self.webproxy.close()
        app.on_startup.append(gw_start)
        app.on_cleanup.append(gw_stop)
        return app

    def schedule_standby(self, after: float | None = None) -> None:
        """Once no session is working and no loop is running, ask the model server to hand back the model's
        memory (Splash keeps serving and reloads on the next request), so it idles at standby size."""
        if getattr(self, "_standby", None):
            self._standby.cancel()
        self._standby = asyncio.get_running_loop().create_task(self._standby_after(STANDBY_AFTER if after is None else after))

    def _all_idle(self) -> bool:
        if any(getattr(s, "busy", False) for s in self.sessions.values()):
            return False
        return not any(l.state.get("status") in ("setup", "running") for l in getattr(self, "loops", {}).values())

    async def _standby_after(self, delay: float, tries: int = 180) -> None:
        await asyncio.sleep(delay)
        gw = getattr(self, "gw", None)
        if not (gw and gw.upstream):
            return
        # Splash answers 409 while any request is still running (a cancelled one winding down, a background call),
        # so try again each second for up to 3 minutes, unless a task starts meanwhile.
        for _ in range(tries):
            if not self._all_idle():
                return
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as c:
                    async with c.post(gw.upstream + "/memory/release") as r:
                        log.info("standby: model memory release -> %s", r.status)
                        if r.status != 409:
                            return
            except Exception as e:
                log.info("standby: release failed: %s", e)
                return
            await asyncio.sleep(1)

    async def model_status(self) -> dict:
        """Upstream model server: reachable, models served, and whether a call is backing off now."""
        gw = getattr(self, "gw", None)
        up = gw.upstream if gw else None
        out = {"upstream": up, "reachable": None, "models": [],
               "waiting": time.monotonic() < getattr(self, "model_wait_until", 0)}
        if not up:
            return out
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1.5)) as c:
                async with c.get(up + "/models") as r:
                    out["reachable"] = r.status < 500
                    if r.status == 200:
                        out["models"] = [m.get("id") for m in (await r.json()).get("data", [])][:10]
        except Exception:
            out["reachable"] = False
        return out

    async def close_streams(self) -> None:
        """Tell every open browser stream we are going away, so shutdown does not wait on them."""
        wss = [ws for s in self.sessions.values() for ws in list(s.subscribers)]
        for s in self.sessions.values():
            s.subscribers.clear()
        if wss:
            await asyncio.gather(*(ws.close(code=WSCloseCode.GOING_AWAY, message=b"daemon stopping") for ws in wss),
                                 return_exceptions=True)

    async def _on_shutdown(self, app) -> None:
        for s in list(self.sessions.values()):
            if getattr(s, "busy", False):
                try:
                    secs = round(time.monotonic() - (getattr(s, "turn_t0", None) or time.monotonic()), 1)
                    s.meta["error"] = "interrupted by daemon restart"
                    s.save()
                    await s.emit("turn_end", {"stopReason": "interrupted", "seconds": secs})
                except Exception:
                    log.exception("interrupt notice failed")
        await self.close_streams()
        workers = [s.worker for s in self.sessions.values() if getattr(s, "worker", None) and not s.worker.done()]
        for w in workers:
            w.cancel()
        if workers:
            await asyncio.gather(*workers, return_exceptions=True)
        closes = [s.acp.close() for s in self.sessions.values() if s.acp]
        if closes:
            await asyncio.gather(*closes, return_exceptions=True)  # keep status active so the next start re-injects and resumes


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    DATA.mkdir(parents=True, exist_ok=True)
    from .config import ensure_profile
    ensure_profile()
    d = Daemon()
    d.load()
    try:
        skills.ensure_builtins(available=d.tools)
    except Exception:
        logging.exception("builtin skill install failed")
    pidf = DATA / "lumad.pid"
    pidf.write_text(str(os.getpid()))
    try:
        web.run_app(d.with_gateway(d.app()), host=HOST, port=PORT, shutdown_timeout=3.0, print=lambda *_: log.info("lumad listening on %s:%s", HOST, PORT))
    finally:
        try:
            if pidf.read_text().strip() == str(os.getpid()):
                pidf.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    main()
