"""Model gateway on 127.0.0.1:7789: per-session proxy to Splash with focus card and telemetry.

Qwen Code's baseUrl is http://127.0.0.1:7789/s/<sid>/v1. Agent-loop calls (those with `tools`)
get the focus card as a user message near the end, and it stays there in later calls (place_cards);
tool-less utility calls pass untouched.
Every streamed delta goes through Gateway.on_delta, the hook where 2b's guards will sit.
"""
from __future__ import annotations

import asyncio
import contextlib
import copy
import hashlib
import heapq
import itertools
import json
import mimetypes
import os
from pathlib import Path
import logging
import re
import secrets
import time
import zlib
from collections import OrderedDict

import aiohttp
from aiohttp import web

from . import cloud, models
from .config import CONTEXT_FILE, PORT
from .focus import _clip, est_tokens
from .memory import CHAT_MARK

log = logging.getLogger("lumad.gateway")

GW_HOST, GW_PORT = "127.0.0.1", int(os.environ.get("LUMA_GW_PORT", "7789"))
CARD_HEAD = "[Harness reminder, not a new request]"
CARD_MAX = 180
CARD_EVERY = 4000  # repeat an unchanged card once this many tokens have come after it
RULES = ["No em dashes in prose.", "Stay inside the project folder; verify with a tool before saying done."]

FORWARD, HOLD, ABORT = "forward", "hold", "abort"

# 2a-ii: two concurrent 200-token generations took 4.28 s vs 4.25 s serial (2026-12-09), so one in flight.
GATE_SLOTS = 1
# A chat that called its model this recently still counts as using it, so two chats on different models take turns
# by task, not by call (each change of model costs a load).
MODEL_HOLD = 60
# A goal or loop waits while another chat called the model, or got a message, this recently. Otherwise it would slip in
# each time that chat's agent runs a tool, and you'd wait between every step. A chat left on an approval stops counting.
YIELD_FOR = 20
MAX_CUTS = 2  # how often one call of a goal or loop may be put off for you
BACKOFF = [2, 4, 8, 16]
BACKOFF_CAP, BACKOFF_TOTAL = 30, 600
CLOUD_TOTAL = 120  # a cloud service that still refuses after 2 minutes won't change its mind soon
RETRY_STATUS = {502, 503}
# Calls in a row that brought nothing new: tell the model, then end the turn. On a real loop, Unbound made the same call
# again 10 times out of 10 when left alone and 0 out of 10 once told (2026-12-13).
REPEAT_NUDGE, REPEAT_STOP = 4, 10
REPEAT_MSG = ("[Harness] You are going round in circles. You already made {calls}, and got the same result each time. "
              "The result is above. Do not make {it} again. Decide now: take the next step of the task with what you "
              "have, or if something is still missing, leave it out and tell the user.")
REPEAT_STOPPED = ("Stopped: the agent kept repeating the same steps and got nothing new. What it found is still in this "
                  "chat, so you can ask it to finish from that.")
LOOP_MSG = ("[Harness] Your reply started repeating itself. Stop deliberating, pick the most "
            "promising option and act.")
EMPTY_MSG = "[Harness] You ended without an answer or a tool call. Continue the task."
TEXT_TOOL_MSG = "[Harness] Call tools through the tool interface, not as text."
MAX_TRIPS, HOLD_CHARS = 2, 300
_TEXT_TOOL = re.compile(r'<tool_call>|\{\s*"name"\s*:[^{}]*?"arguments"', re.S)


def looping(text: str) -> bool:
    """Stream guard test: a 64-char window seen 4+ times in the last 6,000 chars (sampled every
    32), or zlib ratio of the last 4,000 chars under 0.15."""
    tail = text[-6000:]
    seen: dict[str, int] = {}
    for i in range(0, len(tail) - 63, 32):
        w = tail[i:i + 64]
        seen[w] = seen.get(w, 0) + 1
        if seen[w] >= 4:
            return True
    last = text[-4000:].encode()
    return len(last) >= 1000 and len(zlib.compress(last)) / len(last) < 0.15


def backoff_delays(limit: float = BACKOFF_TOTAL):
    """2, 4, 8, 16, then 30 s until 10 min of waiting."""
    total, i = 0, 0
    while True:
        d = BACKOFF[i] if i < len(BACKOFF) else BACKOFF_CAP
        if total + d > limit:
            return
        total += d
        i += 1
        yield d


