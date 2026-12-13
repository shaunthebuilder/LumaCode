"""Cloud models, in the two formats services speak: OpenAI (/chat/completions) and Claude (/messages).

Qwen Code only speaks OpenAI's, so a Claude request is translated on the way out and its reply on the way back.
Both formats have something the model needs to see again but Qwen Code can't carry: Claude's signed thinking blocks,
Gemini's thought signatures, OpenRouter's reasoning details. Those are kept per chat and put back where they were.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import OrderedDict
from urllib.parse import urlsplit

import aiohttp

from . import crafts, keys

log = logging.getLogger("lumad.cloud")

PRESETS = {
    "anthropic": {"name": "Anthropic", "url": "https://api.anthropic.com/v1", "format": "claude"},
    "openai": {"name": "OpenAI", "url": "https://api.openai.com/v1", "format": "openai"},
    "openrouter": {"name": "OpenRouter", "url": "https://openrouter.ai/api/v1", "format": "openai"},
    "gemini": {"name": "Gemini", "url": "https://generativelanguage.googleapis.com/v1beta/openai", "format": "openai"},
}
EFFORTS = ("low", "medium", "high", "xhigh")
LOCAL = {"127.0.0.1", "localhost"}
NO_PICTURE = "[Picture left out: this model can't see pictures]"
MAX_OUTPUT, OUTPUT_CAP, KEEP_REPLIES = 32000, 64000, 400
RETRY = {429, 500, 502, 503, 504, 529}
# What an OpenAI-format service is sent. Everything else Qwen Code adds is tuning for the local model.
FIELDS = ("model", "messages", "tools", "tool_choice", "stream", "stream_options", "max_tokens", "stop",
          "response_format", "reasoning_effort", "parallel_tool_calls")
OPTIONAL = ("reasoning_effort", "parallel_tool_calls", "stream_options", "max_tokens", "response_format")
_REFUSED: dict[str, set[str]] = {}  # model id -> fields its service turned down while LumaCode has been running
_NOT_CHAT = re.compile(r"embed|tts|whisper|audio|realtime|image|dall-e|moderation|transcribe|sora|babbage|davinci", re.I)


class CloudError(Exception):
    """str() is a plain sentence for the user, and never holds a key. final: trying again won't help."""

    def __init__(self, status: int, message: str, final: bool = False):
        super().__init__(message)
        self.status, self.final = status, final


# ---- what's set up ----------------------------------------------------------
def valid(s) -> str | None:
    """What's wrong with a service entry, or None."""
    if not isinstance(s, dict) or not re.fullmatch(r"[a-z0-9-]{1,40}", str(s.get("id") or "")):
        return "A service needs a short id of small letters, digits and dashes"
    if not isinstance(s.get("name"), str) or not 0 < len(s["name"].strip()) <= 60:
        return "A service needs a name of up to 60 characters"
    if s.get("format") not in ("openai", "claude"):
        return "The format must be OpenAI or Claude"
    try:
        u = urlsplit(str(s.get("url") or ""))
        ok = u.hostname and not u.username and not u.query and (u.scheme == "https" or (u.scheme == "http" and u.hostname in LOCAL))
    except ValueError:
        ok = False
    return None if ok else "The address must start with https://, so your key can't be read on the way"


def services() -> list[dict]:
    out = []
    for s in crafts.load_settings().get("cloud") or []:
        if why := valid(s):
            log.warning("settings.json: skipped a cloud service: %s", why)
        else:
            out.append({**s, "url": s["url"].rstrip("/"), "models": [m for m in s.get("models") or [] if isinstance(m, dict) and m.get("id")]})
    return out


def save(all_services: list[dict]) -> None:
    for s in all_services:
        if why := valid(s):
            raise ValueError(why)
    crafts.save_settings({**crafts.load_settings(), "cloud": all_services})


def entries() -> list[dict]:
    """Every chosen cloud model, shaped like models.py's entries. The id names the service too."""
    return [{**m, "cloud": True, "id": f"{s['id']}:{m['id']}", "model": m["id"], "name": m.get("name") or m["id"],
             "service": s["id"], "service_name": s["name"], "url": s["url"], "format": s["format"]}
            for s in services() for m in s["models"]]


# ---- talking to a service ---------------------------------------------------
def _anthropic(m: dict) -> bool:
    return urlsplit(m["url"]).hostname == "api.anthropic.com"


