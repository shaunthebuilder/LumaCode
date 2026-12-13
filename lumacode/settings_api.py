"""The Settings screen's routes for cloud models, web search and the browser. No reply ever holds a key, only its last 4 characters."""
from __future__ import annotations

import asyncio
import re

import aiohttp
from aiohttp import web

from . import cloud, crafts, keys, web as search

SEARCH = "tavily"  # the search key's name in the Keychain, so no service may use it as an id
_SHOWN = ("id", "name", "url", "format", "models")


class Bad(Exception):
    """Something to tell the user, in plain words."""


def _slug(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32].strip("-") or "service"
    sid, n = base, 2
    while sid in taken:
        sid, n = f"{base}-{n}", n + 1
    return sid


def _find(sid: str) -> dict:
    for s in cloud.services():
        if s["id"] == sid:
            return s
    raise Bad("That service isn't in Settings any more.")


def _cloud_view(**extra) -> dict:
    return {"presets": [{"id": i, **{k: p[k] for k in ("name", "url", "format")}} for i, p in cloud.PRESETS.items()],
            "services": [{**{k: s.get(k) for k in _SHOWN}, "models": s.get("models") or [], "hint": keys.hint(s["id"])}
                         for s in cloud.services()], **extra}


def _search_view() -> dict:
    source, used = search.tavily_source(), None
    if source:
        try:
            used = search.usage()
        except Exception:  # the count is a nicety: the key still shows without it
            pass
    return {"source": source, "hint": keys.hint(SEARCH) if source == "settings" else None, "usage": used}


async def _body(req) -> dict:
    try:
        b = await req.json()
    except (ValueError, UnicodeDecodeError):
        b = None
    if not isinstance(b, dict):
        raise Bad("That request couldn't be read.")
    return b


def _text(b: dict, name: str, missing: str) -> str:
    v = b.get(name)
    if not isinstance(v, str) or not v.strip():
        raise Bad(missing)
    return v.strip()


def _key(b: dict) -> str:
    k = _text(b, "key", "Paste a key first.")
    if not re.fullmatch(r"[!-~]{8,512}", k):  # anything else can't go in a request header
        raise Bad("That doesn't look like a key. Check it and try again.")
    return k


def _put(name: str, key: str) -> None:
    try:
        keys.put(name, key)
    except ValueError as e:
        m = str(e)
        raise Bad(m[:1].upper() + m[1:].rstrip(".") + ".") from None


