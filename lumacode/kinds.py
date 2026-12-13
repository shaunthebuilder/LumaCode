"""Work-kind picker: one zero-decode /v1/judgments call (judge.py's request shape) over write, build, research."""
import time
import uuid

import aiohttp

KINDS = ("write", "build", "research")
QUESTION = ("Which kind of work does this request mainly need? Pick the single best label for how the "
            "assistant should work on it.")
OPTIONS = [
    {"id": "write", "description": "Write: things people read and use (emails, posts, documents, decks, Excel workbooks, edits to text)."},
    {"id": "build", "description": "Build: make or change software (code, scripts, apps, configs) and run it."},
    {"id": "research", "description": "Research: find, read and compare sources on the web or in files, answer with citations."},
]


def body(request: str, model: str = "qwen4-35b-a3b") -> dict:
    return {"model": model, "id": f"k-{uuid.uuid4().hex[:8]}", "question": QUESTION,
            "state": {"user_request": request[:2000] or "(none)"}, "options": OPTIONS}


async def pick(request: str, cfg: dict, default: str = "build") -> dict:
    """Returns {kind, probs, seconds[, error]}; falls back to `default` on any failure."""
    t0 = time.monotonic()
    try:
        if cfg.get("cloud"):
            from . import models
            probs = await models.ask_cloud(cfg["cloud"], QUESTION, body(request)["state"], OPTIONS, cfg.get("timeout_s", 30))
            return {"kind": max(probs, key=probs.get), "probs": probs, "seconds": round(time.monotonic() - t0, 2)}
        timeout = aiohttp.ClientTimeout(total=cfg.get("timeout_s", 30))
        async with aiohttp.ClientSession(timeout=timeout) as s:
            async with s.post(cfg["url"], json=body(request, cfg.get("model", "qwen4-35b-a3b"))) as r:
                data = await r.json(content_type=None)
        probs = {k: round(float(p), 4) for k, p in zip(data["option_ids"], data["probabilities"])}
        kind = max(probs, key=probs.get)
        return {"kind": kind if kind in KINDS else default, "probs": probs, "seconds": round(time.monotonic() - t0, 2)}
    except Exception as e:
        return {"kind": default, "probs": {}, "error": str(e)[:200], "seconds": round(time.monotonic() - t0, 2)}