def headers(m: dict, key: str | None = None) -> dict:
    key = key or keys.get(m.get("service") or m["id"])
    h = {"Content-Type": "application/json"}
    if m["format"] == "claude":
        h["anthropic-version"] = "2026-10-21" if _anthropic(m) else "2023-06-01"
        if _anthropic(m) and m.get("adaptive"):
            h["anthropic-beta"] = "thinking-binding-controls-2026-08-01"
        if key:
            h["x-api-key"] = key
    if key and not (m["format"] == "claude" and _anthropic(m)):
        h["Authorization"] = f"Bearer {key}"
    return h


def problem(m: dict, status: int, raw: bytes | str) -> CloudError:
    """A refusal in plain words."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
    code = ""
    try:
        d = json.loads(text)
        d = d[0] if isinstance(d, list) and d else d
        e = d.get("error", d) if isinstance(d, dict) else {}
        said = e.get("message") if isinstance(e, dict) else str(e)
        code = f"{e.get('code')} {e.get('type')}" if isinstance(e, dict) else ""
    except (ValueError, AttributeError):
        said = ""
    said = " ".join(str(said or "").split())
    who = m.get("service_name") or m.get("name") or "The service"
    key = keys.get(m.get("service") or m["id"])
    if key and key in said:
        said = said.replace(key, "…")
    said = re.sub(r"\b(sk|tvly|AIza)[\w*.-]{6,}", "…", said)
    if status in (401, 403) and not re.search(r"region|country|terms|verif", said, re.I):
        return CloudError(status, f"{who} refused the key. Check it in Settings.", True)
    if status == 402 or "insufficient_quota" in code or re.search(r"credit balance|out of credit|insufficient (credits|funds|balance)", said, re.I):
        return CloudError(status, f"{who} says the account is out of credit.", True)
    if status == 404:
        return CloudError(status, f"{who} has no model called {m.get('model') or 'that'} at this address.", True)
    if status == 429:
        return CloudError(status, f"{who} is limiting requests. Try again in a minute.")
    if 300 <= status < 400:
        return CloudError(status, f"{who} sent the request to another address, which LumaCode doesn't follow. Check the address in Settings.", True)
    return CloudError(status, f"{who} answered with an error ({status}){': ' + said[:200] if said else ''}", status not in RETRY)


async def available(service: dict, key: str | None = None) -> list[dict]:
    """The models a service offers, as entries for settings.json. key: one to try before it's saved."""
    q = "?limit=1000" if service["format"] == "claude" else ""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as c:
            if key and urlsplit(service["url"]).hostname == "openrouter.ai":  # it lists its models to anyone, so ask about the key itself
                async with c.get(service["url"].rstrip("/") + "/key", headers=headers(service, key), allow_redirects=False) as r:
                    if r.status != 200:
                        raise problem(service, r.status, await r.read())
            async with c.get(service["url"].rstrip("/") + "/models" + q, headers=headers(service, key), allow_redirects=False) as r:
                raw = await r.read()
                if r.status != 200:
                    raise problem(service, r.status, raw)
        data = json.loads(raw)
        data = data.get("data") if isinstance(data, dict) else data
    except (aiohttp.ClientError, TimeoutError, OSError) as e:
        raise CloudError(0, f"Couldn't reach {service['name']} ({type(e).__name__}). Check the address and your connection.") from None
    except ValueError:
        raise CloudError(0, f"{service['name']} didn't answer with a list of models. Check the address and the format.") from None
    out = [_model(x, service) for x in data or [] if isinstance(x, dict) and isinstance(x.get("id"), str)]
    return [m for m in out if m]