class Gate:
    """Upstream slots; lower priority number first (0 interactive, 1 background), FIFO within."""

    def __init__(self, slots: int = GATE_SLOTS):
        self.slots, self.busy = slots, 0
        self.q: list = []
        self.seq = itertools.count()
        self.cut: asyncio.Event | None = None  # set it to ask the background call that's running to step aside

    async def acquire(self, prio: int = 0) -> None:
        """Wait for a free slot; a prio-0 waiter also cuts the background call that's running, if one is waiting."""
        if self.busy < self.slots and not self.q:
            self.busy += 1
            return
        if prio == 0 and self.cut:
            self.cut.set()
        fut = asyncio.get_running_loop().create_future()
        heapq.heappush(self.q, (prio, next(self.seq), fut))
        try:
            await fut
        except asyncio.CancelledError:
            if fut.done() and not fut.cancelled():
                self.release()
            else:
                self.q = [e for e in self.q if e[2] is not fut]
                heapq.heapify(self.q)
            raise

    def release(self) -> None:
        """Hand this slot to the next waiter, or one fewer call is running when nobody waits."""
        while self.q:
            _, _, fut = heapq.heappop(self.q)
            if not fut.done():
                fut.set_result(None)  # slot handed over; busy unchanged
                return
        self.busy -= 1


class Cut(Exception):
    """The user needs the model now, so this background call starts again later."""


class Seat:
    """One call's place at the model. A goal or loop waits for the chats you're using, and gives its place up for them
    as long as it has only been thinking: nothing it wrote is lost, and the call runs again from the same prompt."""

    def __init__(self, gw: "Gateway", s, m: dict):
        self.gw, self.s, self.m = gw, s, m
        self.held, self.cuts, self.cut = False, 0, asyncio.Event()
        from . import pursue
        self.prio = 1 if pursue.live(s) or s.meta.get("self") or s.meta.get("parent") else 0

    async def take(self) -> None:
        """Hold a slot with this session's model loaded; a background seat first waits for chats in use."""
        if self.prio:
            await self.gw.let_others(self.s)
        await self.gw._take_slot(self.s, self.m, self.prio)
        self.held = True
        self.cut.clear()
        self.gw.gate.cut = self.cut if self.prio and self.cuts < MAX_CUTS else None
        if self.gw.gate.cut and any(e[0] == 0 and not e[2].done() for e in self.gw.gate.q):
            self.cut.set()  # it was already waiting while the model loaded

    def give(self) -> None:
        """Give the held slot back at once; the call may run again from the same prompt."""
        if self.held:
            self.held = False
            if self.gw.gate.cut is self.cut:
                self.gw.gate.cut = None
            self.gw.gate.release()

    async def again(self) -> None:
        """Re-take the slot after a cut, counting it so repeated cuts stop after MAX_CUTS."""
        self.cuts += 1
        self.give()
        await self.take()

    async def unless_cut(self, work):
        """Wait for work, or drop it and raise Cut when the user needs the model."""
        if self.gw.gate.cut is not self.cut:
            return await work
        t, c = asyncio.ensure_future(work), asyncio.ensure_future(self.cut.wait())
        try:
            await asyncio.wait({t, c}, return_when=asyncio.FIRST_COMPLETED)
            if t.done():
                return t.result()
            raise Cut
        finally:
            c.cancel()
            if not t.done():
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t


def build_card(goal: str, now: str = "", latest: str = "", rules: list[str] | None = None) -> str:
    """The reminder at the end of every model call. No call count and no context size: the model reads any number
    here as a cap and cuts the work to fit it (it stopped at 75K of 131K, session 1212-50f259, 2026-12-12)."""
    rules = (rules or RULES)[:3]
    glen, llen, nlen = (110, 260, 100) if latest else (220, 0, 100)
    while True:
        card = "\n".join([CARD_HEAD, f"Goal: {_clip(goal, glen) or 'the user request'}",
                          *([f"Latest from the user, which wins where the two differ: {_clip(latest, llen)}"] if latest else []),
                          *([f"Now: {_clip(now, nlen)}"] if now else []),
                          "Rules: " + " ".join(rules)])
        if est_tokens(card) < CARD_MAX or (glen <= 30 and llen <= 60):
            return card
        glen, llen, nlen = max(30, glen - 20), max(60, llen - 20), max(30, nlen - 10)


_GO_AHEAD = re.compile(r"(?:(?:yes|yeah|yep|ok|okay|sure|please|pls|go ahead|go on|go|continue|carry on|keep going|proceed|"
                       r"do it|do that|next|great|good|perfect|thanks|thank you|now|and|then|with it|with that)\b[\s,.!]*)+", re.I)


def go_ahead(text: str) -> bool:
    """A message that only says yes ("ok, go ahead"), so the request before it still stands."""
    return not text.strip() or bool(_GO_AHEAD.fullmatch(text.strip()))


_CONTEXT_PATH = re.compile(r"^(--- (?:End of )?Context from: ).*/([^/\n]+ ---)$", re.M)
_CHAT_PART = re.compile(re.escape(CHAT_MARK) + r"\n(.*?)(?=^--- End of Context from: " + re.escape(CONTEXT_FILE) + r" ---$)", re.S | re.M)