def add_routes(r: web.RouteTableDef, daemon) -> None:
    lock = asyncio.Lock()  # one change at a time, so two saves can't undo each other

    def route(method: str, path: str):
        def wrap(fn):
            async def handler(req):
                try:
                    return web.json_response(await fn(req))
                except (Bad, cloud.CloudError) as e:
                    msg = str(e)
                except (asyncio.TimeoutError, aiohttp.ClientError):
                    msg = "The service didn't answer. Check the address and your connection."
                return web.json_response({"error": msg}, status=400)
            r.route(method, path)(handler)
            return fn
        return wrap

    async def view(**extra) -> dict:
        return await asyncio.to_thread(_cloud_view, **extra)

    # ---- cloud models
    @route("GET", "/cloud")
    async def cloud_get(req):
        return await view()

    @route("POST", "/cloud/services")
    async def service_add(req):
        b = await _body(req)
        if b.get("preset") is not None:
            sid = b["preset"]
            if not isinstance(sid, str) or sid not in cloud.PRESETS:
                raise Bad("LumaCode doesn't know that service.")
            s = {"id": sid, **{k: cloud.PRESETS[sid][k] for k in ("name", "url", "format")}, "models": []}
        else:
            s = {"id": "", "name": " ".join(_text(b, "name", "Give the service a name.").split())[:40],
                 "url": _text(b, "url", "Add the service's address.").rstrip("/"), "format": b.get("format") or "openai", "models": []}
        key = _key(b)
        async with lock:
            have = {x["id"] for x in cloud.services()}
            s["id"] = s["id"] or _slug(s["name"], have | set(cloud.PRESETS) | {SEARCH})
            if s["id"] in have:
                raise Bad(f"{s['name']} is already added.")
            wrong = cloud.valid(s)
            if wrong:
                raise Bad(wrong)
            await cloud.available(s, key=key)  # raises when the key is refused, before anything is saved
            await asyncio.to_thread(_put, s["id"], key)
            cloud.save([*cloud.services(), s])
        return await view(added=s["id"])

    @route("POST", "/cloud/services/{id}/key")
    async def service_key(req):
        key = _key(await _body(req))
        async with lock:
            s = _find(req.match_info["id"])
            await cloud.available(s, key=key)
            await asyncio.to_thread(_put, s["id"], key)
        return await view()

    @route("DELETE", "/cloud/services/{id}")
    async def service_remove(req):
        async with lock:
            sid = _find(req.match_info["id"])["id"]
            await asyncio.to_thread(keys.drop, sid)
            cloud.save([x for x in cloud.services() if x["id"] != sid])
        return await view()

    @route("GET", "/cloud/services/{id}/available")
    async def service_available(req):
        return {"models": await cloud.available(_find(req.match_info["id"]))}

    @route("POST", "/cloud/services/{id}/models")
    async def service_models(req):
        want = (await _body(req)).get("models")
        want = [m.get("id") if isinstance(m, dict) else m for m in want] if isinstance(want, list) else None
        if want is None or not all(isinstance(i, str) and i for i in want):
            raise Bad("Pick models from the list.")
        want = list(dict.fromkeys(want))
        async with lock:
            s = _find(req.match_info["id"])
            known = {m["id"]: m for m in s.get("models") or []}
            if any(i not in known for i in want):  # the service says what a model can do, not the page
                known = {**{m["id"]: m for m in await cloud.available(s)}, **known}
            gone = next((i for i in want if i not in known), None)
            if gone:
                raise Bad(f"{s['name']} has no model called {gone[:80]}.")
            cloud.save([{**x, "models": [known[i] for i in want]} if x["id"] == s["id"] else x for x in cloud.services()])
        return await view()

    @route("POST", "/cloud/services/{id}/test")
    async def service_test(req):
        model = _text(await _body(req), "model", "Pick a model to test.")
        s = _find(req.match_info["id"])
        entry = next((e for e in cloud.entries() if e["service"] == s["id"] and e["model"] == model), None)
        if not entry:
            raise Bad("Add that model first.")
        # room for a model that thinks before it answers
        await cloud.complete(entry, [{"role": "user", "content": "Reply with OK."}], max_tokens=256)
        return {"ok": True}

    # ---- web search
    @route("GET", "/search-key")
    async def search_get(req):
        return await asyncio.to_thread(_search_view)

    @route("POST", "/search-key")
    async def search_set(req):
        key = _key(await _body(req))

        def swap():
            old = keys.get(SEARCH)
            _put(SEARCH, key)
            try:
                used = search.usage()  # asks Tavily with the saved key, so a key that fails is taken out again
            except Exception:
                used = None
            if not used:
                keys.put(SEARCH, old) if old else keys.drop(SEARCH)
                raise Bad("Tavily didn't accept that key, or couldn't be reached. Nothing was changed.")
            return {"source": search.tavily_source(), "hint": keys.hint(SEARCH), "usage": used}
        async with lock:
            return await asyncio.to_thread(swap)

    @route("DELETE", "/search-key")
    async def search_drop(req):
        async with lock:
            await asyncio.to_thread(keys.drop, SEARCH)
        return await asyncio.to_thread(_search_view)

    # ---- browser
    def browser_view() -> dict:
        b = crafts.load_settings().get("browser")
        return {**(daemon.browser.status() or {}), "enabled": isinstance(b, dict) and b.get("signed_in") is True}

    def browser_route(path: str, call):
        @route("POST", path)
        async def go(req):
            try:
                await call()
            except (RuntimeError, ValueError, OSError) as e:
                raise Bad(str(e) or "The browser didn't respond.") from None
            return browser_view()

    @route("GET", "/browser")
    async def browser_get(req):
        return browser_view()

    browser_route("/browser/signin", lambda: daemon.browser.signin())
    browser_route("/browser/done", lambda: daemon.browser.signin_done())
    browser_route("/browser/clear", lambda: daemon.browser.clear())

    @route("POST", "/browser/enabled")
    async def browser_enabled(req):
        on = (await _body(req)).get("on")
        if not isinstance(on, bool):
            raise Bad("The switch is either on or off.")
        async with lock:
            d = crafts.load_settings()
            old = d.get("browser")
            d["browser"] = {**(old if isinstance(old, dict) else {}), "signed_in": on}
            crafts.save_settings(d)
        return browser_view()
