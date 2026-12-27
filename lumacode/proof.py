"""The check LumaCode makes itself before a turn may end.

A small model says "done" without looking, or looks and leaves the fault in. So whatever a turn changed that people will
look at is opened, used and measured here, whether or not the model did it. What is wrong goes back to the model with the
picture, at most twice, each time against the newest version of the files; what is still wrong after that is told to the
user as it is. Code that was changed and never run gets one reminder."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path

from . import appcheck, memory, outputs, policy, preview

log = logging.getLogger("lumad.proof")
ROUNDS = 2
PAGES = 2     # opened per turn; more than that is a site, and its pages share their faults
PICTURES = 6
SIGNS = 2     # a page made this turn goes back over its looks from this many signs that nobody designed it (audit.taste)
PARTS = {".css", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".mjs"}
SERVED = {".py", ".rb", ".php", ".go", ".rs", ".java", ".jinja", ".j2", ".ejs", ".hbs", ".astro"} | PARTS
RUNS = {".py", ".js", ".mjs", ".ts", ".go", ".rs", ".swift", ".java", ".c", ".cpp", ".rb", ".sh", ".php"}
# Commands that look at files or move them around; anything else counts as having run something.
LOOKS = set("ls cat head tail grep rg find wc git pwd echo mkdir cp mv rm touch chmod sed awk which tree du diff file stat cd printf sort uniq true test [ export set".split())


# ---- what to open ---------------------------------------------------------------------------------------------------
def needs_server(p: Path) -> bool:
    """A template, or the shell of a bundled app: opened as a file it shows nothing, or its raw placeholders."""
    try:
        text = p.read_text(errors="replace")[:200_000]
    except OSError:
        return False
    if "{%" in text or ("{{" in text and {"templates", "views"} & set(p.parts)):
        return True
    if re.search(r"""(?:fetch|axios(?:\.\w+)?|EventSource)\(\s*["'`]/""", text):  # it asks a server of its own for its data
        return True
    for d in (p.parent, p.parent.parent):
        try:
            scripts = json.loads((d / "package.json").read_text()).get("scripts") or {}
        except (OSError, ValueError, AttributeError):
            continue
        return bool({"dev", "start", "serve"} & set(scripts)) and bool(re.search(r"type=[\"']module[\"']|%PUBLIC_URL%|/src/", text))
    return False


def targets(s, changed: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """([what to open], [changed files that show only through a server nobody has started])."""
    app, out, unserved = s.meta.get("app"), [], []
    root = Path(s.meta["dir"]).resolve()
    for f in changed:
        p = Path(os.path.realpath(f))
        if "attachments" in p.parts or not p.is_file():
            continue
        ext, page = p.suffix.lower(), None
        if ext in (".html", ".htm"):
            page = p
        elif ext in PARTS:
            page = next((q for d in (p.parent, p.parent.parent) if d == root or root in d.parents for q in sorted(d.glob("*.htm*"))), None)
        alone = page and ("file", str(page)) in s.__dict__.get("proofs", {})  # the model has opened it as a file itself
        if page and (alone or not app) and not needs_server(page):
            out.append(("file", str(page)))
        elif app and (page or ext in SERVED):
            out.append(("app", getattr(s, "app_path", "/")))
        elif page or ext in (".jsx", ".tsx", ".vue", ".svelte", ".astro"):
            unserved.append(str(p))
    return list(dict.fromkeys(out))[:PAGES], unserved


def _name(on: tuple[str, str]) -> str:
    return "the app" if on[0] == "app" else Path(on[1]).name


def _new(on: tuple[str, str], since: float) -> bool:
    st = os.stat(on[1]) if on[0] == "file" else None
    return bool(st) and getattr(st, "st_birthtime", st.st_mtime) >= since


# ---- opening it --------------------------------------------------------------------------------------------------------
async def look(s, on: tuple[str, str]) -> dict:
    """The record of the newest version of on; opens and measures it unless that was done already. A game is played."""
    pv = preview.of(s)
    folder = s.meta["dir"] if on[0] == "app" else os.path.dirname(on[1])
    now = await asyncio.to_thread(preview.stamp, folder)
    proofs = s.__dict__.setdefault("proofs", {})
    rec = proofs.get(on)
    if rec and rec["stamp"] == now and (not rec["game"] or rec["checked"].startswith("played")):
        return rec
    how = {}
    if on[0] == "app":
        app = s.meta["app"]
        how = {"command": app["command"], "port": app["port"], "more": app.get("more_ports")}
    pictures = None
    try:
        if not (rec and rec["stamp"] == now):
            r = await pv.check(on[1], **how)
            pictures = r.get("pictures") or [r["screenshot"]]
        if proofs[on]["game"]:
            r = await pv.play(on[1], 10, **how)
            pictures = [r["sheet"]]
    except Exception as e:
        why = str(e).splitlines()[0][:300] if str(e) else type(e).__name__
        if not isinstance(e, ValueError):
            log.exception("chat %s: the check of %s failed", s.id, on)
            return {"stamp": now, "problems": [], "checked": "", "game": False, "sent": True}  # our own trouble, not the page's
        proofs[on] = {"stamp": now, "problems": [f"{_name(on)} can't be opened: {why}"], "checked": "", "game": False}
    if pictures:
        proofs[on]["pictures"] = pictures
    return proofs[on]


def _image(path: str) -> dict:
    import base64
    from .mcp_http import small_jpeg
    return {"type": "image", "mimeType": "image/jpeg", "data": base64.b64encode(small_jpeg(path)).decode()}


def _rendered(s, path: str) -> dict | None:
    """The picture block of a deck, document, workbook, PDF or drawing; None when it can't be made here."""
    from . import mcp_http
    from .office import deck, renderer
    root, p = s.meta["dir"], Path(path)
    try:
        if p.suffix.lower() == ".svg":
            return _image(str(appcheck.drawing(p, root)))
        if p.suffix.lower() == ".pdf":
            return _image(deck.pdf_pages(p, root)["sheet"])
        blocks = mcp_http._pages(s, path, renderer(p.suffix.lower())[1](path, root))
        return next((b for b in blocks if b["type"] == "image"), None)
    except Exception as e:
        log.info("can't show %s: %s", p.name, str(e)[:200])
        return None


# ---- the note ----------------------------------------------------------------------------------------------------------
END = ("Go through each thing the user asked for, one at a time, and look at every row, card or part it applies to. Fix what's missing or wrong. "
       "If you changed anything, write your closing message to the user again, whole and short, as if for the first time: what it is, and only what they must decide. "
       "Nothing about what was fixed or checked. If it was all right, say so in one line; don't repeat your report.")


def note(found: list[tuple[str, dict, list[str], bool]], shown: list[str], blind: dict[str, str], unserved: list[str]) -> str:
    """found: (name, record, the problems to send, whether this turn made it)."""
    parts = ["[LumaCode check]"]
    for name, rec, problems, new in found:
        how = f" ({rec['checked']})" if rec.get("checked") else ""
        if rec.get("looks"):
            parts.append(f"{name} works, but it looks like a page nobody designed:\n" if not problems else f"And {name} looks like a page nobody designed:\n")
            parts[-1] += ("\n".join(f"- {x[:300]}" for x in rec["looks"][:4]) + "\nChoose one look that belongs to this subject, from the design guide, and carry it through colours, "
                          "type and layout. Keep everything that works, and anything here the user asked for. Then run app_check on it once.")
        if not problems and rec.get("looks"):
            continue
        if not problems:
            parts.append(f"You haven't looked at {name} since you changed it, so LumaCode opened it{how}. It measured nothing wrong.")
            continue
        parts.append(f"LumaCode opened {name} as it is now{how} and found:\n" + "\n".join(f"- {x[:400]}" for x in problems[:8])
                     + "\nFix each at its cause, then run app_check on it once."
                     + ("" if new else " Leave alone what was like that before this turn and isn't part of what was asked; tell the user about it in a line."))
    if shown:
        parts.append(f"You haven't looked at {', '.join(shown)} since you changed {'it' if len(shown) == 1 else 'them'}, so here {'it is' if len(shown) == 1 else 'they are'}.")
    if blind:
        parts.append(outputs.look_note(blind).removeprefix("[LumaCode check] "))
    if unserved:
        parts.append(f"{', '.join(Path(f).name for f in unserved[:3])} can only be seen running. Look at it with app_check: "
                     "command (what starts its server, such as npm run dev) and port.")
    if any("phone" in rec.get("checked", "") for _, rec, _, _ in found):  # a small model takes this for a fault and "repairs" a good page
        parts.append(" ".join(["On the phone, things that sit side by side may stack.", *dict.fromkeys(rec["phone"] for _, rec, _, _ in found if rec.get("phone"))]))
    return "\n".join(parts) + ("" if blind and not (found or shown or unserved) else "\n" + END)


async def step(s) -> tuple[str, list[dict]] | None:
    """The next thing to tell the model about its work, with pictures; None when there's nothing left to say."""
    from . import mcp_http
    st = s.__dict__.setdefault("proof", {"rounds": 0, "ran": set(), "on": []})
    since, looks = getattr(s, "turn_since", time.time()), s.__dict__.setdefault("looks", {})
    changed = await asyncio.to_thread(memory.changed_since, s.meta["dir"], since)
    if not changed:
        return None
    aims, unserved = await asyncio.to_thread(targets, s, changed)
    first = st["rounds"] == 0
    blind = {f: t for f, t in outputs.unseen(changed, looks).items() if Path(f).suffix.lower() not in (".html", ".htm")} if first else {}
    if aims or blind:
        await s.emit("proof", {"state": "looking", "files": [_name(a) for a in aims] + [Path(f).name for f in blind]})
    st["on"] = list(dict.fromkeys([*st["on"], *aims]))
    found, pictures = [], []
    for on in aims:
        rec, spot = await look(s, on), os.path.realpath(on[1]) if on[0] == "file" else "app"
        if rec.get("as_file") and on[0] == "file" and not s.meta.get("app") and _new(on, since):  # an older page may live on a website
            rec["problems"] = [*rec["problems"], rec.pop("as_file")]
        seen = looks.get(spot, 0) >= rec["stamp"][0]
        old = set(s.__dict__.get("left", {}).get(on, []))  # what earlier turns ended with was told to the user then
        problems = [] if rec.get("sent") or st["rounds"] >= ROUNDS else [p for p in rec["problems"] if p not in old]
        made = on[0] == "file" and _new(on, since)
        rec["looks"] = rec["design"] if first and made and len(rec.get("design") or []) >= SIGNS else []
        if problems or rec["looks"] or (first and not seen and rec.get("pictures")):
            found.append((_name(on), rec, problems, made))
            rec["sent"] = True
            looks[spot] = time.time()
            if not seen and rec.get("pictures"):
                pictures += await asyncio.to_thread(mcp_http.new_pictures, s, rec["pictures"][:max(0, PICTURES - len(pictures))])
    shown = []
    for f in list(blind):
        if len(pictures) < PICTURES and (b := await asyncio.to_thread(_rendered, s, f)):
            pictures.append(b)
            shown.append(Path(f).name)
            looks[os.path.realpath(f)] = time.time()
            blind.pop(f)
    unserved = unserved if first and not aims else []
    if found or shown or blind or unserved:
        st["rounds"] += 1
        return note(found, shown, blind, unserved), pictures
    st["code"] = (changed, aims)
    names, last = unrun(s, changed, aims)
    if not names or bool(last) in st["ran"]:  # each is said once: that nobody ran it, and that its run failed
        return None
    st["ran"].add(bool(last))
    if last:
        return (f"[LumaCode check] The last run since you changed {names} failed: `{last[:120]}`. Find out why, fix it and run it again. "
                "If that failure is expected or can't be helped here, tell the user so in one line; don't repeat your report."), []
    return (f"[LumaCode check] You changed {names} and haven't run it since. Run it or its tests now with a small real example, read what it says, and fix "
            "what's wrong. If it's right, or can't be run here, say so in one line; don't repeat your report."), []


def receipt(s) -> list[dict]:
    """What was checked and what is still wrong, for the line under the reply."""
    st, out = s.__dict__.get("proof") or {}, []
    for on in st.get("on", []):
        rec = s.__dict__.get("proofs", {}).get(on)
        if rec and (rec["checked"] or rec["problems"]):
            out.append({"name": _name(on), "path": on[1] if on[0] == "file" else "", "checked": rec["checked"], "problems": rec["problems"][:8]})
            s.__dict__.setdefault("left", {})[on] = rec["problems"]
    names, last = unrun(s, *st["code"]) if "code" in st else ("", "")
    if names:
        out.append({"name": names, "note": f"Every run since the last change to {names} failed. The latest was: {last[:200]}" if last else f"Not run since the last change: {names}."})
    return out


# ---- code nobody ran -------------------------------------------------------------------------------------------------
def ran_something(cmd: str) -> bool:
    try:
        return any(Path(a[0]).name not in LOOKS for a in map(policy.unwrap, policy.split_commands(cmd)) if a)
    except Exception:
        return True


def unrun(s, changed: list[str], aims: list) -> tuple[str, str]:
    """(the code changed this turn that hasn't run well since, the command that failed or "" when nothing ran)."""
    root = Path(os.path.realpath(s.meta["dir"]))
    pages = any(a[0] == "file" for a in aims)
    code = [p for p in (Path(os.path.realpath(f)) for f in changed) if p.suffix.lower() in RUNS and "attachments" not in p.parts
            and p.is_file() and not (p.suffix.lower() in PARTS and (pages or s.meta.get("app")))]
    if not code:
        return "", ""
    newest = max(p.stat().st_mtime for p in code)
    runs = [r for r in getattr(s, "runs", []) if r["at"] >= newest]
    if any(r["ok"] for r in runs):
        return "", ""
    names = ", ".join(str(p.relative_to(root)) for p in code[:3]) + (f" and {len(code) - 3} more" if len(code) > 3 else "")
    return names, runs[-1]["cmd"] if runs else ""


# ---- against what was asked ---------------------------------------------------------------------------------------------
_NO = re.compile(r"^\W*Asked:\s*(.+?)\s*(?:->|→)\s*no\b[\s:,.]*(.*)$", re.I | re.M)


def to_compare(s, text: str, files: list[str]) -> str | None:
    """The one thing this turn made that a fresh pair of eyes should hold against the request; "" for the app."""
    since, seen = getattr(s, "turn_since", 0), getattr(s, "reviewed", {})
    if any(on[0] == "app" for on in (s.__dict__.get("proof") or {}).get("on", [])) and len(text.split()) >= 6:
        return "" if seen.get("app", 0) < since else None
    for f in files:
        p = Path(f)
        if p.suffix.lower() not in (".html", ".htm", ".pptx", ".pdf", ".svg") or not p.is_file() or needs_server(p):
            continue
        st = p.stat()
        if seen.get(os.path.realpath(f), 0) >= st.st_mtime:
            return None  # the model asked for a review of this version itself
        if _new(("file", f), since) or len(text.split()) >= 12:
            return f
    return None


async def compare(s, f: str) -> tuple[str, dict]:
    """(a note, what was found): what someone who didn't build it can't find of what the user asked for."""
    from . import mcp_http, vision
    pv = preview.of(s)
    if not f and not (pv.server and pv.server.alive):
        return "", {}
    where = {} if f else pv.where(("app", getattr(s, "app_path", "/")))
    r = await vision.review(f or "/", s.meta["dir"], None, model=s.meta.get("model"), **mcp_http._wanted(s), where=where)
    missing = [(a.strip(), b.strip()) for a, b in _NO.findall(r["review"])][:5]
    if not missing:
        return "", {}
    name = Path(f).name if f else "the app"
    return (f"[LumaCode check] Someone who didn't build it compared pictures of {name} with what the user asked for, and couldn't find:\n"
            + "\n".join(f"- {a[:200]}: {b[:300]}" for a, b in missing)
            + "\nThey saw only pictures and can be wrong, so check each one first. Fix what's really missing, look at it once more, then write your closing "
              "message to the user again in full; it replaces the one above, so say nothing about this check. If nothing needs fixing, reply only: "
              "The answer above stands."), {"problems": [f"{a}: {b}" for a, b in missing]}
