"""visual_review: show anything people will look at to the vision model, all of it, and get a ranked critique."""
from __future__ import annotations

import asyncio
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
CAP = 2600
MAX_REFS = 3

_FORMAT = ("List at most 8 issues, most severe first, one per line as "
           "\"{unit} N / area: problem -> concrete fix [high|medium|low]\". "
           "Be specific and visual; skip praise. End with one line \"Overall: x/5\".")
_REMEMBERED = 'Begin with one line, "Remembered tomorrow: ...": the one thing that would stay with you, or "nothing" when nothing would. '
PROMPTS = {
    "deck": "You are a demanding presentation designer reviewing slide images in order (slide 1 first). "
            "Judge each slide on alignment, spacing and empty space, text size and overflow, visual hierarchy, "
            "chart readability, consistency across slides, and whether the title states a takeaway. "
            "Cover the words in your mind: does the picture still make the point of its slide, and does each label sit on the thing it "
            "names? Do the slides belong together without all being the same layout, and does each make you want the next? " + _REMEMBERED,
    "doc": "You are a demanding document designer reviewing page images in order (page 1 first). "
           "Judge page layout, heading hierarchy, tables, widows and orphans, and text density. ",
    "sheet": "You are a demanding analyst reviewing page images of an Excel workbook in order (page 1 first). "
             "Judge whether the main finding is clear at a glance, chart readability, number formats and units, column "
             "widths and cut-off text, alignment, spacing, and consistency across sheets. ",
    "web": "You are a demanding art director seeing a web page for the first time. Taste first. Does one thing clearly lead, then a second, "
           "then the rest? Does the look belong to this subject, or would it fit any page with the words swapped? Were the typefaces, "
           "colours and pictures chosen, or are they the defaults: plain white, the system font, a blue-violet gradient, rows of equal cards "
           "with an icon each, emoji, a small capital label over every heading, everything centred? Is there enough difference in size, "
           "enough space between groups, and an edge that things line up on? A tool may be quiet, but its one job must be obvious. "
           "For a fault of taste give the single change that helps most: which element, and its new size, colour or place. "
           "Then the craft: overlapping, clipped or misplaced elements, faint text, cramped or empty areas. " + _REMEMBERED,
    "pdf": "You are a demanding print designer reviewing the pages of a PDF in order (page 1 first). "
           "Judge page layout and margins, hierarchy, text too small to read on paper, badly cropped or wrong photos, "
           "empty or half-empty pages, consistency from page to page, and things that only work on a screen, such as buttons. "
           "A poster, sign or card on one page: would you stop for it two metres away? It needs one idea, one large picture or shape, "
           "very large type, and colours chosen for the subject. " + _REMEMBERED,
    "game": "You are a demanding game artist reviewing pictures of a game in the order they were taken. "
            "Judge the title screen, how clearly the player, enemies and threats stand out, empty space, overlapping or "
            "unreadable text, and how rich the scene looks. ",
    "mac": "You are a demanding Mac app designer reviewing an app's windows, each in light and in dark. "
           "Judge cut-off labels, alignment, spacing, hierarchy, contrast in both, and whether it looks at home on a Mac. "
           "The pictures leave out title bars, and a menu-bar panel never has one, so don't ask for one. "
           "macOS itself draws disabled buttons pale and segmented pickers grey: those aren't faults either. ",
    "image": "You are a demanding graphic designer reviewing one picture. "
             "Judge composition, clipped or overlapping parts, contrast, legibility at a small size, and colour, and whether it was made "
             "for this subject or could stand for anything. ",
}
KINDS = {".pptx": "deck", ".docx": "doc", ".xlsx": "sheet", ".xlsm": "sheet", ".pdf": "pdf"}
UNIT = {"deck": "slide", "doc": "page", "sheet": "page", "web": "picture", "pdf": "page", "game": "picture", "mac": "window", "image": "area"}


def _safe(path: str, root) -> Path:
    from .office.deck import safe
    return safe(path, root)


def collect(path: str, root, actions: list | None = None, where: dict | None = None) -> tuple[str, list[Path], str]:
    """(type, pictures, a note on what they show) for anything people look at; renders it when no fresh pictures exist.
    where: how to reach an app that its own server shows (preview.Preview.where)."""
    from . import appcheck, macshot
    if where:
        return appcheck.look(path, root, actions, **where)
    if macshot.package(path, root):
        r = macshot.shoot(path, root)
        if not r["ok"]:
            raise ValueError(" ".join(r["problems"]) + (f" It said: {r['output'][-300:]}" if r["output"] else ""))
        return "mac", [Path(r["screenshot"])], " ".join(r["problems"])
    p = _safe(path, root)
    if not p.is_file():
        raise ValueError(f"not found: {path}")
    ext = p.suffix.lower()
    if ext in (".png", ".jpg", ".jpeg", ".webp"):
        return "web", [p], ""
    if ext == ".svg":
        return "image", [appcheck.drawing(p, root)], ""
    if ext in (".html", ".htm"):
        return appcheck.look(str(p), root, actions)
    from .office import deck, renderer
    kind = KINDS.get(ext)
    if not kind:
        raise ValueError("path must be a .pptx, .docx, .xlsx, .pdf, .html, .svg, .png or .jpg, or a Mac app's folder")
    outdir = deck.render_dir(p, root)
    mt = p.stat().st_mtime
    key = lambda q: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", q.name)]
    pngs = sorted((q for q in outdir.glob("*.png") if q.stat().st_mtime > mt), key=key) if outdir.is_dir() else []
    if not pngs:
        pngs = [Path(x) for x in renderer(ext)[1](str(p), root).get("pngs") or []]
    if not pngs:
        raise ValueError("render produced no images")
    return kind, pngs, ""


