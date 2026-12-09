"""Per-kind tool allow-lists, {{TOOLS}} rendering, and the daemon-side HTTP MCP server
(served by the gateway at :7789/s/{sid}/mcp) with update_plan and remember."""
from __future__ import annotations

import os
import platform
import time
from pathlib import Path

from . import memory

KINDS = ("write", "build", "research")
_WRITE = ["read_file", "write_file", "edit", "glob", "run_shell_command", "skill"]
ALLOW = {
    "write": _WRITE,
    "build": _WRITE + ["grep_search"],
    "research": ["read_file", "write_file", "glob", "grep_search", "skill"],
}
MCP_NAME = "luma"
# 0.29.7 built-ins (core + deferred seen live); everything outside a kind's allow-list is excluded
BUILTINS = ["edit", "enter_plan_mode", "exit_plan_mode", "glob", "grep_search", "read_file", "run_shell_command",
            "skill", "tool_call", "tool_search", "write_file", "agent", "enter_worktree", "exit_worktree", "get_goal",
            "list_agents", "record_artifact", "report_findings", "send_message", "task_stop", "update_goal",
            "web_fetch", "web_search", "todo_write", "ask_user_question", "save_memory", "list_directory",
            "read_many_files", "exec", "lsp", "cron_create", "cron_list", "cron_delete"]


def excluded(kind: str) -> list[str]:
    return [t for t in BUILTINS if t not in ALLOW[kind]]


def core(kind: str) -> list[str]:
    return ALLOW[kind] + [f"mcp__{MCP_NAME}__{t}" for t in MCP_TOOLS] + MCP_TOOLS
MCP_TOOLS = ["update_plan", "remember"]
HINTS = {
    "read_file": "read a file (absolute path); read before you edit.",
    "write_file": "create or overwrite a whole file (absolute path).",
    "edit": "replace an exact old_string with new_string in a file; copy old_string exactly.",
    "glob": "find files by name pattern.",
    "grep_search": "search file contents by regex.",
    "run_shell_command": "run a non-interactive shell command in the project folder.",
    "skill": "load a named skill's instructions.",
    "update_plan": "record your step list for multi-step work; mark one step in_progress, update as you go.",
    "remember": "propose one durable fact (state section + one line) for later sessions.",
}
PROMPTS = Path(__file__).resolve().parent.parent / "prompts"


def kind_of(k: str | None) -> str:
    k = (k or "build").lower()
    if k not in KINDS:
        raise ValueError(f"unknown kind {k!r}; use one of {', '.join(KINDS)}")
    return k


def render_tools(kind: str) -> str:
    return "\n".join(f"- {t}: {HINTS[t]}" for t in ALLOW[kind] + MCP_TOOLS)


def render_prompt(kind: str) -> str:
    return (PROMPTS / f"{kind}.md").read_text().replace("{{TOOLS}}", render_tools(kind))


def startup_line(project: str, limit: int = 30) -> str:
    try:
        names = sorted(n for n in os.listdir(project) if n not in (".luma", ".DS_Store"))
    except OSError:
        names = []
    more = f" (+{len(names) - limit} more)" if len(names) > limit else ""
    return (f"Date {time.strftime('%Y-%m-%d')}; macOS {platform.mac_ver()[0] or '?'}; project folder {project}; "
            f"top-level: {', '.join(names[:limit]) or '(empty)'}{more}\n")


TOOL_DEFS = [
    {"name": "update_plan", "description": HINTS["update_plan"],
     "inputSchema": {"type": "object", "required": ["items"], "properties": {"items": {
         "type": "array", "items": {"type": "object", "required": ["step", "status"], "properties": {
             "step": {"type": "string"},
             "status": {"type": "string", "enum": ["pending", "in_progress", "completed"]}}}}}}},
    {"name": "remember", "description": HINTS["remember"],
     "inputSchema": {"type": "object", "required": ["section", "line"], "properties": {
         "section": {"type": "string", "description": "state.md section, e.g. Decisions, Next, Facts"},
         "line": {"type": "string", "description": "one line, no newlines"}}}},
]


def _plan_items(args: dict) -> list[dict]:
    items = args.get("items")
    if not isinstance(items, list) or not items or len(items) > 30:
        raise ValueError("items must be a non-empty list of at most 30 steps")
    out = []
    for it in items:
        if not isinstance(it, dict) or not isinstance(it.get("step"), str) or not it["step"].strip() \
                or it.get("status") not in ("pending", "in_progress", "completed"):
            raise ValueError("each item needs step (text) and status pending|in_progress|completed")
        out.append({"content": it["step"].strip()[:200], "status": it["status"]})
    return out


async def handle(sess, msg: dict) -> dict | None:
    """One JSON-RPC message. `sess` needs .meta['dir'], .plan and async .emit(kind, data)."""
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:
        return None  # notification
    def ok(res): return {"jsonrpc": "2.0", "id": mid, "result": res}
    if method == "initialize":
        pv = (msg.get("params") or {}).get("protocolVersion") or "2025-03-26"
        return ok({"protocolVersion": pv, "capabilities": {"tools": {}},
                   "serverInfo": {"name": MCP_NAME, "version": "1"}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        ev = getattr(sess, "mcp_ready", None)
        if ev is not None:
            ev.set()  # Qwen Code has our tools; the first prompt may go
        return ok({"tools": TOOL_DEFS})
    if method == "tools/call":
        p = msg.get("params") or {}
        name, args = p.get("name"), p.get("arguments") or {}
        try:
            if name == "update_plan":
                sess.plan = _plan_items(args)
                await sess.emit("plan", {"entries": sess.plan, "source": "update_plan"})
                text = "plan recorded"
            elif name == "remember":
                if not isinstance(args.get("section"), str) or not isinstance(args.get("line"), str):
                    raise ValueError("section and line must be text")
                r = memory.propose(sess.meta["dir"], args["section"], args["line"])
                text = r.get("message") or f"proposed ({r.get('status')})"
            else:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {name}"}}
        except ValueError as e:
            return ok({"content": [{"type": "text", "text": f"rejected: {e}"}], "isError": True})
        return ok({"content": [{"type": "text", "text": text}], "isError": False})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