def _model(x: dict, service: dict) -> dict | None:
    def yes(d, *path) -> bool:
        for p in path:
            d = d.get(p) if isinstance(d, dict) else None
        return bool(d.get("supported")) if isinstance(d, dict) else False
    mid = x["id"].removeprefix("models/")
    if service["format"] == "claude":
        caps = x.get("capabilities")
        m = {"id": mid, "name": x.get("display_name") or mid, "context": x.get("max_input_tokens"), "max_output": x.get("max_tokens"),
             "vision": yes(caps, "image_input") if caps else True, "adaptive": yes(caps, "thinking", "types", "adaptive"),
             "efforts": [e for e in EFFORTS if yes(caps, "effort", e)]}
    else:
        if _NOT_CHAT.search(mid):
            return None
        arch, params = x.get("architecture") or {}, x.get("supported_parameters")
        if params is not None:
            thinks = "reasoning" in params
        else:
            g = re.match(r"gemini-(\d+)(?:\.(\d+))?", mid)
            thinks = bool(re.match(r"(gpt-[5-9]|o\d)", mid)) or bool(g and (int(g[1]), int(g[2] or 0)) >= (2, 5))
        see = arch.get("input_modalities")
        m = {"id": mid, "name": x.get("name") or mid, "context": x.get("context_length"),
             "max_output": (x.get("top_provider") or {}).get("max_completion_tokens"),
             "vision": "image" in see if isinstance(see, list) else True, "efforts": ["low", "medium", "high"] if thinks else []}
    m["effort"] = "high" if "high" in m["efforts"] else (m["efforts"] or [""])[-1]
    return {k: v for k, v in m.items() if v not in (None, "")}


async def post(http: aiohttp.ClientSession, m: dict, body: dict, kept: OrderedDict | None = None, timeout: float | None = None):
    """One chat request in the model's own format. The reply reads like OpenAI's, whatever its status."""
    kept = OrderedDict() if kept is None else kept
    opts = {"timeout": aiohttp.ClientTimeout(total=timeout)} if timeout else {}
    if m["format"] == "claude":
        r = await http.post(m["url"] + "/messages", json=to_claude(body, m, kept), headers=headers(m), allow_redirects=False, **opts)
        return ClaudeReply(r, m, kept) if r.status == 200 else r
    refused = _REFUSED.setdefault(m["id"], set())
    for _ in range(4):
        r = await http.post(m["url"] + "/chat/completions", json=to_openai(body, m, kept, refused), headers=headers(m),
                            allow_redirects=False, **opts)
        if r.status != 400:
            return OpenAIReply(r, kept) if r.status == 200 else r
        said = (await r.read()).decode("utf-8", "replace")
        new = {f for f in OPTIONAL if f in body and f not in refused and f in said}
        if not new:
            return r
        log.info("%s: %s doesn't take %s", m["id"], m.get("service_name"), ", ".join(sorted(new)))
        refused |= new
        _REFUSED[m["id"]] = refused
    return r


async def complete(m: dict, messages: list[dict], *, max_tokens: int = 1024, effort: str = "low", timeout: float = 60) -> str:
    """One question, one answer, nothing streamed."""
    # A model that thinks spends the same allowance on it, so a small cap would leave nothing for the answer.
    body = {"messages": messages, "stream": False, "max_tokens": max(max_tokens, 4096) if m.get("efforts") or m.get("adaptive") else max_tokens}
    if effort in (m.get("efforts") or []):
        body["reasoning_effort"] = effort
    try:
        async with aiohttp.ClientSession() as http:
            r = await post(http, m, body, timeout=timeout)
            async with r:
                raw = await r.read()
        if r.status != 200:
            raise problem(m, r.status, raw)
        return (json.loads(raw)["choices"][0]["message"].get("content") or "").strip()
    except (aiohttp.ClientError, TimeoutError, OSError) as e:
        raise CloudError(0, f"Couldn't reach {m['service_name']} ({type(e).__name__}).") from None
    except (ValueError, LookupError, TypeError, AttributeError):
        raise CloudError(0, f"{m['service_name']} sent an answer LumaCode can't read.") from None


# ---- what goes back with the history ----------------------------------------
def _keep(kept: OrderedDict, key: str, value) -> None:
    kept[key] = value
    kept.move_to_end(key)
    while len(kept) > KEEP_REPLIES:
        kept.popitem(last=False)


def _key(ids: list[str], text: str) -> str:
    return ",".join(ids) if ids else hashlib.sha256(text.strip().encode()).hexdigest()


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(p.get("text") or "" for p in content or [] if isinstance(p, dict) and p.get("type") == "text")


