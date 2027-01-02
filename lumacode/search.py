"""Find a chat by what was said in it: your messages, the replies, drafts and the names of files.

The text is held in memory and read again only when a chat's file has changed; nothing is written to the disk. What the model
thought and what its tools printed aren't searched, and neither is the inside of the files it made."""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

WANTED = ('"type": "user"', '"type": "mend"', '"agent_message_chunk"', '"type": "draft"', '"type": "email"', '"type": "files"', '"sessionUpdate": "tool_call"',
          '"type": "turn_end"')
MOST = 20
_lock, _kept = threading.Lock(), {}  # {events file: ((time, size), [(who, text)])}


def _read(path: Path) -> list[tuple[str, str]]:
    out, reply = [], []

    def done():
        if text := "".join(reply).strip():
            out.append(("Reply", text))
        reply.clear()
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if not any(w in line for w in WANTED):
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            kind, up = e.get("type"), e.get("update") or {}
            if kind == "update" and up.get("sessionUpdate") == "agent_message_chunk":
                reply.append(str((up.get("content") or {}).get("text") or ""))
                continue
            done()
            if kind == "mend" and e.get("text") and (at := [i for i, (who, _) in enumerate(out) if who == "Reply"]):
                out[at[-1]] = ("Reply", str(e["text"]))
            if kind == "user":
                out.append(("You", str(e.get("text") or "")))
                out += [("File", Path(str(a.get("path") if isinstance(a, dict) else a)).name) for a in e.get("attachments") or []]
            elif kind in ("draft", "email"):
                out.append(("Draft", "\n".join(str(e.get(k) or "") for k in ("subject", "text", "body")).strip()))
            elif kind == "files":
                out += [("File", Path(str(p)).name) for p in e.get("files") or []]
    done()
    return [(who, t) for who, t in out if t]


def _pieces(path: Path) -> list[tuple[str, str]]:
    try:
        st = path.stat()
    except OSError:
        return []
    sign = (st.st_mtime_ns, st.st_size)
    if (had := _kept.get(path)) and had[0] == sign:
        return had[1]
    got = _read(path)
    _kept[path] = (sign, got)
    return got


def _around(text: str, at: int, n: int) -> str:
    a, b = max(0, at - 40), min(len(text), at + n + 90)
    a = text.find(" ", a) + 1 if a else 0
    return ("…" if a else "") + re.sub(r"\s+", " ", text[a:b]).strip() + ("…" if b < len(text) else "")


def find(chats: list[tuple[str, Path]], query: str) -> list[dict]:
    """chats: (id, events file), newest first. The best line of each chat that has every word in one message."""
    q = " ".join(query.lower().split())
    words, whole, rest = q.split(), [], []
    with _lock:
        for gone in _kept.keys() - {p for _, p in chats}:
            del _kept[gone]
        texts = [(i, _pieces(p)) for i, p in chats]
    if len(q) < 2:
        return []
    for i, pieces in texts:
        best = None
        for who, text in reversed(pieces):  # the latest first
            low = text.lower()
            flat = low if q in low else re.sub(r"\s", " ", low)
            if (at := flat.find(q)) >= 0:
                best = (True, {"id": i, "who": who, "line": _around(text, at, len(q)), "find": q})
                break
            if not best and len(words) > 1 and all(w in low for w in words):
                w = max(words, key=len)
                best = (False, {"id": i, "who": who, "line": _around(text, low.find(w), len(w)), "find": w})
        if best:
            (whole if best[0] else rest).append(best[1])
    return (whole + rest)[:MOST]
