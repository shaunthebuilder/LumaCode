"""Looking at the work: find it, use it, and ask the model about it. Used by the chat's goal and loop runs (pursue.py)."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import signal
from pathlib import Path

import aiohttp

_SKIP_DIRS = {"node_modules", "attachments", "build", "dist", "__pycache__", "venv"}
_CODE = {".html", ".css", ".js", ".ts", ".jsx", ".tsx", ".py", ".swift", ".go", ".rs", ".java", ".c", ".cpp", ".h",
         ".rb", ".sh", ".sql", ".vue", ".svelte", ".json", ".toml", ".md"}


# ---- reading the project ----------------------------------------------------
def project_files(root: str) -> list[Path]:
    """The project's own source files, newest first."""
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if not d.startswith(".") and d not in _SKIP_DIRS]
        out += [Path(dp) / f for f in fns if not f.startswith(".") and Path(f).suffix.lower() in _CODE]
        if len(out) > 2000:
            break
    return sorted(out, key=lambda p: -p.stat().st_mtime)


def main_html(root: str, named: str | None = None) -> Path | None:
    if named and (Path(root) / named).is_file() and named.lower().endswith((".html", ".htm")):
        return Path(root) / named
    pages = [p for p in project_files(root) if p.suffix.lower() == ".html"]
    return next((p for p in pages if p.name == "index.html"), pages[0] if pages else None)


def source_text(root: str, main: Path | None, cap: int = 100_000) -> str:
    """The code a critic reads: the main page first, then the rest, newest first, up to cap characters."""
    files = project_files(root)
    if main and main in files:
        files.remove(main)
        files.insert(0, main)
    out, left = [], cap
    for p in files:
        if left <= 0:
            break
        try:
            # the starter kit is the harness's own tested code; a critic only needs to know it's there
            t = re.sub(r"/\* =+ KIT:.*?=+ END OF KIT =+ \*/", "/* the game kit (K.*) is here, tested and not up for review */",
                       p.read_text(errors="replace"), flags=re.S)[:left]
        except OSError:
            continue
        left -= len(t)
        out.append(f"=== {p.relative_to(root)} ===\n{t}")
    return "\n\n".join(out)


def parse_json(text: str) -> dict:
    """The JSON object in a model reply, with or without a code fence or words around it."""
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j <= i:
        raise ValueError(f"no JSON in reply: {text[:80]}")
    r = json.loads(text[i:j + 1], strict=False)
    if not isinstance(r, dict):
        raise ValueError("reply is not an object")
    return r


async def low_battery() -> bool:
    """On battery with 20% or less left. Starting a loop on battery is the user's call; draining the Mac isn't."""
    try:
        p = await asyncio.create_subprocess_exec("pmset", "-g", "batt", stdout=asyncio.subprocess.PIPE)
        out = (await p.communicate())[0].decode()
        m = re.search(r"(\d+)%", out)
        return "Battery Power" in out and bool(m) and int(m.group(1)) <= 20
    except Exception:
        return False


# ---- the model as a judge ----------------------------------------------------
async def ask(prompt: str, images: list[str] = (), max_tokens: int = 6000, model: str | None = None, effort: str | None = None, timeout: int = 300) -> str:
    """One direct question to the local model, with pictures."""
    from . import cloud, models
    m = await models.up(model)
    content = [{"type": "text", "text": prompt}]
    for p in images:
        kind = "png" if p.endswith(".png") else "jpeg"
        data = base64.b64encode(await asyncio.to_thread(Path(p).read_bytes)).decode()
        content.append({"type": "image_url", "image_url": {"url": f"data:image/{kind};base64,{data}"}})
    if m.get("cloud"):
        return await cloud.complete(m, [{"role": "user", "content": content}], max_tokens=max_tokens, timeout=timeout)
    body = {**(m.get("sampling") or {}), "model": m["id"], "stream": False, "max_tokens": max_tokens, "reasoning_effort": models.effort(m, effort) if effort else "low",
            "messages": [{"role": "user", "content": content}]}
    with models.using(m):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as s:
            async with s.post(m["url"] + "/chat/completions", json=body) as r:
                data = await r.json(content_type=None)
    return (data["choices"][0]["message"].get("content") or "").strip()


def used_text(v: dict) -> str:
    """verify() in words, for prompts."""
    f = v.get("facts") or {}
    bits = [v.get("how") or "", *(v.get("problems") or ["No problems found."])]
    if f.get("canvas_page"):
        bits.append(f"Canvas fills {round((f.get('canvas_share') or 0) * 100)}% of the window; {f.get('fps')} frames a second.")
    return " ".join(b for b in bits if b)


def regressions(before: dict, after: dict) -> list[str]:
    """What the change broke, measured: never a matter of taste."""
    old = set(before.get("problems") or [])
    out = [p for p in after["problems"] if p not in old] if not after["ok"] else []
    a, b = before.get("facts") or {}, after.get("facts") or {}
    if (a.get("canvas_share") or 0) - (b.get("canvas_share") or 0) > 0.1 and a.get("canvas_share") and b:
        out.append(f"The canvas went from {round(a['canvas_share'] * 100)}% of the window to {round((b.get('canvas_share') or 0) * 100)}%.")
    if (a.get("fps") or 0) >= 45 and b.get("fps") and b["fps"] < 35:
        out.append(f"It slowed from {a['fps']} to {b['fps']} frames a second.")
    return out


async def run_command(root: str, cmd: str) -> dict:
    p = await asyncio.create_subprocess_shell(cmd, cwd=root, stdout=asyncio.subprocess.PIPE,
                                              stderr=asyncio.subprocess.STDOUT, start_new_session=True)
    try:
        out, _ = await asyncio.wait_for(p.communicate(), 300)
        return {"ok": p.returncode == 0, "tail": out.decode(errors="replace")[-600:].strip()}
    except asyncio.TimeoutError:
        return {"ok": False, "tail": "still running after 5 minutes"}
    finally:
        if p.returncode is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass


async def use_project(root: str, check: str | None, main: str | None, shots: Path, tag: str, seconds: float = 20) -> dict:
    """Use the project: run the user's check, and open and play the main page if there is one.
    ok is False only when it's really broken. Returns {ok, how, problems, facts, sheet}."""
    out = {"ok": True, "how": "", "problems": [], "facts": {}, "sheet": None}
    if check:
        r = await run_command(root, check)
        out["how"] = f"`{check}` {'passes' if r['ok'] else 'fails'}."
        if not r["ok"]:
            out["ok"] = False
            out["problems"].append(f"`{check}` fails: {r['tail']}")
    page = main_html(root, main)
    if page:
        from . import appcheck
        try:
            r = await asyncio.to_thread(appcheck.play, str(page), root, seconds, shots, tag)
            out["ok"] = out["ok"] and r["ok"]
            out["problems"] += r["problems"]
            out["facts"], out["sheet"] = r["facts"], r["sheet"]
            out["how"] += f" Opened and used {page.name} for {r['facts']['seconds']} s."
        except Exception as e:
            out["ok"] = False
            out["problems"].append(f"{page.name} can't be opened: {str(e).splitlines()[0][:200] if str(e) else type(e).__name__}")
    return out
