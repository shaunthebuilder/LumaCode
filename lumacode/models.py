"""The local models a chat can use. settings.json in the data folder can list several; the first is the default:

  {"models": [{"id": "qwen4-35b-a3b", "name": "Qwen4", "url": "http://127.0.0.1:8002/v1"},
              {"id": "other-model", "name": "Other", "url": "http://127.0.0.1:8000/v1",
               "effort": "high", "efforts": ["low", "high", "xhigh"], "sampling": {"temperature": 0.6},
               "load": ["/path/to/switch.sh", "use", "other"]}]}

"load" starts that model's server, and stops the others when only one fits in memory. The gateway runs it when a chat
needs a model whose server isn't answering. Everything but id and url is optional.
min: every model must serve a 128K context (daemon.CONTEXT_WINDOW), because a chat can change model part way; give
entries a "context" and restart the agent on a switch if a smaller one ever joins."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import Counter

import aiohttp

from . import crafts

log = logging.getLogger("lumad.models")

DEFAULT = {"id": "qwen4-35b-a3b", "url": "http://127.0.0.1:8002/v1"}
LOAD_TIMEOUT = 660
_SKIPPED: set[str] = set()  # entries already warned about
IN_USE: Counter = Counter()  # side calls running now, per model id (long ones: pictures, checks)


def listed() -> list[dict]:
    """The models named in settings.json, without entries that can't work."""
    out = []
    for m in crafts.load_settings().get("models") or []:
        if isinstance(m, dict) and isinstance(m.get("id"), str) and isinstance(m.get("url"), str) \
                and m["url"].startswith(("http://127.0.0.1:", "http://localhost:")):
            out.append({**m, "url": m["url"].rstrip("/")})
        elif str(m) not in _SKIPPED:
            _SKIPPED.add(str(m))
            log.warning("settings.json: skipped a model without an id and a local url: %s", str(m)[:120])
    return out


def find(mid: str | None) -> dict:
    """The entry for a chat's model; the default when it has none or it's no longer listed."""
    ms = listed()
    if not ms:  # one server, whatever it calls its models
        return {**DEFAULT, "id": mid or DEFAULT["id"]}
    return next((m for m in ms if m["id"] == mid), ms[0])


def name(m: dict) -> str:
    return m.get("name") or m["id"]


def effort(m: dict, asked: str | None) -> str:
    """The effort to send: what the chat asked for if the model has it, else the model's own default."""
    if asked and asked in (m.get("efforts") or [asked]):
        return asked
    return m.get("effort") or "medium"


async def answers(m: dict, timeout: float = 3) -> dict | None:
    """The server's /models reply if it's up, else None."""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as c:
            async with c.get(m["url"] + "/models") as r:
                return await r.json(content_type=None) if r.status == 200 else None
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
        return None


async def up(mid: str | None = None) -> dict:
    """The model for a side call (a permission check, a look at some pictures): the chat's own if it's loaded, else
    whichever is, so that a small question never swaps models."""
    want = find(mid)
    others = [m for m in listed() if m["id"] != want["id"]]
    if others and not await answers(want):
        for m in others:
            if await answers(m):
                return m
    return want


async def route(cfg: dict, mid: str | None = None) -> dict:
    """policy.toml's judge or reviewer settings, pointed at the loaded model. One that names another server stays."""
    base = find(None)["url"]
    if not listed() or not str(cfg.get("url", "")).startswith(base + "/"):
        return cfg
    m = await up(mid)
    return {**cfg, "url": m["url"] + cfg["url"][len(base):], "model": m["id"]}


@contextlib.contextmanager
def using(m: dict):
    """Marks a long side call, so that no other chat unloads the model under it."""
    IN_USE[m["id"]] += 1
    try:
        yield
    finally:
        IN_USE[m["id"]] -= 1


async def load(m: dict) -> str | None:
    """Run the model's load command and wait for it. Returns what went wrong, or None."""
    cmd = [str(x) for x in m.get("load") or []]
    try:
        p = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.STDOUT)
    except (OSError, ValueError, TypeError) as e:
        return str(e)[:200]
    try:
        out, _ = await asyncio.wait_for(p.communicate(), LOAD_TIMEOUT)
    except asyncio.TimeoutError:
        p.terminate()
        return f"no answer after {LOAD_TIMEOUT} s"
    lines = out.decode("utf-8", "replace").strip().splitlines()
    log.info("load %s -> %s: %s", m["id"], p.returncode, " | ".join(lines)[-300:])
    return None if p.returncode == 0 else (lines[-1][:200] if lines else f"exit {p.returncode}")


async def status() -> dict:
    """For the picker: each model, whether its server is up, and its effort levels."""
    ms = listed()
    if not ms:
        d = await answers(DEFAULT, 1.5)
        data = ((d or {}).get("data") or [])[:10]
        return {"reachable": d is not None, "models": [x.get("id") for x in data], "loaded": [x.get("id") for x in data],
                "names": {}, "efforts": {x.get("id"): (x.get("reasoning") or {}) for x in data}}
    replies = await asyncio.gather(*(answers(m, 1.5) for m in ms))
    out = {"reachable": any(r is not None for r in replies), "models": [], "loaded": [], "names": {}, "efforts": {}}
    for m, r in zip(ms, replies):
        if r is None and not m.get("load"):
            continue  # down, and nothing here can start it
        own = next((x.get("reasoning") or {} for x in (r or {}).get("data") or [] if x.get("id") == m["id"]), {})
        out["models"].append(m["id"])
        out["names"][m["id"]] = name(m)
        out["efforts"][m["id"]] = {"efforts": m.get("efforts") or own.get("efforts") or [],
                                   "default": m.get("effort") or own.get("default") or ""}
        if r is not None:
            out["loaded"].append(m["id"])
    return out
