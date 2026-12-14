"""draft: finished text for the user, shown in the chat as a card with a Copy button. It writes no file: the newest text
of each draft is in the chat's meta, every version in its events."""
from __future__ import annotations

import difflib
import json
import re

FORMATS = ("email", "message", "post", "letter", "text")
FIELDS = ("title", "subject", "to", "cc")
RECAP_CAP = 20000
SLOP = re.compile(r"hope this (?:email|message) finds you|please do not hesitate|circle back|touch base|"
                  r"I wanted to reach out|as per my last email", re.I)
GREETING = re.compile(r"^(?:(?:hi|hello|hey|dear|good (?:morning|afternoon|evening)|greetings|team|all|thanks|thank you)\b|[A-Z][\w'. -]{0,30},$)", re.I)
DASH = re.compile(r"\s[—–]\s|\w—\w|—")
_HEAD = re.compile(r"\s*[*_]*(subject|to|cc)[*_]*\s*:[*_ \t]*(.*?)[*_ \t]*(?:\n|$)", re.I)
_FENCE = re.compile(r"^```\w*\n(.*)\n```$", re.S)


def faults(d: dict) -> list[str]:
    """What the model should fix, in words it can act on. Length isn't one: a word limit made it rewrite good emails."""
    out, text = [], d["text"]
    if DASH.search(text):
        out.append("uses an em or en dash as a dash; use a comma, full stop or parentheses")
    for m in dict.fromkeys(x.group(0).lower() for x in SLOP.finditer(text)):
        out.append(f"stock phrase: '{m}'")
    if d["format"] == "email":
        if not GREETING.match(next((x.strip() for x in text.splitlines() if x.strip()), "")):
            out.append("no greeting line (e.g. 'Hi Sam,')")
        if not d["subject"]:
            out.append("no subject line")
    return out


def _clean(args: dict) -> dict:
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be the finished text in Markdown")
    if "\n" not in text and "\\n" in text:  # escaped twice
        text = text.replace("\\n", "\n")
    text = text.strip()
    if m := _FENCE.match(text):
        text = m.group(1).strip()
    d = {k: args[k].strip() for k in FIELDS if isinstance(args.get(k), str) and args[k].strip()}
    d["format"] = args["format"] if args.get("format") in FORMATS else None
    if d["format"] == "email" or (not d["format"] and d.get("subject")):
        while m := _HEAD.match(text):  # the address lines belong beside the text, not in what's copied
            d.setdefault(m.group(1).lower(), m.group(2).strip())
            text = text[m.end():].lstrip("\n")
        if not text.strip():
            raise ValueError("text has only the address lines; add the email itself")
    d["text"] = text
    return d


def _name(d: dict) -> str:
    return re.sub(r"\W+", " ", re.sub(r"^(?:re|fw|fwd):", "", d.get("subject") or d.get("title") or "", flags=re.I)).strip().lower()


def _earlier(drafts: list[dict], d: dict, did) -> dict | None:
    """The draft this call changes: the one it names, or the one it's plainly a new version of."""
    if did:
        return next((x for x in drafts if x["id"] == str(did).strip().lower()), None)
    for x in reversed(drafts):
        if d["format"] and d["format"] != x["format"]:
            continue
        a, b = _name(d), _name(x)
        if a and a == b and (not d.get("to") or not x["to"] or d["to"].lower() == x["to"].lower()):
            return x
        same_to = bool(d.get("to")) and d["to"].lower() == x["to"].lower()
        if (same_to or not (a and b)) and difflib.SequenceMatcher(None, x["text"].split(), d["text"].split(), autojunk=False).ratio() > 0.5:
            return x
    return None


def put(meta: dict, args: dict) -> dict:
    """Add or change a draft in the chat's meta; returns it."""
    d, drafts = _clean(args), meta.setdefault("drafts", [])
    old = _earlier(drafts, d, args.get("id"))
    if old:
        old.update({k: v for k, v in d.items() if v}, v=old["v"] + 1)  # what the call leaves out stays as it was
        drafts.remove(old)
        drafts.append(old)
        return old
    new = {"id": f"d{len(drafts) + 1}", "v": 1, **dict.fromkeys(FIELDS, ""), **d,
           "format": d["format"] or ("email" if d.get("subject") else "text")}
    drafts.append(new)
    return new


def said(meta: dict) -> str:
    """The drafts as text, newest first, for a judge that only reads the reply."""
    return "\n\n".join(f"[Draft {d['id']}, {d['format']}]\n" + "".join(f"{k.capitalize()}: {d[k]}\n" for k in FIELDS if d[k]) + f"\n{d['text']}"
                       for d in reversed(meta.get("drafts") or []))[:RECAP_CAP]


def recap(meta: dict) -> str:
    """For a fresh Qwen Code process, which has none of the conversation."""
    text = said(meta)
    return f"[Harness] The drafts in this chat so far. To change one, call draft with its id and the whole new text.\n\n{text}\n\n" if text else ""


async def call(sess, args: dict) -> str:
    d = put(sess.meta, args)
    fix = faults(d)
    if save := getattr(sess, "save", None):
        save()
    await sess.emit("draft", {**d, "words": len(re.findall(r"\w[\w'’.-]*", d["text"])), "notes": fix})
    r = {"id": d["id"], "version": d["v"], "note": "Shown to the user in a card. Now end your turn without a word about it, unless the user has to decide something."}
    if fix:
        r["fix"] = fix
    return json.dumps(r, separators=(",", ":"), ensure_ascii=False)
