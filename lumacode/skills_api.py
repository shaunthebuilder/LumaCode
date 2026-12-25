"""The Skills screen's routes: what is installed, what it can turn on, and the install, update, kinds, remove and hide clicks."""
from __future__ import annotations

from aiohttp import web

from . import crafts, mcp_http, skills


def list_of(daemon) -> tuple[list[dict], dict]:
    """Every skill LumaCode found or has installed: what it needs, whether it is on, and what it costs in tokens.
    Also the found skills by name, so a caller can install one by hand."""
    reg, hidden = skills.load_registry(), set(crafts.load_settings().get("hidden_skills") or [])
    found = {s.name: s for s in skills.discover(available=daemon.tools)}
    out = []
    for name in sorted(set(found) | set(reg)):
        s, e = found.get(name), reg.get(name, {})
        req = s.required if s else []
        out.append({"name": name, "source": s.source if s else e.get("source"),
                    "description": s.description if s else e.get("description", ""),
                    "verdict": s.verdict if s else "unknown", "missing": s.missing if s else [],
                    "kinds": e.get("kinds", []), "installed": name in reg,
                    "hidden": name in hidden and name not in reg,
                    "enabled": name in reg and bool(e.get("kinds")),
                    "allowed_kinds": [k for k in mcp_http.KINDS if not skills.kind_refusal(req, k, daemon.tools)],
                    "update_available": bool(s and e and e.get("source_hash") != s.hash),
                    "refused": {k: skills.kind_refusal(req, k, daemon.tools) for k in mcp_http.KINDS
                                if skills.kind_refusal(req, k, daemon.tools)},
                    "desc_tokens": s.desc_tokens if s else None, "body_tokens": s.body_tokens if s else None})
    return out, found


def add_routes(r: web.RouteTableDef, daemon) -> None:
    """GET /skills, and POST /skills/{name}/{action} for install, update, kinds, remove, hide and show."""

    @r.get("/skills")
    async def skills_ls(req):
        return web.json_response(list_of(daemon)[0])

    @r.post("/skills/{name}/{action}")
    async def skills_act(req):
        name, action = req.match_info["name"], req.match_info["action"]
        found = {s.name: s for s in skills.discover(available=daemon.tools)}
        try:
            if action == "kinds":
                b = await req.json()
                return web.json_response({"name": name, "kinds": skills.set_kinds(name, list(b.get("kinds") or []), available=daemon.tools)})
            if action == "remove":
                t = skills.remove(name)
                return web.json_response({"name": name, "trash": str(t) if t else None})
            if action in ("hide", "show"):  # the skill stays in Claude Code; it only leaves this list
                cur = crafts.load_settings()
                gone = set(cur.get("hidden_skills") or []) - {name} | ({name} if action == "hide" else set())
                crafts.save_settings({**cur, "hidden_skills": sorted(gone)})
                return web.json_response({"name": name, "hidden": action == "hide"})
            if action not in ("install", "update"):
                raise web.HTTPNotFound(text=f"unknown action {action}")
            if name not in found:
                raise ValueError(f"no skill named {name}")
            sk = found[name]
            if action == "install":
                return web.json_response({"name": name, "path": str(skills.install(sk, available=daemon.tools))})
            return web.json_response({"name": name, "updated": skills.update(sk, available=daemon.tools)})
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)