def shared_first(msgs: list) -> list:
    """Make the system message the same for every chat of a kind, so a new chat's first call resumes from the last
    chat's cache instead of reading about 4,000 tokens again: drop the session's folder from Qwen Code's file headers,
    and move this chat's own part (memory.build_context) into a message right after it."""
    if not msgs or msgs[0].get("role") != "system" or not isinstance(msgs[0].get("content"), str):
        return msgs
    text = _CONTEXT_PATH.sub(r"\1\2", msgs[0]["content"])
    own = _CHAT_PART.search(text)
    if not own:
        return [{**msgs[0], "content": text}] + msgs[1:]
    return [{**msgs[0], "content": text[:own.start()] + text[own.end():]},
            {"role": "user", "content": "[Harness context for this chat, not a request]\n" + own[1].strip()}] + msgs[1:]


_TOOK = re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s|secs?|seconds?)\b")  # the same test run rarely takes the same time twice
_WAITS = re.compile(r"\b(?:sleep|wait)\b")


class Repeats:
    """Spots an agent going round in circles: tool calls it already made this turn, with the same result each time.
    One call or result that is new sets the count back to 0, so editing and testing again, or watching a log that
    moves, never counts. Found on 2026-12-13: one chat ran the same three searches 22 times (1213-654c28)."""

    def __init__(self):
        self.seen: set[str] = set()
        self.count = self.at = self.size = 0
        self.streak: list[str] = []  # the calls being repeated, for the message
        self.told = ""

    def note(self, msgs: list) -> int:
        """Take in the newest calls of this request; returns how many in a row brought nothing new."""
        if len(msgs) < self.size:  # the history was summarised, so reading something again is fair
            self.__init__()
        self.size = len(msgs)
        i = next((i for i in range(len(msgs) - 1, -1, -1) if msgs[i].get("role") == "assistant"), 0)
        if i <= self.at:  # nothing yet, or the same request sent again
            return self.count
        self.at = i
        results = {m.get("tool_call_id"): m.get("content") for m in msgs[i + 1:] if m.get("role") == "tool"}
        for c in msgs[i].get("tool_calls") or []:
            f = c.get("function") or {}
            args = f.get("arguments") or ""
            if c.get("id") not in results or _WAITS.search(str(args)):
                continue
            with contextlib.suppress(TypeError, ValueError):
                args = json.dumps(json.loads(args), sort_keys=True)
            got = _TOOK.sub("", json.dumps(results[c["id"]], sort_keys=True))
            key = hashlib.sha1(f"{f.get('name')}\0{args}\0{got}".encode("utf-8", "surrogatepass")).hexdigest()
            if key not in self.seen:
                self.seen.add(key)
                self.count, self.streak, self.told = 0, [], ""
                continue
            self.count += 1
            what = f"{str(f.get('name')).removeprefix('mcp__luma__')} {_clip(str(args), 120)}"
            if what not in self.streak:
                self.streak.append(what)
        return self.count

    def message(self) -> str:
        """What to tell the model. The words stay the same for the whole streak, so it's placed once (place_cards)."""
        if not self.told:
            n = len(self.streak)
            self.told = REPEAT_MSG.format(calls=("this call: " if n == 1 else "these calls: ") + "; ".join(self.streak[:4]),
                                          it="it" if n == 1 else "them")
        return self.told


def fold(nudge: str | None, hint: str | None) -> str | None:
    """One reminder for this call: why the last command failed, then the repeat nudge if that is also due."""
    return "\n".join(x for x in (hint, nudge) if x) or None


def place_cards(msgs: list, cards: list, card: str | None) -> list:
    """Put each reminder back where an earlier call first had it, and add this one at the end if it's news or the last
    one is far back. The prompt then only ever grows at its end, so the server's prompt cache resumes from the last
    call. It used to be taken away and written again on each call, and the server, which can resume only at the points
    it saved (the end of a prompt or a reply), read up to 2,700 tokens again every time (2026-12-13).
    `cards` is the chat's own list of (messages before it, hash of those, text); changed here. With no card, only the
    earlier ones are put back."""
    h, marks, size = hashlib.sha1(), [hashlib.sha1().hexdigest()], [0]
    for m in msgs:
        raw = json.dumps(m, sort_keys=True, ensure_ascii=False)
        h.update(raw.encode("utf-8", "surrogatepass"))
        marks.append(h.hexdigest())
        size.append(size[-1] + est_tokens(raw))
    # Where the history was rewritten (summarised, or a message edited), the reminders after that point go with it.
    cards[:] = [c for c in cards if c[0] < len(marks) and marks[c[0]] == c[1]]
    last = cards[-1] if cards else None
    if card and (not last or (last[0] != len(msgs) and (last[2] != card or size[-1] - size[last[0]] > CARD_EVERY))):
        cards.append((len(msgs), marks[-1], card))
    out, at = [], 0
    for n, _, text in cards:
        out += msgs[at:n] + [{"role": "user", "content": text}]
        at = n
    return out + msgs[at:]