# ---- OpenAI format ----------------------------------------------------------
def to_openai(body: dict, m: dict, kept: OrderedDict, refused: set[str] = frozenset()) -> dict:
    out = {k: body[k] for k in FIELDS if k in body and k not in refused}
    out["model"] = m["model"]
    if "max_tokens" in refused and body.get("max_tokens"):
        out["max_completion_tokens"] = body["max_tokens"]
    msgs = []
    for x in body.get("messages") or []:
        x = {k: v for k, v in x.items() if k not in ("reasoning_content", "reasoning")}
        if not m.get("vision", True) and isinstance(x.get("content"), list):
            x["content"] = [{"type": "text", "text": NO_PICTURE} if p.get("type") == "image_url" else p for p in x["content"]]
        if x.get("role") == "assistant" and x.get("tool_calls"):
            was = kept.get(_key([c.get("id") or "" for c in x["tool_calls"]], "")) or {}
            x.update(was.get("message") or {})
            x["tool_calls"] = [{**c, **(was.get("calls") or {}).get(c.get("id"), {})} for c in x["tool_calls"]]
        msgs.append(x)
    out["messages"] = msgs
    return out


class _Reply:
    """An aiohttp response as the gateway reads one, with its stream or body rewritten."""

    def __init__(self, r, kept: OrderedDict):
        self.r, self.kept, self.status, self.content = r, kept, r.status, self
        self.content_type = "application/json"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        self.r.release()

    def release(self):
        self.r.release()

    async def _events(self):
        """The data of each server-sent event, however its bytes were split."""
        buf = b""
        async for chunk in self.r.content.iter_any():
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if got := self._data(line):
                    yield got
        if got := self._data(buf):
            yield got

    @staticmethod
    def _data(line: bytes) -> dict | None:
        line = line.strip()
        if not line.startswith(b"data:") or line[5:].strip() == b"[DONE]":
            return None
        try:
            d = json.loads(line[5:])
        except ValueError:
            return None
        return d if isinstance(d, dict) else None


def _sse(d: dict) -> bytes:
    return b"data: " + json.dumps(d, ensure_ascii=False).encode() + b"\n\n"


class OpenAIReply(_Reply):
    """Passes the stream on, and remembers what has to go back with a tool call."""

    async def iter_any(self):
        ids, calls, message = {}, {}, {}
        async for d in self._events():
            for ch in d.get("choices") or []:
                delta = ch.get("delta") or {}
                if delta.get("reasoning") and not delta.get("reasoning_content"):  # OpenRouter's name for it
                    delta["reasoning_content"] = delta.pop("reasoning")
                elif isinstance(delta.get("reasoning_content"), str):
                    message["reasoning_content"] = message.get("reasoning_content", "") + delta["reasoning_content"]
                if isinstance(delta.get("reasoning_details"), list):
                    message.setdefault("reasoning_details", []).extend(delta["reasoning_details"])
                for c in delta.get("tool_calls") or []:
                    i = c.get("index", 0)
                    if c.get("id"):
                        ids.setdefault(i, c["id"])
                    if c.get("extra_content"):
                        calls.setdefault(i, {})["extra_content"] = c["extra_content"]
            if isinstance(d.get("error"), dict):  # a service that fails part way says so in the stream
                yield _sse(_chunk({"content": f"\n\n[The service stopped with an error: {str(d['error'].get('message'))[:200]}]"}, "stop"))
                break
            yield _sse(d)
        if ids and (calls or message):
            _keep(self.kept, _key([ids[i] for i in sorted(ids)], ""), {"message": message, "calls": {ids[i]: v for i, v in calls.items() if i in ids}})
        yield b"data: [DONE]\n\n"

    async def read(self) -> bytes:
        return await self.r.read()


