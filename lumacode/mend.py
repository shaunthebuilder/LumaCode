"""Corrections to an answer that's already on your screen.

A check looks at finished work. What it finds is usually a date or a sentence, so the model sends back only the words that
change and LumaCode puts them in place. The answer is never written a second time: a small model that is asked for "the whole
corrected answer" writes a different one, with new mistakes, and you read it all again."""
from __future__ import annotations

import re

STANDS = "The answer above stands."
FORM = ("Your answer is on the user's screen and stays there, so never write it again, whole or in part. Send only the words that change, each change as\n"
        "<<<<\nthe words to replace, copied exactly from your answer, just enough of them to be found once\n====\nthe new words\n>>>>\n"
        "To take words out, leave the part under ==== empty; for a long passage give its first and last few words with ... between them. "
        "To add a line at the end, leave the part above ==== empty. Write nothing outside these blocks. "
        f"If no words need to change, reply only: {STANDS}")
_BLOCK = re.compile(r"^[ \t]*<{2,}[^\n]*\n(.*?)^[ \t]*={3,}[ \t]*\n(.*?)^[ \t]*>{2,}", re.S | re.M)  # a small model miscounts the signs
_SAME = {"'": "['‘’]", "’": "['‘’]", "‘": "['‘’]", '"': '["“”]', "“": '["“”]', "”": '["“”]', "-": "[-‑–—]", "–": "[-‑–—]", "—": "[-‑–—]"}


def stands(text: str) -> bool:
    return bool(re.search(r"\banswer (?:above )?stands\b", text, re.I)) and len(text) < 200


def blocks(said: str) -> list[tuple[str, str]]:
    """The changes in what the model said: (old words, new words)."""
    return [(a.strip("\n"), b.strip("\n")) for a, b in _BLOCK.findall(said) if a.strip() or b.strip()]


def _find(text: str, old: str) -> tuple[int, int] | None:
    """Where old is in text, when it's there exactly once: as written, or else with other spacing, quotes or dashes, or a "..." gap."""
    if (n := text.count(old)) == 1:
        return (i := text.index(old)), i + len(old)
    if n:
        return None
    parts = [r"\s+".join("".join(_SAME.get(c) or re.escape(c) for c in w) for w in p.split())
             for p in re.split(r"(?:^|(?<=\s))(?:\.\.\.|…)(?=\s|$)", old) if p.strip()]
    hits = list(re.finditer(r"[\s\S]*?".join(parts), text)) if parts else []
    return hits[0].span() if len(hits) == 1 else None


def apply(text: str, changes: list[tuple[str, str]]) -> tuple[str, list[tuple[str, str]], list[tuple[str, str]]]:
    """(the text with the changes in it, the ones made with the words they really replaced, the ones whose place wasn't found)."""
    made, lost = [], []
    for old, new in changes:
        if not old.strip():
            text, was = text.rstrip() + "\n\n" + new.strip(), ""
        elif at := _find(text, old):
            was, before, after = text[at[0]:at[1]], text[:at[0]], text[at[1]:]
            if not new.strip() and before[-1:] in ("", " ", "\n"):  # taken out: no double space or hole left behind
                after = after.lstrip(" ")
            text = before + new + after
            if not new.strip():
                text = re.sub(r"\n{3,}", "\n\n", text).strip()
        else:
            lost.append((old, new))
            continue
        if was != new:
            made.append((was, new))
    return text, made, lost
