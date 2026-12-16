"""What the numbers say about LumaCode: how it did in real use, and the state of its own code.

Only counts, times and the names of errors are read out of the owner's chats, never a word of what was said: these lines
end up in plans for code that may be published."""
from __future__ import annotations

import ast
import json
import re
import statistics
import time
from collections import Counter
from pathlib import Path

from ..config import SESSIONS

DAYS = 14
ERROR = re.compile(r"\b(?:[A-Z][a-z]+)+(?:Error|Exception)\b|command not found|Operation not permitted|No such file|[Pp]ermission denied|timed out|old_string|not unique")
LONG = 60   # lines from which a function counts as long


def _events(path: Path):
    with open(path, errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict):
                yield e


def real_use(sessions: Path = SESSIONS, days: int = DAYS) -> dict:
    """Numbers from the owner's own chats of the last two weeks."""
    since, calls, failed, why, ends, notices = time.time() - days * 86400, [], Counter(), Counter(), Counter(), Counter()
    tools = turns = chats = 0
    for p in sessions.glob("*/events.jsonl"):
        try:
            meta = json.loads((p.parent / "meta.json").read_text())
            if p.stat().st_mtime < since or meta.get("self") or str(meta.get("title", "")).startswith("battery "):
                continue
        except (OSError, ValueError):
            continue
        chats += 1
        names: dict[str, str] = {}
        for e in _events(p):
            t, u = e.get("type"), e.get("update") or {}
            if t == "model_call" and e.get("prompt_tokens"):
                calls.append(e)
            elif t == "turn_end":
                turns += 1
                ends[e.get("stopReason")] += 1
            elif t in ("error", "parked", "sent_back"):
                ends[t] += 1
            elif t == "notice":
                if re.search(r"repeat|stuck|same|thinking|retry|again", str(e.get("text")), re.I):
                    notices["told to move on or tried again"] += 1
            elif u.get("sessionUpdate") in ("tool_call", "tool_call_update"):
                i = u.get("toolCallId")
                tools += u["sessionUpdate"] == "tool_call"
                names[i] = (u.get("_meta") or {}).get("toolName") or names.get(i) or "?"
                if u.get("status") == "failed":
                    failed[names[i]] += 1
                    for m in set(ERROR.findall(json.dumps(u.get("content") or u.get("rawOutput") or ""))):
                        why[f"{names[i]}: {m}"] += 1
    if not calls:
        return {"chats": chats, "calls": 0}
    q = lambda k, p: round(sorted(c.get(k) or 0 for c in calls)[min(len(calls) - 1, int(len(calls) * p))], 1)
    prompt, out = sum(c["prompt_tokens"] for c in calls), sum(c.get("completion_tokens") or 0 for c in calls)
    return {"chats": chats, "turns": turns, "calls": len(calls), "calls_a_turn": round(len(calls) / max(1, turns), 1),
            "first_word_median_s": q("ttft_s", 0.5), "first_word_slowest_tenth_s": q("ttft_s", 0.9),
            "tokens_a_second": round(statistics.median(c.get("decode_tok_s") or 0 for c in calls), 1),
            "served_from_cache": round(sum(c.get("cached_tokens") or 0 for c in calls) / prompt, 3),
            "read_again_a_call": round(sum(c.get("reread_tokens") or 0 for c in calls) / len(calls)),
            "thinking_share_of_output": round(sum(c.get("reasoning_tokens") or 0 for c in calls) / max(1, out), 2),
            "retries": sum(c.get("retries") or 0 for c in calls), "tool_calls": tools, "failed_tools": failed.most_common(8),
            "failed_why": why.most_common(8), "ends": dict(ends), "notices": dict(notices)}


def functions(path: Path) -> list[tuple[str, int, bool]]:
    """(name, lines, has a docstring) of every function in a Python file. A function inside another counts with it."""
    out = []

    def walk(node, prefix=""):
        for n in getattr(node, "body", []):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append((prefix + n.name, n.end_lineno - n.lineno + 1, bool(ast.get_docstring(n))))
            elif isinstance(n, ast.ClassDef):
                walk(n, n.name + ".")
    walk(ast.parse(path.read_text()))
    return out