def prepare_request(body: dict, card: str | None, effort: str | None = None, cards: list | None = None) -> dict:
    """Return a new request dict; never mutates `body` or its messages list. `cards` remembers where the chat's
    reminders are (place_cards)."""
    out = dict(body)
    if not body.get("tools"):
        return out
    if card:
        out["messages"] = place_cards(shared_first(list(body.get("messages") or [])), [] if cards is None else cards, card)
    out["parallel_tool_calls"] = False
    if out.get("stream"):
        so = dict(body.get("stream_options") or {})
        so["include_usage"] = True
        out["stream_options"] = so
    if effort and "reasoning_effort" not in body:
        out["reasoning_effort"] = effort
    return out


class CallStats:
    def __init__(self):
        self.t0 = time.monotonic()
        self.t_first: float | None = None
        self.usage: dict = {}

    def feed(self, obj: dict) -> None:
        """Note one streamed chunk: the latest usage, and the time of the first byte that wasn't thinking."""
        if obj.get("usage"):
            self.usage = obj["usage"]
        for ch in obj.get("choices") or []:
            d = ch.get("delta") or ch.get("message") or {}
            if self.t_first is None and (d.get("content") or d.get("reasoning_content") or d.get("tool_calls")):
                self.t_first = time.monotonic()

    def result(self, focus_tokens: int = 0, retries: int = 0) -> dict:
        """The stats dict emitted as the model_call event: tokens, ttft, decode speed, total time."""
        end = time.monotonic()
        u = self.usage
        comp = u.get("completion_tokens", 0) or 0
        ttft = (self.t_first or end) - self.t0
        dec = end - (self.t_first or end)
        return {"prompt_tokens": u.get("prompt_tokens", 0) or 0,
                "cached_tokens": (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0,
                "completion_tokens": comp,
                "reasoning_tokens": (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0) or 0,
                "ttft_s": round(ttft, 2), "decode_tok_s": round(comp / dec, 1) if dec > 0 else 0.0,
                "total_s": round(end - self.t0, 2), "retries": retries, "focus_tokens": focus_tokens}


def parse_sse(lines) -> CallStats:
    """Feed SSE lines (str) into a CallStats; used by tests on recorded streams."""
    st = CallStats()
    for ln in lines:
        ln = ln.strip()
        if ln.startswith("data:") and ln[5:].strip() != "[DONE]":
            try:
                st.feed(json.loads(ln[5:]))
            except ValueError:
                pass
    return st


class Gateway:
    def __init__(self, daemon, upstream: str | None = None):
        self.d = daemon
        self.upstream = upstream  # tests: one fixed server, whatever the model
        self.http: aiohttp.ClientSession | None = None
        self.runner: web.AppRunner | None = None
        self.site: web.TCPSite | None = None
        self.gate = Gate()
        self.sleep = asyncio.sleep

    def on_delta(self, sess, obj: dict, state: dict) -> str:
        """Sees each parsed delta before it is forwarded: stream guard, empty stop, text tool call.
        On ABORT, state["retry"] holds the user message for the next attempt."""
        req = state["req"]
        act = HOLD if state.get("holding") else FORWARD
        for ch in obj.get("choices") or []:
            d = ch.get("delta") or {}
            if d.get("tool_calls"):
                state["tool"] = True
                state["holding"] = False
                act = FORWARD
            for key in ("reasoning_content", "content"):
                t = d.get(key)
                if not t:
                    continue
                buf = state.setdefault(key, "") + t
                state[key] = buf
                mark = state.get(key + "_chk", 0)
                if len(buf) - mark >= 1000:
                    state[key + "_chk"] = len(buf)
                    if looping(buf) and req["trips"] < MAX_TRIPS:
                        req["trips"] += 1
                        state["retry"], state["why"] = LOOP_MSG, "stream_guard"
                        return ABORT
                    if looping(buf):
                        state["why"] = "stream_guard_limit"
                        return ABORT
            c = state.get("content", "")
            if c and req["tools"] and not state.get("hold_started") and not state.get("tool"):
                state["hold_started"] = state["holding"] = True
            if state.get("holding") and not state.get("tool"):
                if _TEXT_TOOL.search(c[:HOLD_CHARS]):
                    state["text_tool"] = True
                elif len(c) >= HOLD_CHARS:
                    state["holding"] = False
                    act = FORWARD
            fr = ch.get("finish_reason")
            if fr:
                if state.get("text_tool") and not state.get("tool") and not req["text"]:
                    req["text"] = True
                    state["retry"], state["why"] = TEXT_TOOL_MSG, "text_tool_call"
                    return ABORT
                if (fr == "stop" and req["tools"] and not c.strip() and not state.get("tool")
                        and not req["empty"]):
                    req["empty"] = True
                    state["retry"], state["why"] = EMPTY_MSG, "empty_stop"
                    return ABORT
                state["holding"] = False
        return HOLD if state.get("holding") else FORWARD

    async def mcp_web(self, req):
        """MCP over the web tool set: the same as mcp, handled with web_tools=True."""
        return await self.mcp(req, web_tools=True)

    async def mcp(self, req, web_tools: bool = False):
        """Answer one JSON-RPC batch for the session: 202 when nothing to reply, 400 on a bad body."""
        from . import mcp_http
        s = self._sess(req)
        await s.copied()
        handle = mcp_http.handle_web if web_tools else mcp_http.handle
        try:
            msg = await req.json()
        except Exception:
            return web.json_response({"jsonrpc": "2.0", "id": None,
                                      "error": {"code": -32700, "message": "parse error"}}, status=400)
        if isinstance(msg, list):
            out = [r for r in [await handle(s, m) for m in msg if isinstance(m, dict)] if r]
            return web.json_response(out) if out else web.Response(status=202)
        if not isinstance(msg, dict):
            return web.json_response({"jsonrpc": "2.0", "id": None,
                                      "error": {"code": -32600, "message": "invalid request"}}, status=400)
        r = await handle(s, msg)
        return web.json_response(r) if r else web.Response(status=202)

    async def mcp_get(self, req):
        """405 with Allow: POST, because MCP calls are POST only; the session is checked so bad ids still 404."""
        self._sess(req)
        return web.Response(status=405, headers={"Allow": "POST"})

    def _sess(self, req):
        sid, _, key = req.match_info["sid"].partition(".")
        s = self.d.sessions.get(sid)
        if not s:
            raise web.HTTPNotFound(text="no such session")
        if (want := getattr(s, "tool_key", None)) and not secrets.compare_digest(key, want):
            raise web.HTTPForbidden(text="this address belongs to the chat's agent")
        return s

    PREVIEW_CSP = ("default-src 'self' 'unsafe-inline' data: blob:; connect-src 'none'; "
                   f"frame-ancestors http://127.0.0.1:{PORT} http://localhost:{PORT}")

    # The pane shows a page without an origin, so the page can't reach LumaCode. A browser then refuses it storage, and
    # touching localStorage would end its script: it gets one that lasts as long as the pane shows the page.
    PANE = (b"<script>(()=>{for(const k of['localStorage','sessionStorage'])try{window[k]}catch{const m=new Map(),s={getItem:i=>m.get(i+'')??null,"
            b"setItem(i,v){m.set(i+'',v+'')},removeItem(i){m.delete(i+'')},clear(){m.clear()},key:i=>[...m.keys()][i]??null,get length(){return m.size}};"
            b"Object.defineProperty(window,k,{value:new Proxy(s,{get:(t,p)=>p in t?t[p]:m.get(p),set:(t,p,v)=>(m.set(p,v+''),true),"
            b"deleteProperty:(t,p)=>(m.delete(p),true),has:(t,p)=>p in t||m.has(p),ownKeys:()=>[...m.keys()],"
            b"getOwnPropertyDescriptor:(t,p)=>m.has(p)?{value:m.get(p),enumerable:true,configurable:true}:undefined})})}"
            b"try{document.cookie}catch{Object.defineProperty(document,'cookie',{value:'',writable:true})}})()</script>")
    PARTS = {".js", ".mjs", ".css", ".woff", ".woff2", ".ttf", ".otf"}  # what a page without an origin loads only when told it may

    async def preview(self, req):
        """Serve one project file by preview key, so a card can show a page; 404 when missing or outside."""
        key = req.match_info["key"]
        s = next((x for x in self.d.sessions.values() if x.meta.get("preview_key") == key), None) if len(key) == 32 else None
        rel = req.match_info["path"]
        if s and re.fullmatch(r"browser-\d+\.jpg", rel):  # the browser's pictures of pages stay out of the project
            p = Path(s.dir) / rel
        else:
            p = s.project_path(rel) if s and rel and not Path(rel).is_absolute() else None
        if p is None or not p.is_file():
            raise web.HTTPNotFound(text="not found")
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        h = {"Content-Type": ctype, "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
        body = p.read_bytes()
        if ctype == "text/html":
            h["Content-Security-Policy"] = self.PREVIEW_CSP
            top = re.match(rb"\s*(?:<!--.*?-->\s*)*<!doctype[^>]*>", body, re.I | re.S)  # it has to stay first
            at = top.end() if top else 0
            body = body[:at] + self.PANE + body[at:]
        elif p.suffix.lower() in self.PARTS:
            h["Access-Control-Allow-Origin"] = "null"
        return web.Response(body=body, headers=h)

    def _client(self) -> aiohttp.ClientSession:
        if self.http is None or self.http.closed:
            self.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=10))
        return self.http

    def _model(self, s) -> dict:
        m = models.find(s.meta.get("model"))
        return {**m, "url": self.upstream, "load": None} if self.upstream else m

    async def models(self, req):
        """List the session's model, or the upstream server's own list; a cloud model is the only entry."""
        m = self._model(self._sess(req))
        if m.get("cloud"):
            return web.json_response({"object": "list", "data": [{"id": m["id"], "object": "model"}]})
        async with self._client().get(m["url"] + "/models") as r:
            return web.Response(body=await r.read(), status=r.status, content_type="application/json")

    def _others_using(self, s, m: dict) -> str | None:
        """The name of another model that's in the middle of some other chat's work."""
        family = lambda x: x.meta.get("parent") or getattr(x, "id", x)  # an UltraCode chat and its helpers take turns by themselves
        for x in self.d.sessions.values():
            if family(x) != family(s) and getattr(x, "busy", False) and time.monotonic() - getattr(x, "model_used", -1e9) < MODEL_HOLD:
                o = self._model(x)
                if o["id"] != m["id"] and not o.get("cloud"):
                    return models.name(o)
        return next((models.name(models.find(i)) for i, n in models.IN_USE.items() if n and i != m["id"]), None)

    async def let_others(self, s) -> None:
        """Hold a goal, a loop or LumaCode's work on itself back while you're using another chat on this Mac's model."""
        from . import pursue

        def at_work(x) -> bool:
            """True when another chat has been working on this Mac's model lately and isn't a goal or loop."""
            last = max(getattr(x, "model_used", None) or -1e9, getattr(x, "turn_t0", None) or -1e9)
            return (x is not s and getattr(x, "busy", False) and not pursue.live(x) and not x.meta.get("self") and not x.meta.get("parent")
                    and time.monotonic() - last < YIELD_FOR and not self._model(x).get("cloud"))
        while getattr(s, "busy", True) and any(at_work(x) for x in list(self.d.sessions.values())):
            await asyncio.sleep(0.25)

    async def _take_slot(self, s, m: dict, prio: int) -> None:
        """Hold the gate with this chat's model loaded. Changing models waits for other chats to finish with theirs,
        outside the gate, because they need it to finish."""
        told = False
        while True:
            await self.gate.acquire(prio)
            try:
                if not m.get("load") or await models.answers(m):
                    return
                other = self._others_using(s, m)
                if not other:
                    await self._load(s, m)
                    return
            except BaseException:
                self.gate.release()
                raise
            self.gate.release()
            if not told:
                await s.emit("notice", {"text": f"Waiting for another chat to finish with {other}, then loading {models.name(m)}"})
                told = True
            await self.sleep(2)
            if not getattr(s, "busy", True):  # stopped while it waited
                raise web.HTTPServiceUnavailable(text="stopped")

    async def _load(self, s, m: dict) -> None:
        """A failure isn't final: the call then finds no server, and _open tries again."""
        await s.emit("notice", {"text": f"Loading {models.name(m)}"})
        if err := await models.load(m):
            await s.emit("notice", {"text": f"{models.name(m)} didn't load: {err}"})

    async def _open(self, s, out: dict):
        """POST upstream; before the first byte, back off on refusal, 502/503 or timeout.
        Returns the response, or None after 10 minutes."""
        m = self._model(s)
        if m.get("cloud"):
            return await self._open_cloud(s, m, out)
        delays = backoff_delays()
        attempt = 0
        while True:
            err = None
            try:
                if 0 < attempt <= 3 and m.get("load") and not await models.answers(m):  # something else unloaded it
                    await self._load(s, m)
                up = await self._client().post(m["url"] + "/chat/completions", json=out)
                if up.status not in RETRY_STATUS:
                    return up
                err = f"HTTP {up.status}"
                up.release()
            except (aiohttp.ClientConnectionError, asyncio.TimeoutError) as e:
                err = type(e).__name__
            d = next(delays, None)
            if d is None:
                return None
            attempt += 1
            self.d.model_wait_until = time.monotonic() + d + 5
            await s.emit("model_wait", {"attempt": attempt, "wait_s": d, "error": err})
            await self.sleep(d)

    async def _open_cloud(self, s, m: dict, out: dict):
        """The same for a cloud model. A refusal that waiting won't cure is told to the user at once, in plain words."""
        if not hasattr(s, "cloud_kept"):
            s.cloud_kept = {}  # per service: what has to go back with the history (cloud.py)
        kept = s.cloud_kept.setdefault(m["service"], OrderedDict())
        delays, attempt, told = backoff_delays(CLOUD_TOTAL), 0, None
        while True:
            wait = 0.0
            try:
                up = await cloud.post(self._client(), m, out, kept)
                if up.status == 200:
                    return up
                err = cloud.problem(m, up.status, await up.read())
                with contextlib.suppress(TypeError, ValueError):
                    wait = min(60.0, float(up.headers.get("Retry-After") or 0))
                up.release()
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
                err = cloud.CloudError(0, f"Couldn't reach {m['service_name']} ({type(e).__name__}).")
            d = None if err.final else next(delays, None)
            if d is None:
                await s.emit("notice", {"text": str(err)})
                return err
            d, attempt = max(d, wait), attempt + 1
            self.d.model_wait_until = time.monotonic() + d + 5
            if str(err) != told:
                told = str(err)
                await s.emit("notice", {"text": told})
            await s.emit("model_wait", {"attempt": attempt, "wait_s": d, "error": str(err)})
            await self.sleep(d)

    async def _repeating(self, req, s, body: dict):
        """(what to tell the model if it's going round in circles, the response if the turn was ended for it)."""
        s.repeats = getattr(s, "repeats", None) or Repeats()
        before, n = s.repeats.count, s.repeats.note(body.get("messages") or [])
        if n >= REPEAT_STOP and n > before:
            await s.emit("repeat_guard", {"action": "stop", "count": n})
            await s.emit("notice", {"text": REPEAT_STOPPED})
            s.stuck = True
            await s.stop()
            for _ in range(50):  # Qwen Code hangs up once it has seen the cancel; an answer before that would read as an error
                if req.transport is None or req.transport.is_closing():
                    break
                await asyncio.sleep(0.1)
            return None, web.json_response({"error": {"message": REPEAT_STOPPED}}, status=400)
        if n >= REPEAT_NUDGE > before:
            await s.emit("repeat_guard", {"action": "nudge", "count": n})
            await s.emit("notice", {"text": "Told the model it's repeating the same steps"})
        return (s.repeats.message() if n >= REPEAT_NUDGE else None), None

    async def _cloud_chat(self, req, s, m: dict, body: dict, nudge: str | None = None):
        """A chat on a cloud model. No focus card: it changes the history on every call, which makes Claude drop its
        earlier thinking, and these models keep to the task without it. No slot either: those guard this Mac's GPU."""
        out = {k: v for k, v in prepare_request(body, None).items() if k != "reasoning_effort"}
        if "parallel_tool_calls" not in body:
            out.pop("parallel_tool_calls", None)
        if body.get("tools"):  # so a new chat's first call can reuse the service's cache too
            s.nudges = getattr(s, "nudges", [])
            out["messages"] = place_cards(shared_first(list(body.get("messages") or [])), s.nudges, nudge)
        if body.get("tools") and m.get("efforts"):
            out["reasoning_effort"] = models.effort(m, s.meta.get("reasoning_effort"))
        return await self._chat(req, s, out, None)

    async def chat(self, req):
        """Answer /v1/chat/completions: repeat guard, card and sampling, then the call through a Seat."""
        s = self._sess(req)
        body = await req.json()
        card = None
        own, nudge = self._model(s), None
        if body.get("tools") and (only := s.meta.get("tools")):  # an UltraCode helper: every tool described is text to read
            body["tools"] = [t for t in body["tools"] if ((t.get("function") or {}).get("name") or "").rsplit("__", 1)[-1] in only]
        if body.get("tools"):
            nudge, ended = await self._repeating(req, s, body)
            if ended is not None:
                return ended
            hint, s.shell_hint = getattr(s, "shell_hint", None), None  # said once, on the call after the failure
            nudge = fold(nudge, hint)
        if own.get("cloud"):
            if body.get("tools"):
                s.last_tool_names = [(x.get("function") or {}).get("name") for x in body["tools"]]
                s.calls_this_turn = getattr(s, "calls_this_turn", 0) + 1
            return await self._cloud_chat(req, s, own, body, nudge)
        if body.get("tools"):
            s.last_tool_names = [(x.get("function") or {}).get("name") for x in body["tools"]]
            s.calls_this_turn = getattr(s, "calls_this_turn", 0) + 1
            card = s.gateway_card() if hasattr(s, "gateway_card") else None
            if nudge:
                card = f"{card}\n{nudge}" if card else nudge
        m = self._model(s)
        s.cards = getattr(s, "cards", [])
        out = prepare_request(body, card, models.effort(m, s.meta.get("reasoning_effort")) if body.get("tools") else None, s.cards)
        if s.meta.get("model") or models.listed():  # Qwen Code always names its own template's model
            out["model"] = m["id"]
        out = {**(m.get("sampling") or {}), **out}
        seat = Seat(self, s, m)
        await seat.take()
        s.model_used, self.d.model_off = time.monotonic(), False
        try:
            return await self._chat(req, s, out, card, seat)
        finally:
            s.model_used = time.monotonic()
            seat.give()

    async def _open_seated(self, s, out: dict, seat: Seat | None):
        while seat:
            try:
                return await seat.unless_cut(self._open(s, out))
            except Cut:
                await seat.again()
        return await self._open(s, out)

    async def _chat(self, req, s, out: dict, card, seat: Seat | None = None):
        st = CallStats()
        up = await self._open_seated(s, out, seat)
        if up is None:
            await self._record(s, st, card)
            return web.json_response({"error": {"message": "model server unavailable"}}, status=503)
        if isinstance(up, cloud.CloudError):  # 400, so that Qwen Code doesn't start retrying by itself
            await self._record(s, st, card)
            return web.json_response({"error": {"message": str(up)}}, status=400)
        if not out.get("stream") or up.status != 200:
            async with up:
                data = await up.read()
            try:
                st.feed(json.loads(data))
            except ValueError:
                pass
            await self._record(s, st, card)
            return web.Response(body=data, status=up.status, content_type=up.content_type)
        resp = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream",
                                                       "Cache-Control": "no-cache"})
        await resp.prepare(req)
        rq = {"trips": 0, "empty": False, "text": False, "tools": bool(out.get("tools"))}
        retries = 0
        while True:
            state: dict = {"req": rq}
            held: list[bytes] = []
            aborted = cut = False
            async with up:
                buf, chunks = b"", up.content.iter_any()
                while True:
                    try:
                        writing = state.get("content") or state.get("tool")
                        buf += await (seat.unless_cut(chunks.__anext__()) if seat and not writing else chunks.__anext__())
                    except StopAsyncIteration:
                        break
                    except Cut:
                        cut = True
                        up.close()
                        break
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        txt = line.decode("utf-8", "replace").strip()
                        act = HOLD if held else FORWARD
                        if txt.startswith("data:") and txt[5:].strip() != "[DONE]":
                            try:
                                obj = json.loads(txt[5:])
                            except ValueError:
                                obj = None
                            if obj is not None:
                                st.feed(obj)
                                act = self.on_delta(s, obj, state)
                        if act == ABORT:
                            aborted = True
                            break
                        if act == HOLD:
                            held.append(line + b"\n")
                            continue
                        for h in held:
                            await resp.write(h)
                        held = []
                        await resp.write(line + b"\n")
                    if aborted:
                        break
                if not aborted and not cut:
                    for h in held:
                        await resp.write(h)
                    if buf:
                        await resp.write(buf)
            if not aborted and not cut:
                break
            nxt = None
            if cut:
                await seat.again()
            else:
                why = state.get("why")
                await s.emit("stream_guard" if why.startswith("stream_guard") else "model_retry",
                             {"reason": why, "retry": bool(state.get("retry"))})
            if cut or state.get("retry"):
                if not cut:
                    out = dict(out, messages=list(out.get("messages") or []) +
                               [{"role": "user", "content": state["retry"]}])
                nxt = await self._open_seated(s, out, seat)
                if isinstance(nxt, cloud.CloudError):
                    nxt = None
                elif nxt is not None and nxt.status != 200:
                    nxt.release()
                    nxt = None
            if nxt is None:
                stop = {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
                await resp.write(b"data: " + json.dumps(stop).encode() + b"\n\ndata: [DONE]\n\n")
                break
            retries += not cut
            up = nxt
        await resp.write_eof()
        await self._record(s, st, card, retries)
        return resp

    async def _record(self, s, st: CallStats, card: str | None, retries: int = 0) -> None:
        res = st.result(est_tokens(card) if card else 0, retries)
        if card and getattr(s, "last_tool_names", None):
            res["tools"] = s.last_tool_names
        if res["prompt_tokens"]:
            # Text the last call had that the server read again. Near 0 unless the history was summarised or the model
            # or effort changed; anything else means something now rewrites the prompt (see place_cards).
            res["reread_tokens"] = max(0, min(getattr(s, "last_prompt", 0), res["prompt_tokens"]) - res["cached_tokens"])
            s.last_prompt = res["prompt_tokens"]
            s.used_tokens = res["prompt_tokens"] + res["completion_tokens"]
        await s.emit("model_call", res)

    def app(self) -> web.Application:
        """The aiohttp routes: chat, models, mcp and preview, per session, 64 MB request cap."""
        app = web.Application(client_max_size=64 * 1024 * 1024)
        app.router.add_post("/s/{sid}/v1/chat/completions", self.chat)
        app.router.add_get("/s/{sid}/v1/models", self.models)
        app.router.add_post("/s/{sid}/mcp", self.mcp)
        app.router.add_get("/s/{sid}/mcp", self.mcp_get)
        app.router.add_post("/s/{sid}/mcp-web", self.mcp_web)
        app.router.add_get("/s/{sid}/mcp-web", self.mcp_get)
        app.router.add_get("/p/{key}/{path:.*}", self.preview)
        return app

    async def start(self, host: str = GW_HOST, port: int = GW_PORT) -> None:
        """Listen on host:port (7789 by default) until stop(); stores the runner and site."""
        self.runner = web.AppRunner(self.app(), shutdown_timeout=1.0, access_log=None)
        await self.runner.setup()
        self.site = web.TCPSite(self.runner, host, port, reuse_address=True)
        await self.site.start()
        log.info("gateway listening on %s:%s", host, port)

    async def stop(self) -> None:
        """Free 7789 at once: stop the listener first, then drop open connections."""
        if self.site:
            await self.site.stop()
            self.site = None
        if self.runner:
            await self.runner.cleanup()
            self.runner = None
        if self.http:
            await self.http.close()
            self.http = None