# ---- Claude format ----------------------------------------------------------
def to_claude(body: dict, m: dict, kept: OrderedDict) -> dict:
    """An OpenAI chat request as a Claude Messages request."""
    here, mark = _anthropic(m), {"cache_control": {"type": "ephemeral"}}
    system, msgs = [], []

    def blocks(content) -> list[dict]:
        out = []
        for p in [{"type": "text", "text": content}] if isinstance(content, str) else content or []:
            if not isinstance(p, dict):
                continue
            if p.get("type") == "text" and (p.get("text") or "").strip():
                out.append({"type": "text", "text": p["text"]})
            elif p.get("type") == "image_url":
                out.append(_picture((p.get("image_url") or {}).get("url") or "", m))
        return out

    def add(role: str, content: list[dict]) -> None:
        if not content:
            return
        if msgs and msgs[-1]["role"] == role:
            msgs[-1]["content"].extend(content)
        else:
            msgs.append({"role": role, "content": content})

    for x in body.get("messages") or []:
        role = x.get("role")
        if role in ("system", "developer") and not msgs:
            system += blocks(x.get("content"))
        elif role == "tool":
            got = blocks(x.get("content"))
            add("user", [{"type": "tool_result", "tool_use_id": x.get("tool_call_id") or "", **({"content": got} if got else {})}])
        elif role == "assistant":
            calls = x.get("tool_calls") or []
            was = kept.get(_key([c.get("id") or "" for c in calls], _text(x.get("content"))))
            # One turn per reply: two replies in a row stay apart, so each keeps its own thinking blocks in place.
            content = list(was) if was else blocks(x.get("content")) + [_call(c) for c in calls]
            if content:
                msgs.append({"role": "assistant", "content": content})
        else:
            add("user", blocks(x.get("content")))
    if not msgs or msgs[0]["role"] != "user":
        msgs.insert(0, {"role": "user", "content": [{"type": "text", "text": "(The conversation so far follows.)"}]})
    if system:
        system[-1] = {**system[-1], **mark}
    last = msgs[-1]["content"]
    if last[-1]["type"] in ("text", "image", "tool_result", "tool_use"):
        last[-1] = {**last[-1], **mark}
    top = min(m.get("max_output") or MAX_OUTPUT, OUTPUT_CAP)
    out = {"model": m["model"], "max_tokens": min(body.get("max_tokens") or body.get("max_completion_tokens") or top, top), "messages": msgs}
    if system:
        out["system"] = system
    if body.get("stream"):
        out["stream"] = True
    if body.get("stop"):
        out["stop_sequences"] = [body["stop"]] if isinstance(body["stop"], str) else body["stop"]
    if body.get("tools"):
        out["tools"] = [{"name": f["name"], "description": f.get("description") or "",
                         "input_schema": f.get("parameters") or {"type": "object", "properties": {}},
                         **({"eager_input_streaming": True} if here and body.get("stream") else {})}
                        for f in ((t.get("function") or {}) for t in body["tools"]) if f.get("name")]
        out["tool_choice"] = {"type": "none" if body.get("tool_choice") == "none" else "auto"}
    if body.get("reasoning_effort") in (m.get("efforts") or []):
        out["output_config"] = {"effort": body["reasoning_effort"]}
    if m.get("adaptive"):
        out["thinking"] = {"type": "adaptive", "display": "summarized"}
        if here:  # Qwen Code shortens old turns, which would otherwise be refused: the thinking after it no longer matches
            out["thinking"]["block_binding"] = {"prefix_mismatch_behavior": "drop_block"}
    return out


def _picture(url: str, m: dict) -> dict:
    if not m.get("vision", True) or not url:
        return {"type": "text", "text": NO_PICTURE}
    if got := re.match(r"data:(image/[\w.+-]+);base64,(.+)", url, re.S):
        return {"type": "image", "source": {"type": "base64", "media_type": got[1], "data": got[2]}}
    return {"type": "image", "source": {"type": "url", "url": url}}


def _call(c: dict) -> dict:
    f = c.get("function") or {}
    try:
        args = json.loads(f.get("arguments") or "{}")
    except ValueError:
        args = {}
    return {"type": "tool_use", "id": c.get("id") or "", "name": f.get("name") or "", "input": args if isinstance(args, dict) else {}}


