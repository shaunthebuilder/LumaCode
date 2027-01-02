"""draft: finished text for the user, shown in the chat as a card with a Copy button. It writes no file: the newest text
of each draft is in the chat's meta, every version in its events."""
from __future__ import annotations

import asyncio
import difflib
import json
import re
import sys
import time

from . import config, crafts, ground, mend, second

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
    out, text = [], "\n".join(x for x in d["text"].splitlines() if not x.lstrip().startswith(">"))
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


PLAIN = {"in order to": "to", "due to the fact that": "because", "in the event that": "if", "at this point in time": "now",
         "prior to": "before", "subsequent to": "after"}
_PLAIN = re.compile(r"\b(" + "|".join(PLAIN) + r")\b", re.I)
# The voice checker raises many "look again" points. These are the ones worth writing the text again for.
WORTH = {"over the 40 ceiling": (), "idiom that does not travel": (), "contraction in considered writing": ("email", "letter")}


def tidy(text: str) -> str:
    """Mend what needs no judgement, so the model doesn't write the whole text again for it. Quoted lines and code stay."""
    out, code = [], False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            code = not code
        elif not code and not line.lstrip().startswith(">"):
            line = re.sub(r"(?<=\S)\s+[—–]\s+(?=\S)|(?<=\w)—(?=\w)", ", ", line)
            line = _PLAIN.sub(lambda m: PLAIN[m[0].lower()].capitalize() if m[0][0].isupper() else PLAIN[m[0].lower()], line)
        out.append(line)
    return "\n".join(out)


async def voice_faults(d: dict) -> list[str]:
    """What the owner's own voice checker says, when their voice skill has one."""
    voice = await asyncio.to_thread(crafts.voice_skill)
    script = config.DATA / "skills" / voice / "scripts" / "check.py"
    if not voice or d["format"] not in ("email", "letter", "message") or not script.is_file():
        return []
    try:
        p = await asyncio.create_subprocess_exec(sys.executable, "-I", str(script), *(["--notes"] if d["format"] == "message" else []),
                                                 stdin=-1, stdout=-1, stderr=-3)
    except OSError:
        return []
    try:
        out, _ = await asyncio.wait_for(p.communicate(d["text"].encode()), 5)
    except (asyncio.TimeoutError, OSError):
        p.kill()
        return []
    flags = [x[2:] for x in out.decode("utf-8", "replace").splitlines() if x.startswith("- ")]
    return [f for f in flags if any(k in f and (not only or d["format"] in only) for k, only in WORTH.items())][:6]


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
    d["text"] = text if d["format"] == "text" else tidy(text)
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
        old.update({k: v for k, v in d.items() if v}, v=old["v"] + 1, at=time.time())  # what the call leaves out stays as it was
        drafts.remove(old)
        drafts.append(old)
        return old
    new = {"id": f"d{len(drafts) + 1}", "v": 1, "at": time.time(), **dict.fromkeys(FIELDS, ""), **d,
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


async def _show(sess, d: dict, notes: list[str]) -> None:
    if save := getattr(sess, "save", None):
        save()
    await sess.emit("draft", {**d, "words": len(re.findall(r"\w[\w'’.-]*", d["text"])), "notes": notes})


async def change(sess, draft: dict, text: str) -> None:
    """Small corrections from a check, put into the card that's already there."""
    d = put(sess.meta, {"id": draft["id"], "text": text})
    await _show(sess, d, faults(d))


def _edited(meta: dict, args: dict) -> dict:
    """A call that sends only what changes, as a call with the whole text."""
    edits = args.get("edits")
    if not edits or str(args.get("text") or "").strip():
        return args
    old = next((x for x in meta.get("drafts") or [] if x["id"] == str(args.get("id") or "").strip().lower()), None)
    if not old:
        raise ValueError("edits need the id of the draft they change")
    if not isinstance(edits, list) or not all(isinstance(e, dict) and isinstance(e.get("find"), str) and e["find"].strip() and isinstance(e.get("replace"), str) for e in edits):
        raise ValueError('edits is a list of {"find": words copied from the draft, "replace": the new words}')
    text, _, lost = mend.apply(old["text"], [(e["find"], e["replace"]) for e in edits])
    if lost:
        raise ValueError(f"nothing was changed: {lost[0][0][:120]!r} isn't in the draft exactly once. Copy the words from it, with enough around them")
    return {**args, "text": text}


async def call(sess, args: dict) -> str:
    d = put(sess.meta, _edited(sess.meta, args))
    fix = faults(d) + await voice_faults(d)
    bad = ground.ungrounded(d["text"], ground.corpus(sess.meta["dir"], sess))
    if bad:
        fix += [f"check '{x}': it isn't in what you were given, so it should be one that was worked out" for x in bad]
    fix += second.counted(getattr(sess, "last_request", "") or "", d["text"])
    await _show(sess, d, fix)
    r = {"id": d["id"], "version": d["v"], "note": "Shown to the user in a card. Say nothing about the card itself. If the user also asked questions, answer each one now in your reply; otherwise end your turn, unless the user has to decide something."}
    # Once per draft and turn: asked again and again, the model goes round in circles over a matter of taste.
    asked = sess.__dict__.setdefault("fixes_asked", set())
    key = (d["id"], getattr(sess, "turn_since", 0))
    if fix and key not in asked:
        asked.add(key)
        r["fix"], r["note"] = fix, "Shown to the user in a card. Mend only these, and never mention them to the user: call draft once more with this id and edits (only the words that change), not the whole text. Then, if the user also asked questions, answer each one in your reply; otherwise end your turn."
    if bad:
        r["ungrounded"] = bad  # a figure no source holds is the owner's to check, not the model's to guess at
    return json.dumps(r, separators=(",", ":"), ensure_ascii=False)
