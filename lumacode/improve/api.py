"""The routes of the Self-Improvement page. The page shows what the record says; the owner's clicks end up in work.py."""
from __future__ import annotations

import logging
import re
import time

from aiohttp import web

from .. import models
from . import live, when
from .store import FORTNIGHT, MODES, alike, areas

log = logging.getLogger("lumacode.improve")
WORDS = {  # what an idea typed by the owner is about; nothing found means the harness itself
    "design": "design designs taste beautiful pretty colour colors colours layout spacing typography style landing website",
    "output": "deck decks slide slides ppt pptx powerpoint document documents docs docx word email emails memo writing draft report pdf excel sheet",
    "speed": "fast faster slow slower speed quick quicker wait waiting latency seconds",
    "cache": "cache cached caching prompt tokens context",
    "code": "code refactor function functions docstring docstrings documentation module tests readme",
    "fixes": "bug bugs broken breaks crash crashes error errors fails wrong fix doesn't",
}


def area_of(text: str) -> str:
    said = set(re.findall(r"[a-z']+", text.lower()))
    best = max(WORDS, key=lambda a: len(said & set(WORDS[a].split())))
    return best if said & set(WORDS[best].split()) else "ux"


def worked(d: dict, began: float = 0) -> list[list[float]]:
    """The stretches of the last 24 hours it worked, oldest first; those less than 5 minutes apart are one. `began`: it's working now, since then."""
    out, now = [], time.time()
    rows = [*d["spent"], *([[now, "", (now - began) / 60]] if began else [])]
    for end, _, m in sorted((x for x in rows if x[0] > now - 86400), key=lambda x: x[0]):
        if out and end - m * 60 - out[-1][1] < 300:
            out[-1][1] = end
        else:
            out.append([end - m * 60, end])
    return out


def log(d: dict) -> list[dict]:
    """What happened in the last 24 hours, oldest first."""
    rows = [{"t": c["landed"], "kind": "live", "title": c["title"]} for c in d["changes"] if c["state"] in ("live", "undone", "returned")]
    rows += [{"t": q["created"], "kind": "asked", "title": q["title"]} for q in d["questions"]]
    rows += [{"t": x.get("closed", 0), "kind": "dropped", "title": x["title"]} for x in d["ideas"] if x["status"] == "dropped"]
    return sorted((r for r in rows if r["t"] > time.time() - 86400), key=lambda r: r["t"])