def code_facts(code: Path) -> dict:
    """Plain facts about the code, for finding what to tidy and for showing that it got tidier."""
    files = sorted((code / "lumacode").rglob("*.py"))
    rows = [(str(p.relative_to(code)), n, size, doc) for p in files for n, size, doc in functions(p)]
    public = [r for r in rows if not r[1].split(".")[-1].startswith("_")]
    ui = sorted((code / "ui").glob("*.js"))
    return {"lines": sum(len(p.read_text().splitlines()) for p in [*files, *ui]), "longest": max((r[2] for r in rows), default=0),
            "lines_in_long_functions": sum(r[2] - LONG for r in rows if r[2] > LONG), "public_without_docstring": sum(not r[3] for r in public),
            "long": [f"{f} {n} ({size} lines)" for f, n, size, _ in sorted(rows, key=lambda r: -r[2])[:12]],
            "undocumented": [f"{f} {n}" for f, n, size, doc in sorted(public, key=lambda r: -r[2]) if not doc and size > 12][:12]}


def file_map(code: Path, globs: list[str], cap: int = 40) -> str:
    """The files an area lives in, each with its size and what it says about itself."""
    out = []
    for g in globs:
        for p in sorted(code.glob(g)):
            text = p.read_text(errors="replace")
            first = ""
            if p.suffix == ".py":
                first = ((ast.get_docstring(ast.parse(text)) or "").splitlines() or [""])[0]
            elif p.name == "SKILL.md":
                first = next((x[12:].strip() for x in text.splitlines() if x.startswith("description:")), "")
            row = f"{p.relative_to(code)} ({len(text.splitlines())} lines)" + (f": {first[:130]}" if first else "")
            if row not in out and p.name != "__init__.py" and "improve" not in p.parts:
                out.append(row)
    return "\n".join(out[:cap])


def told(area: str, code: Path, use: dict | None = None) -> str:
    """The numbers an area's plan should know, as lines of text."""
    use = use if use is not None else real_use()
    lines = []
    if area in ("speed", "cache", "ux", "fixes") and use.get("calls"):
        lines = [f"Last {DAYS} days of real use: {use['chats']} chats, {use['turns']} turns, {use['calls_a_turn']} model calls a turn.",
                 f"First word after {use['first_word_median_s']} s (median), {use['first_word_slowest_tenth_s']} s in the slowest tenth; {use['tokens_a_second']} tokens a second.",
                 f"{use['served_from_cache']:.0%} of prompt text came from the cache; {use['read_again_a_call']} tokens a call were read again that needn't have been.",
                 f"Thinking is {use['thinking_share_of_output']:.0%} of what the model writes."]
    if area in ("fixes", "ux", "output") and use.get("calls"):
        lines += [f"Failed tool calls, of {use['tool_calls']}: " + (", ".join(f"{n} {c}" for n, c in use["failed_tools"]) or "none") + "."]
        if use["failed_why"]:
            lines += ["With these errors: " + ", ".join(f"{n} ({c})" for n, c in use["failed_why"]) + "."]
        lines += ["How turns ended: " + ", ".join(f"{k} {v}" for k, v in use["ends"].items()) + "."]
    if area == "code":
        f = code_facts(code)
        lines = [f"{f['lines']} lines of code. {f['public_without_docstring']} public functions have no docstring.", "Longest functions: " + "; ".join(f["long"]),
                 "Large public functions without a docstring: " + "; ".join(f["undocumented"])]
    if area in ("cache", "speed", "output"):
        size = len((code / "prompts" / "task.md").read_text())
        lines += [f"The standing instructions (prompts/task.md) are {size} characters, about {size // 4} tokens, plus the tool descriptions."]
    return "\n".join(lines)