def _chunk(delta: dict, finish: str | None = None) -> dict:
    return {"object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


_STOP = {"tool_use": "tool_calls", "max_tokens": "length", "model_context_window_exceeded": "length"}


def _usage(u: dict) -> dict:
    read, made = u.get("cache_read_input_tokens") or 0, u.get("cache_creation_input_tokens") or 0
    return {"prompt_tokens": (u.get("input_tokens") or 0) + read + made, "completion_tokens": u.get("output_tokens") or 0,
            "prompt_tokens_details": {"cached_tokens": read}}


def _declined(details: dict | None) -> str:
    d = details or {}
    return ("Claude declined this request" + (f" ({d['category']})" if d.get("category") else "") + "."
            + (f" {d['explanation']}" if d.get("explanation") else ""))


class ClaudeReply(_Reply):
    def __init__(self, r, m: dict, kept: OrderedDict):
        super().__init__(r, kept)
        self.m = m

    def _store(self, content: list[dict]) -> None:
        """Remember the reply as Claude gave it, thinking and signatures included."""
        content = [b for b in content if b["type"] != "text" or b["text"].strip()]
        if any(b["type"] in ("thinking", "redacted_thinking") for b in content):
            ids = [b["id"] for b in content if b["type"] == "tool_use"]
            _keep(self.kept, _key(ids, "".join(b["text"] for b in content if b["type"] == "text")), content)

    async def iter_any(self):
        content, calls, args, usage = {}, {}, {}, {}
        async for e in self._events():
            kind, i = e.get("type"), e.get("index", 0)
            if kind == "message_start":
                usage.update((e.get("message") or {}).get("usage") or {})
                yield _sse(_chunk({"role": "assistant", "content": ""}))
            elif kind == "content_block_start":
                b = e.get("content_block") or {}
                if b.get("type") == "text":
                    content[i] = {"type": "text", "text": b.get("text") or ""}
                elif b.get("type") == "thinking":
                    content[i] = {"type": "thinking", "thinking": b.get("thinking") or "", "signature": b.get("signature") or ""}
                elif b.get("type") == "redacted_thinking":
                    content[i] = {"type": "redacted_thinking", "data": b.get("data") or ""}
                elif b.get("type") == "tool_use":
                    content[i] = {"type": "tool_use", "id": b.get("id") or "", "name": b.get("name") or "", "input": b.get("input") or {}}
                    calls[i], args[i] = len(calls), ""
                    yield _sse(_chunk({"tool_calls": [{"index": calls[i], "id": b.get("id"), "type": "function",
                                                       "function": {"name": b.get("name"), "arguments": ""}}]}))
            elif kind == "content_block_delta" and i in content:
                d, b = e.get("delta") or {}, content[i]
                if d.get("type") == "text_delta":
                    b["text"] += d.get("text") or ""
                    yield _sse(_chunk({"content": d.get("text") or ""}))
                elif d.get("type") == "thinking_delta":
                    b["thinking"] += d.get("thinking") or ""
                    yield _sse(_chunk({"reasoning_content": d.get("thinking") or ""}))
                elif d.get("type") == "signature_delta":
                    b["signature"] += d.get("signature") or ""
                elif d.get("type") == "input_json_delta" and d.get("partial_json"):
                    args[i] += d["partial_json"]
                    yield _sse(_chunk({"tool_calls": [{"index": calls[i], "function": {"arguments": d["partial_json"]}}]}))
            elif kind == "content_block_stop" and i in calls:
                if not args[i]:
                    args[i] = json.dumps(content[i]["input"])
                    yield _sse(_chunk({"tool_calls": [{"index": calls[i], "function": {"arguments": args[i]}}]}))
                try:
                    content[i]["input"] = json.loads(args[i])
                except ValueError:  # cut off by max_tokens; Qwen Code reports that itself
                    pass
            elif kind == "message_delta":
                usage.update({k: v for k, v in (e.get("usage") or {}).items() if v is not None})
                d = e.get("delta") or {}
                why = d.get("stop_reason")
                if why == "refusal":
                    yield _sse(_chunk({"content": ("\n\n" if content else "") + _declined(d.get("stop_details"))}))
                else:
                    self._store([content[k] for k in sorted(content)])
                yield _sse(_chunk({}, _STOP.get(why, "stop")))
            elif kind == "error":
                said = str((e.get("error") or {}).get("message") or "unknown")[:200]
                yield _sse(_chunk({"content": f"\n\n[{self.m['service_name']} stopped with an error: {said}]"}, "stop"))
                break
        yield _sse({"object": "chat.completion.chunk", "choices": [], "usage": _usage(usage)})
        yield b"data: [DONE]\n\n"

    async def read(self) -> bytes:
        d = json.loads(await self.r.read())
        content = d.get("content") or []
        known = [b for b in content if b.get("type") in ("text", "thinking", "redacted_thinking", "tool_use")]
        text = "".join(b.get("text") or "" for b in content if b.get("type") == "text")
        if d.get("stop_reason") == "refusal":
            text = (text + "\n\n" if text else "") + _declined(d.get("stop_details"))
        else:
            self._store(known)
        msg = {"role": "assistant", "content": text}
        if calls := [b for b in content if b.get("type") == "tool_use"]:
            msg["tool_calls"] = [{"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b["input"])}} for b in calls]
        return json.dumps({"object": "chat.completion", "model": d.get("model"), "usage": _usage(d.get("usage") or {}),
                           "choices": [{"index": 0, "message": msg, "finish_reason": _STOP.get(d.get("stop_reason"), "stop")}]}).encode()
