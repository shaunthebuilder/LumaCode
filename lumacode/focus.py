"""Text helpers for the focus card (gateway.build_card)."""
from __future__ import annotations


def est_tokens(text: str) -> int:
    """Conservative estimate: max of chars/3.2 and words*1.4 (Qwen BPE runs ~4 chars/token)."""
    return max(int(len(text) / 3.2) + 1, int(len(text.split()) * 1.4) + 1)


def _clip(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 3].rstrip() + "..."