def view(me) -> dict:
    """Everything the page shows."""
    b, d, every = me.book, me.book.d, areas()
    live_now = [c for c in d["changes"] if c["state"] in ("live", "undone", "returned")]
    pick = lambda row, *keys: {k: row.get(k) for k in keys}
    ideas = {x["id"]: x for x in d["ideas"]}
    spent = lambda a: round(sum(m for t, area, m in d["spent"] if area == a and t > time.time() - FORTNIGHT))
    rec = d.get("tonight")
    closed = sorted((x for x in d["ideas"] if x["status"] in ("dropped", "declined")), key=lambda x: -x.get("closed", 0))
    return {
        **me.state(), "now": me.now(), "effort": d["effort"], "effort_default": models.find(None).get("effort") or "medium",
        "gates": {"power": bool(me.power), "awake": bool(me.awake.p), "busy": me.others(), "away_min": when.quiet_needed(me.mode) // 60},
        "run": pick(rec, "started", "tried", "landed", "asked", "dropped") if rec and (me.working or rec["lines"]) else None,
        "plan": when.ahead(me.mode), "worked": worked(d, me.began if me.working else 0), "log": log(d), "window": dict(zip(("from", "to"), when.hours())), "folder": str(b.root),
        "questions": [pick(q, "id", "title", "area", "text", "why", "yes", "no", "made", "shots", "chat", "files", "lines", "created", "advice") for q in d["questions"]],
        "changes": [{**pick(c, "id", "title", "area", "what", "proof", "measures", "state", "landed", "chat", "shots"), "about": c.get("about") or (ideas.get(c["idea"]) or {}).get("why") or ""}
                    for c in sorted(live_now, key=lambda c: -c["landed"])[:60]],
        "ideas": [pick(x, "id", "title", "area", "why", "source", "links", "next") for x in b.open_ideas()],
        "dropped": [{**pick(x, "id", "title", "area"), "why": (x["notes"] or [""])[-1], "ts": x.get("closed", 0)} for x in closed[:40]],
        "areas": [{"id": a, "name": v["name"], "goal": v["goal"], "minutes": spent(a), "live": sum(c["area"] == a and c["state"] == "live" for c in d["changes"]),
                   "tried": sum(x["area"] == a and x["status"] not in ("open", "waiting") for x in d["ideas"]),
                   "lessons": sum(x.startswith("- ") for x in b.lessons(a).splitlines())} for a, v in every.items()],
        "nights": d["nights"][:30]}


def add_routes(r: web.RouteTableDef, daemon) -> None:
    def route(method: str, path: str):
        """A handler that gets the engine and the request's body, and whose refusals reach the page as words."""
        def wrap(fn):
            async def handler(req):
                me = getattr(daemon, "self_work", None)
                if not me:
                    return web.json_response({"error": "LumaCode is still starting."}, status=503)
                body = {}
                if method == "post" and req.can_read_body:
                    try:
                        body = await req.json()
                    except ValueError:
                        body = None
                    if not isinstance(body, dict):
                        return web.json_response({"error": "That request couldn't be read."}, status=400)
                try:
                    out = await fn(me, req, body)
                except (live.CantNow, ValueError) as e:
                    return web.json_response({"error": str(e)}, status=409)
                except LookupError as e:
                    return web.json_response({"error": str(e.args[0])}, status=404)
                return out if isinstance(out, web.StreamResponse) else web.json_response(out)
            return getattr(r, method)(path)(handler)
        return wrap

    def get(me, kind: str, req) -> dict:
        x = me.book.find(kind, req.match_info["id"])
        if not x:
            raise LookupError("That isn't on the list any more.")
        return x

    @route("get", "/self")
    async def show(me, req, body):
        return view(me)

    @route("post", "/self")
    async def switch(me, req, body):
        mode, effort = body.get("mode", ("nights" if body["on"] else "off") if "on" in body else None), body.get("effort")
        if mode is None and effort is None:
            raise ValueError("Say a mode or an effort.")
        if mode is not None and mode not in MODES:
            raise ValueError("That isn't a mode.")
        if effort is not None:
            me.set_effort(effort)
        if mode is not None:
            await me.switch(mode)
        return view(me)

    @route("post", "/self/ideas")
    async def suggest(me, req, body):
        text = " ".join(str(body.get("text") or "").split())[:900]
        if len(text) < 8:
            raise ValueError("Say a little more, so it knows what to do.")
        title = text if len(text) <= 90 else re.split(r"(?<=[.!?:;,]) ", text)[0][:90]
        area, made = area_of(text), None
        if old := next((x for x in me.book.d["ideas"] if alike(title, x["title"]) and (x["area"] == area or x["status"] == "open")), None):
            if old["status"] == "live":
                raise ValueError(f"That's already done: {old['title']}")
            if old["status"] == "waiting":
                raise ValueError(f"That's waiting for your answer: {old['title']}")
            old.update(status="open", tries=0, next=True, source="you", what=text)
            me.book.save()
        else:
            made = me.book.add_idea(title, area, "The owner asked for it.", text, "you", gain=5, sure=4, effort=2, next=True)
        if (t := me.book.d.get("tonight")) and t.get("finished") == "empty":
            del t["finished"]
            me.book.save()
        return {"idea": (made or old)["id"]}

    @route("post", "/self/ideas/{id}")
    async def change_idea(me, req, body):
        x = get(me, "ideas", req)
        if x["status"] != "open":
            raise ValueError("It isn't open any more.")
        if body.get("do") == "next":
            x["next"] = not x["next"]
            me.book.save()
        elif body.get("do") == "drop":
            me.book.close(x, "declined", "The owner took it off the list.")
        else:
            raise ValueError("That isn't something an idea can do.")
        return {"ok": True}

    @route("post", "/self/questions/{id}")
    async def answer(me, req, body):
        q = get(me, "questions", req)
        if body.get("answer") not in ("yes", "no"):
            raise ValueError("The answer has to be yes or no.")
        await me.answer(q, body["answer"] == "yes", " ".join(str(body.get("note") or "").split())[:500])
        return {"ok": True}

    @route("post", "/self/changes/{id}/undo")
    async def undo(me, req, body):
        await me.undo(get(me, "changes", req))
        return {"ok": True}

    @route("get", "/self/lessons/{area}")
    async def lessons(me, req, body):
        a = req.match_info["area"]
        if a not in areas():
            raise LookupError("There's no such area.")
        return {"name": areas()[a]["name"], "text": me.book.lessons(a)}

    @route("get", "/self/shots/{name}")
    async def shot(me, req, body):
        n = req.match_info["name"]
        p = me.book.shots / n
        if not re.fullmatch(r"[\w-]+\.png", n) or not p.is_file():
            raise LookupError("That picture is gone.")
        return web.Response(body=p.read_bytes(), content_type="image/png")