def encode(p: Path) -> str:
    from PIL import Image
    with Image.open(p) as im:
        im = im.convert("RGB")
        if im.width > MAX_W:
            im = im.resize((MAX_W, round(im.height * MAX_W / im.width)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


ASKED = ("\nThe person who will use it asked for this, in their own words, oldest first:\n{asks}\n"
         "First go through what they asked for that can be seen in the pictures, at most 8 lines, one each: \"Asked: ... -> yes\" or "
         "\"Asked: ... -> no: what's wrong -> concrete fix\". Leave out what a picture can't show. Then, on new lines, the review. ")
REFS = ("The first {n} picture{s} {are} theirs, a reference and not the work: don't review {it}, but say under \"Asked\" where the work "
        "differs from {it} in layout, colour, type or content. ")


def build_body(kind: str, images: list[str], focus: str | None, m: dict, note: str = "", asks: str = "", refs: int = 0) -> dict:
    text = PROMPTS[kind] + (note + " " if note else "")
    if refs:
        one = refs == 1
        text += REFS.format(n=refs, s="" if one else "s", are="is" if one else "are", it="it" if one else "them")
    text += (ASKED.format(asks=asks) if asks else "") + _FORMAT.format(unit=UNIT[kind])
    if focus:
        text += f" Pay extra attention to: {focus[:300]}"
    content = [{"type": "text", "text": text}] + [{"type": "image_url", "image_url": {"url": u}} for u in images]
    return {**(m.get("sampling") or {}), "model": m["id"], "messages": [{"role": "user", "content": content}], "stream": False,
            "reasoning_effort": "low", "max_tokens": 4000}


def score(text: str) -> str | None:
    m = re.search(r"Overall:\s*([\d.]+)\s*/\s*5", text)
    return m.group(1) if m else None


async def ask(text: str, images: list[str], model: str | None = None, max_tokens: int = 1500, timeout: int = 60) -> str:
    """One short question about some pictures (data URLs). Raises ValueError when the model can't be asked."""
    m = await models.up(model)
    body = {**(m.get("sampling") or {}), "model": m["id"], "stream": False, "reasoning_effort": "low", "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": [{"type": "text", "text": text}] + [{"type": "image_url", "image_url": {"url": u}} for u in images]}]}
    try:
        if m.get("cloud"):
            return await cloud.complete(m, body["messages"], max_tokens=max_tokens, timeout=timeout)
        with models.using(m):
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as s, s.post(m["url"].rstrip("/") + "/chat/completions", json=body) as r:
                return ((await r.json(content_type=None))["choices"][0]["message"].get("content") or "").strip()
    except (cloud.CloudError, asyncio.TimeoutError, aiohttp.ClientError, KeyError, IndexError, TypeError) as e:
        raise ValueError(f"the model couldn't look: {type(e).__name__}")


async def review(path: str, root, focus: str | None = None, upstream: str | None = None, model: str | None = None,
                 actions: list | None = None, asks: str = "", refs: list | None = None, where: dict | None = None) -> dict:
    """asks: what the user wants, in their words. refs: pictures they attached to show what they mean."""
    import asyncio
    t0 = time.monotonic()
    kind, pngs, note = await asyncio.to_thread(collect, path, root, actions, where)
    total, pngs = len(pngs), pngs[:MAX_IMAGES]
    refs = [q for q in map(Path, refs or []) if q.resolve() not in {x.resolve() for x in pngs}][-MAX_REFS:]
    images = await asyncio.to_thread(lambda: [encode(p) for p in [*refs, *pngs]])
    m = await models.up(model)
    body = build_body(kind, images, focus, m, note, asks, len(refs))
    seen = {"images": len(pngs), "of": total, "pictures": [str(x) for x in pngs], "type": kind}
    if m.get("cloud"):
        try:
            text = await cloud.complete(m, body["messages"], max_tokens=body["max_tokens"], timeout=TIMEOUT_S)
        except cloud.CloudError as e:
            raise ValueError(str(e))
        if not text:
            raise ValueError("model returned no review")
        return {**seen, "review": text[:CAP], "score": score(text), "seconds": round(time.monotonic() - t0, 1)}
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
    return {**seen, "review": text[:CAP], "score": score(text), "seconds": round(time.monotonic() - t0, 1)}
