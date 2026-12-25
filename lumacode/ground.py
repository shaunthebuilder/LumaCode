"""Figures in what the model is sending that no source it had contains. The guides already say never invent a number;
this is the check behind that line, so the model hears which ones are missing instead of the owner finding them."""
from __future__ import annotations

import os
import re
from pathlib import Path

SKIP = {".git", ".venv", "node_modules", "__pycache__", ".build", ".luma", ".pytest_cache"}
TEXT = (".md", ".txt", ".csv", ".json")  # what a memo, deck or email is written from
CAP_FILES, CAP_BYTES, CAP_PAGES = 60, 300_000, 60_000

MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
SHORT = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
UNITS = {"k": 1e3, "m": 1e6, "bn": 1e9, "b": 1e9, "thousand": 1e3, "million": 1e6, "billion": 1e9}
PCT = ("%", "percent", "per cent")
NUM = re.compile(rf"(?<![\w.])(?:[$€£₹]\s*)?(\d[\d,]*(?:\.\d+)?)\s*({'|'.join(PCT + tuple(UNITS))})?\b", re.I)
DATE = re.compile(rf"\b(?:\d{{1,2}}\s+(?:{MONTHS}|{SHORT})(?:\s*,?\s*(?:20\d{{2}}|\d{{2}}))?"
                  rf"|(?:{MONTHS}|{SHORT})\s+(?:20\d{{2}}|\d{{2}})|(?:20\d{{2}}-\d{{2}}-\d{{2}}))\b", re.I)


def corpus(root, sess, skip=None) -> str:
    """What the model can point a figure back to: what the user wrote (the latest message, the goal, every message in the chat),
    the text files in the folder, the pages it read.
    `skip` is the spec being built: it must not ground its own figures."""
    meta = getattr(sess, "meta", {}) or {}
    try:
        from . import pursue
        said = pursue.asks(sess)
    except Exception:  # a stand-in session has no events file
        said = []
    parts = [str(meta.get("latest") or ""), str(meta.get("goal") or ""), " ".join(str(x) for x in said)[-CAP_PAGES:],
             " ".join(str(x) for x in (getattr(sess, "ground", None) or []))[:CAP_PAGES]]
    away = os.path.realpath(skip) if skip else ""
    files, seen, taken = [], 0, 0
    for d, dirs, names in os.walk(Path(root)):
        dirs[:] = [x for x in dirs if x not in SKIP]
        for n in names:
            p = Path(d) / n
            if p.suffix.lower() in TEXT and len(files) < CAP_FILES and os.path.realpath(p) != away:
                files.append(p)
    files.sort(key=lambda p: -p.stat().st_mtime)  # the brief the turn is working from is the newest
    for p in files:
        room = CAP_BYTES - seen
        if room < 200:
            break
        try:
            chunk = p.read_bytes()[:room]
            parts.append(chunk.decode("utf-8", "replace"))
            seen += len(chunk)
        except OSError:
            continue
    return "\n".join(parts)


def _vals(text: str) -> list[tuple[str, float]]:
    """Every number in text, scaled: 40,000 -> ('num', 40000.0), 18% -> ('pct', 18.0)."""
    out = []
    for m in NUM.finditer(text):
        unit = (m.group(2) or "").lower()
        v = float(m.group(1).replace(",", ""))
        out.append(("pct", v) if unit in PCT else ("num", v * UNITS.get(unit, 1)))
    return out


def figures(text: str) -> list[tuple[str, float, str]]:
    """The numbers and dates a reader takes as facts: anything with a unit, a per cent, 1000 and up, and named days.
    Small bare numbers are left alone: they are step counts and slide numbers, not claims."""
    dates = [(m.start(), m.end(), m.group(0)) for m in DATE.finditer(text)]
    hits = []
    for m in NUM.finditer(text):
        if any(a <= m.start() < b for a, b, _ in dates):
            continue  # the year in a date is not a second figure
        kind, v = _vals(m.group(0))[0]
        if kind == "num" and v < 1000 and not m.group(2):
            continue
        hits.append((m.start(), kind, v, m.group(0).strip()))
    hits += [(at, "date", 0.0, raw) for at, _, raw in dates]
    return [(k, v, raw) for _, k, v, raw in sorted(hits)]


def _forms(raw: str) -> list[str]:
    """The ways a date could be written in a source, short month and long month both."""
    full = next((m.group(0).lower() for m in re.finditer(rf"(?:{MONTHS}|{SHORT})\b", raw, re.I)), "")
    month = next((i for i, m in enumerate(MONTHS.split("|"), 1) if full.startswith(m[:3])), 0)
    short = MONTHS.split("|")[month - 1][:3] if month else ""
    year = next((m.group(0) for m in re.finditer(r"\b(?:20\d{2}|\d{2})\b", raw)), "")
    day = m[1] if (m := re.match(r"(\d{1,2})\s", raw)) else ""
    out = []
    if month and year:
        out += [f"{MONTHS.split('|')[month - 1]} {year}", f"{short} {year}"]
    if month and day:
        out += [f"{day} {MONTHS.split('|')[month - 1]}", f"{day} {short}"]
    if month and day and year:
        out.append(f"{year[:4]}-{month:02d}-{int(day):02d}")
    return out


def ungrounded(text: str, corpus: str) -> list[str]:
    """Figures in text that appear in nothing the corpus holds, allowing one worked out from two of its numbers."""
    if not text or not (corpus or "").strip():
        return []
    blob = corpus.lower()
    got = _vals(corpus)
    nums = [v for k, v in got if k == "num"]
    pcts = [v for k, v in got if k == "pct"]
    out = []
    for kind, v, raw in figures(text):
        if kind == "date":
            if any(f in blob for f in _forms(raw)):
                continue
        elif kind == "pct":
            near = any(abs(v - c) <= 1.0 for c in pcts + nums)
            pairs = nums[:80]  # capped because this loop is quadratic
            near = near or any(abs(v - d) <= 1.5 for a in pairs for b in pairs if a
                               for d in (100 * (b - a) / a, 100 * b / a))
            if near:
                continue
        elif any(abs(v - c) <= max(1.0, 0.005 * max(abs(v), abs(c))) for c in nums):
            continue
        out.append(raw)
    return list(dict.fromkeys(out))[:4]


def check(root, sess, spec, r: dict) -> dict:
    """The ungrounded figures on a build result, with the line that tells the model what to do about them."""
    try:
        p = Path(os.path.join(root, spec)) if not os.path.isabs(spec) else Path(spec)
        if not p.resolve().is_relative_to(Path(root).resolve()):
            return r
        bad = ungrounded(p.read_bytes()[:CAP_BYTES].decode("utf-8", "replace"), corpus(root, sess, p))
    except OSError:
        return r
    if bad:
        r["ungrounded"] = bad
        r["note"] = ("These figures are in nothing the user gave and no file or page you read: " + ", ".join(bad)
                     + ". One you worked out from their figures or dates is fine: check the sum with a shell command and keep it. Correct the rest from the sources and rebuild. If only the owner can give a figure, write "
                     "'[to confirm: what is needed]' in its place and list it in your reply.")
    return r