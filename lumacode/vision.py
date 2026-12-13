"""visual_review: show rendered pages/slides/screenshots to the local vision model and get a ranked critique."""
from __future__ import annotations

import base64
import io
import re
import time
from pathlib import Path

import aiohttp

from . import cloud, models

MAX_IMAGES = 12
MAX_W = 1600
TIMEOUT_S = 180
CAP = 1800

_FORMAT = ("List at most 8 issues, most severe first, one per line as "
           "\"{unit} N / area: problem -> concrete fix [high|medium|low]\". "
           "Be specific and visual; skip praise. End with one line \"Overall: x/5\".")
PROMPTS = {
    "deck": "You are a demanding presentation designer reviewing slide images in order (slide 1 first). "
            "Judge each slide on alignment, spacing and empty space, text size and overflow, visual hierarchy, "
            "chart readability, consistency across slides, and whether the title states a takeaway. ",
    "doc": "You are a demanding document designer reviewing page images in order (page 1 first). "
           "Judge page layout, heading hierarchy, tables, widows and orphans, and text density. ",
    "sheet": "You are a demanding analyst reviewing page images of an Excel workbook in order (page 1 first). "
             "Judge whether the main finding is clear at a glance, chart readability, number formats and units, column "
             "widths and cut-off text, alignment, spacing, and consistency across sheets. ",
    "web": "You are a demanding UI designer reviewing a screenshot of a web page. "
           "Judge layout, overlapping elements, clipped or misplaced elements, contrast, and visual hierarchy. ",
}
KINDS = {".pptx": "deck", ".docx": "doc", ".xlsx": "sheet", ".xlsm": "sheet"}
UNIT = {"deck": "slide", "doc": "page", "sheet": "page", "web": "area"}


def _safe(path: str, root) -> Path:
    from .office.deck import safe
    return safe(path, root)


def collect(path: str, root) -> tuple[str, list[Path]]:
    """Return (type, image paths) for a .pptx/.docx/.xlsx/.html/.png; renders when no fresh PNGs exist."""
    p = _safe(path, root)
    if not p.is_file():
        raise ValueError(f"not found: {path}")
    ext = p.suffix.lower()
    if ext in (".png", ".jpg", ".jpeg"):
        return "web", [p]
    if ext in (".html", ".htm"):
        from . import appcheck
        return "web", [Path(appcheck.check(str(p), root)["screenshot"])]
    from .office import deck, renderer
    kind = KINDS.get(ext)
    if not kind:
        raise ValueError("path must be a .pptx, .docx, .xlsx, .html, .png or .jpg")
    outdir = deck.render_dir(p, root)
    mt = p.stat().st_mtime
    key = lambda q: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", q.name)]
    pngs = sorted((q for q in outdir.glob("*.png") if q.stat().st_mtime > mt), key=key) if outdir.is_dir() else []
    if not pngs:
        pngs = [Path(x) for x in renderer(ext)[1](str(p), root).get("pngs") or []]
    if not pngs:
        raise ValueError("render produced no images")
    return kind, pngs


def encode(p: Path) -> str:
    from PIL import Image
    with Image.open(p) as im:
        im = im.convert("RGB")
        if im.width > MAX_W:
            im = im.resize((MAX_W, round(im.height * MAX_W / im.width)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def build_body(kind: str, images: list[str], focus: str | None, m: dict) -> dict:
    text = PROMPTS[kind] + _FORMAT.format(unit=UNIT[kind])
    if focus:
        text += f" Pay extra attention to: {focus[:300]}"
    content = [{"type": "text", "text": text}] + [{"type": "image_url", "image_url": {"url": u}} for u in images]
    return {**(m.get("sampling") or {}), "model": m["id"], "messages": [{"role": "user", "content": content}], "stream": False,
            "reasoning_effort": "low", "max_tokens": 4000}


def score(text: str) -> str | None:
    m = re.search(r"Overall:\s*([\d.]+)\s*/\s*5", text)
    return m.group(1) if m else None


async def review(path: str, root, focus: str | None = None, upstream: str | None = None, model: str | None = None) -> dict:
    import asyncio
    t0 = time.monotonic()
    kind, pngs = await asyncio.to_thread(collect, path, root)
    pngs = pngs[:MAX_IMAGES]
    images = await asyncio.to_thread(lambda: [encode(p) for p in pngs])
    m = await models.up(model)
    body = build_body(kind, images, focus, m)
    if m.get("cloud"):
        try:
            text = await cloud.complete(m, body["messages"], max_tokens=body["max_tokens"], timeout=TIMEOUT_S)
        except cloud.CloudError as e:
            raise ValueError(str(e))
        if not text:
            raise ValueError("model returned no review")
        return {"review": text[:CAP], "images": len(pngs), "type": kind, "score": score(text), "seconds": round(time.monotonic() - t0, 1)}
    try:
        with models.using(m):
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as s:
                async with s.post((upstream or m["url"]).rstrip("/") + "/chat/completions", json=body) as r:
                    data = await r.json(content_type=None)
    except asyncio.TimeoutError:
        raise ValueError(f"visual review timed out after {TIMEOUT_S}s")
    except aiohttp.ClientError as e:
        raise ValueError(f"model server unavailable: {e}")
    try:
        text = (data["choices"][0]["message"].get("content") or "").strip()
    except (KeyError, IndexError, TypeError):
        raise ValueError(f"bad model reply: {str(data)[:200]}")
    if not text:
        raise ValueError("model returned no review")
    return {"review": text[:CAP], "images": len(pngs), "type": kind, "score": score(text),
            "seconds": round(time.monotonic() - t0, 1)}
