"""Focus card appended to every prompt: goal, step, rules, budget. Under 120 tokens."""
from __future__ import annotations

MAX_TOKENS = 120
DEFAULT_RULES = ["No em dashes in prose.", "Stay inside the project folder.",
                 "Record durable facts with the remember tool, one line each."]


def est_tokens(text: str) -> int:
    """Conservative estimate: max of chars/3.2 and words*1.4 (Qwen BPE runs ~4 chars/token)."""
    return max(int(len(text) / 3.2) + 1, int(len(text.split()) * 1.4) + 1)


def _clip(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 3].rstrip() + "..."


def focus_card(goal: str, step: str, rules: list[str] | None = None, budget: str = "") -> str:
    rules = (rules or DEFAULT_RULES)[:3]
    if not any("em dash" in r.lower() for r in rules):
        rules = ["No em dashes in prose."] + rules[:2]
    glen, slen = 90, 70
    while True:
        card = ("\n\n[focus]\n"
                f"Goal: {_clip(goal, glen) or 'answer the request above'}\n"
                f"Step: {_clip(step, slen) or 'the request above'}\n"
                "Rules: " + " ".join(_clip(r, 60) for r in rules) + "\n"
                f"Budget: {_clip(budget, 50) or 'n/a'}\n[/focus]")
        if est_tokens(card) < MAX_TOKENS or glen <= 20:
            return card
        glen, slen = glen - 15, slen - 10
