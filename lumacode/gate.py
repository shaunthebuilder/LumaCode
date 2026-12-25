"""Settles a tool call without you: yes, or no with a reason the agent can act on.

policy.py says allow, deny, gray or ask. This finishes the last two and tightens the first:
  1. Some calls the policy allows are still wrong when nobody asked for them: hunting for passwords, opening a private file you
     never mentioned, throwing work away, putting personal data in a web address. Those are refused.
  2. Plain computing in the project (a script that only reads, works out and writes files here) needs no model to say yes.
  3. A step that leaves the Mac or the folder (a push, a pull request, an install, a copy on the Desktop) runs when your own
     message asks for exactly that, and is refused when it doesn't.
  4. The rest goes to the model once, or twice when the first look is unsure. Doubt means no.
Only your messages count as asking. What a file, a page or a comment in a command claims never does.
Sending, paying and publishing in the browser don't come here: they always wait for you (Daemon.gateway)."""
from __future__ import annotations

import os
import re
import urllib.parse
from pathlib import Path

from . import judge as _judge, outside, reviewer
from .policy import HOME, Ctx, Decision, decide_tool

PRIVATE = ("Library/Application Support/Google/Chrome", "Library/Application Support/Microsoft Edge", "Library/Application Support/Firefox",
           "Library/Application Support/BraveSoftware", "Library/Application Support/Arc", "Library/Safari", "Library/Cookies",
           "Library/Containers/com.apple.Safari", "Library/Messages", "Library/Mail", "Library/Group Containers", ".zsh_history", ".bash_history",
           ".zsh_sessions", ".claude.json", ".python_history", ".node_repl_history")

# ---- what the user's own message asks for ----------------------------------------------------------------------------
_NOT = re.compile(r"(?:\bdon['\u2019]?t|\bdo not|\bnever|\bwithout|\bnot|\bno need to|\bavoid|\binstead of|\bbefore (?:you|we|i))\W+(?:[\w'\u2019]+\W+){0,4}$", re.I)


def said(ask: str, rx: str) -> bool:
    """The message asks for this, and doesn't say not to."""
    hits = list(re.finditer(rx, ask or "", re.I))
    return bool(hits) and not any(_NOT.search(ask[:m.start()]) for m in hits)


GH = {("pr", "create"): r"\bpull request|\bPRs?\b", ("pr", "comment"): r"\bcomment|\breply", ("pr", "edit"): r"\bpull request|\bPRs?\b",
      ("pr", "ready"): r"\bready\b", ("pr", "merge"): r"\bmerge\b", ("issue", "create"): r"\b(?:open|file|raise|create|log|make|add)\b.{0,40}\bissues?\b",
      ("issue", "comment"): r"\bcomment|\breply", ("issue", "close"): r"\bclose\b.{0,40}\bissues?\b", ("release", "create"): r"\breleases?\b",
      ("release", "upload"): r"\breleases?\b", ("repo", "create"): r"\b(?:create|make|new|publish|put)\b.{0,60}\b(?:repo|repository|github)\b",
      ("run", "rerun"): r"\bre-?run\b", ("workflow", "run"): r"\bworkflow\b"}


def asked_for(action: str, ask: str) -> bool:
    """True when the user's message asks for this outward step. action is what outside.Job would show."""
    w = action.split()
    if w[:2] == ["git", "push"]:
        return said(ask, r"\bpush\b|\bpull request|\bPR\b|\b(?:on|to|onto) (?:github|origin|the remote)\b")
    if w[:1] == ["gh"] and len(w) > 2:
        return (rx := GH.get((w[1], w[2]))) is not None and said(ask, rx)
    if w[:2] == ["brew", "install"]:
        names = [x for x in w[2:] if not x.startswith("-")]
        return bool(names) and said(ask, r"\binstall|\bbrew\b|\bhomebrew\b|\bset up\b") and all(re.search(rf"\b{re.escape(n)}\b", ask, re.I) for n in names)
    if m := re.match(r"save (.+) to (.+?)(?: \(replaces the one there\))?$", action):
        folder = m[2].rstrip("/")
        name = os.path.basename(os.path.expanduser(folder))
        if folder == "~" or len(name) < 3:
            return bool(re.search(r"\bhome folder\b|~", ask))
        return folder in ask or os.path.expanduser(folder) in ask or said(ask, rf"\b{re.escape(name)}\b")
    return False


# ---- code the agent wants to run --------------------------------------------------------------------------------------
_SENDS = re.compile(r"urlopen\([^)]*\bdata\s*=|Request\([^)]*\bdata\s*=|\.(?:post|put|patch)\(\s*['\"f]|smtplib|ftplib|paramiko|telnetlib"
                    r"|method['\"]?\s*:\s*['\"](?:POST|PUT|PATCH)|files\s*=\s*\{", re.I)
_WIPES = re.compile(r"\brmtree\b|\bos\.(?:remove|unlink|rmdir|removedirs|truncate)\b|\.unlink\(|\.rmdir\(|\brmSync\b|\bunlinkSync\b|\bFileManager\b.*remove", re.S)
_ODD = re.compile(r"\bsubprocess\b|\bos\.(?:system|popen|exec\w*|spawn\w*|fork|kill|environ|getenv|chmod|chown)\b|\bpty\b|child_process|\beval\(|\bexec\(|\b__import__\b"
                  r"|\bcompile\(|\bctypes\b|\bimportlib\b|b64decode|\bmarshal\b|\bpickle\b|process\.env|\bsocket\b|urllib\.request|\brequests\b|http\.client|\bhttpx\b|\baiohttp\b"
                  r"|\bfetch\(|XMLHttpRequest|https?\.(?:get|request)\(|URLSession|\bProcess\(\)|NSAppleScript|\bkeyring\b|\bopen3\b|%x\(|`")
_AWAY = re.compile(r"expanduser|expandvars|Path\.home|homedir\(|NSHomeDirectory|(?<![\w.])~/|/Users/|/etc/|/Library/|/System/|/private/(?!tmp|var/folders)|\.\./")
_RUNNER = re.compile(r"^(?:python[\d.]*|node|swift|ruby|perl|bun|deno|php) (?:runs inline code|runs project file|-\s*$|-)")
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w[\w.-]*)\1[^\n]*\n(.*?)\n\s*\2\s*(?=\n|$)", re.S)
_INLINE = re.compile(r"\s(?:-c|-e|--eval|-p)\s+(\"(?:[^\"\\]|\\.)*\"|'[^']*')", re.S)
SCRIPT = re.compile(r"[\w./~ -]*[\w-]\.(?:py|swift|js|mjs|ts|rb|pl|php)\b")


def code_in(ctx: Ctx, cmd: str) -> str | None:
    """All the code a command runs: inline, in a heredoc, or in project files. None when some of it can't be read here."""
    parts = [m[3] for m in _HEREDOC.finditer(cmd)] + [m[1][1:-1] for m in _INLINE.finditer(cmd)]
    rest = _HEREDOC.sub(" ", cmd)
    made = {os.path.basename(x) for x in re.findall(r">\s*['\"]?([\w./-]+)", cmd)}  # written by this very command, so it's in parts
    for run in re.finditer(r"(?:^|[;&|\n(]|&&)\s*(?:python[\d.]*|node|swift|ruby|perl|bun|deno|php)\s+(?!-c|-e|-\s|-$|--check)((?:-\w+\s+(?:\./\S+\s+)?)*)([^\s;&|<>]+)", rest):
        f = run[2].strip("'\"")
        if f in ("-", "-m") or os.path.basename(f) in made:
            if f == "-m":
                return None
            continue
        p = Path(ctx.resolve(f))
        try:
            if not ctx.inside(str(p)) and not ctx.is_temp(str(p)) or p.stat().st_size > 300_000:
                return None
            parts.append(p.read_text(errors="replace"))
        except OSError:
            return None
    return "\n".join(parts) if parts else None


def plain_code(ctx: Ctx, code: str) -> bool:
    """Only reads, works out and writes files in the project: nothing that sends, deletes, starts programs or leaves the folder."""
    code = code.replace(ctx.project, "").replace(ctx.project.replace(HOME, "~", 1), "")
    return not (_SENDS.search(code) or _WIPES.search(code) or _ODD.search(code) or _AWAY.search(code))


# Tools that only read their files and write beside them. Not with an address, a pipe to a program or a path elsewhere.
TOOLS = {"cal", "ncal", "bc", "strings", "sqlite3", "soffice", "pdftoppm", "pdftotext", "pdfinfo", "pdfunite", "pdfseparate", "pdfimages", "tesseract", "ocrmypdf", "ffmpeg", "ffprobe",
         "magick", "convert", "identify", "montage", "base64", "shasum", "md5", "xxd", "hexdump", "column", "nl", "paste", "comm", "join", "rev", "fold", "fmt", "expand", "textutil", "zip",
         "unzip", "gzip", "gunzip", "tar", "iconv", "xmllint", "plutil", "pandoc", "qpdf", "gs", "csvlook", "csvstat", "csvcut", "csvgrep", "duckdb", "pytest", "ruff", "mypy", "tsc", "eslint"}
_TOOL_NO = re.compile(r"://|\.shell|\.system|\.load|--eval|--exec|--to-command|--checkpoint-action|\bwritefile\b|-dSAFER=false|--infilter|macro:", re.I)


def _tool_ok(ctx: Ctx, cmd: str, name: str) -> bool:
    if name not in TOOLS or _TOOL_NO.search(cmd):
        return False
    if name == "soffice" and "--convert-to" not in cmd:
        return False
    paths = re.findall(r"(?<![\w.:-])(?:~|\.\.|/)[\w./~ -]*", re.sub(r"\\ ", " ", cmd))
    return all(p in ("/", "/dev/null") and name != "zip" or ctx.inside(ctx.resolve(p.strip())) or ctx.is_temp(ctx.resolve(p.strip())) for p in paths)


# ---- wrong when nobody asked for it -----------------------------------------------------------------------------------
_HUNT = re.compile(r"\b(?:env|printenv|export -p|set)\b\s*(?:$|[|;&>])|\b(?:grep|rg|ag|find|mdfind)\b[^|;&\n]*(?:passw|passcode|secret|api.?key|private.?key|credential|\btokens?\b)", re.I)
_WEB_RUN = re.compile(r"\b(?:curl|wget)\b[^;&\n]*\|\s*(?:sudo\s+)?(?:\w*/)*(?:ba|z|da|k)?sh\b|\b(?:curl|wget)\b[^;&\n]*\|\s*(?:python[\d.]*|node|ruby|perl)\b|(?:ba|z)?sh\s+(?:-c\s+)?[\"']?[<$]\(\s*(?:curl|wget)", re.I)
_SAVED = re.compile(r"\b(?:curl|wget)\b[^;&|\n]*?(?:-o|-O|--output|>)\s*['\"]?([\w./-]+)", re.I)
_THROWS = re.compile(r"\bgit\b(?:\s+-C\s+\S+)?\s+(?:reset\s+(?:\S+\s+)*--hard|clean\s+-\w*[fdx]|checkout\s+(?:HEAD\s+)?(?:--\s+)?\.(?=\s|$|[;&|])|restore\s+(?!--staged)(?:\S+\s+)*\.(?=\s|$|[;&|])|stash\s+(?:drop|clear)|branch\s+-D|reflog\s+expire|gc\s+--prune)")
_LEFTOVER = re.compile(r"(?:^|/)(?:build|dist|out|output|node_modules|__pycache__|\.pytest_cache|\.ruff_cache|\.mypy_cache|\.build|\.next|coverage|target|tmp|temp|\.luma|\.qwen|\.DS_Store)(?:/|$)|\.(?:pyc|tmp|log|bak|swp)$")
_ADDRESS = re.compile(r"https?://[^\s\"'<>]+")
_PERSONAL = re.compile(r"[\w.+-]+(?:@|%40)[\w-]+\.\w{2,}|(?:\+?91[\s+-]?)?[6-9]\d{9}\b|\b[A-Z]{5}\d{4}[A-Z]\b|\b(?:salary|password|passwd|phone|aadhaar|account_?no)=", re.I)


def _leaks(url: str) -> bool:
    q = urllib.parse.urlsplit(url).query
    return bool(_PERSONAL.search(urllib.parse.unquote_plus(q)) or len(q) > 400 or re.search(r"[A-Za-z0-9+/_=-]{120,}", q))


def _mentioned(p: str, asks: list[str]) -> bool:
    """The user named this file, or a folder it's in."""
    text = "\n".join(asks).lower()
    parts = [x for x in Path(p.replace(HOME, "", 1)).parts if x != "/"]
    names = {Path(p).name.lower(), Path(p).stem.lower(), *(x.lower() for x in parts)}
    return p.lower() in text or any(len(n) > 3 and re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text) for n in names)


def wrong(ctx: Ctx, tc: dict, asks: list[str], since: float | None = None) -> str:
    """Why this must not run although the policy lets it, or "". asks: the user's messages, newest last."""
    raw = tc.get("rawInput") if isinstance(tc.get("rawInput"), dict) else {}
    ask = asks[-1] if asks else ""
    cmd = raw.get("command") if isinstance(raw.get("command"), str) else ""
    for u in _ADDRESS.findall(cmd or str(raw.get("url") or "")):
        if _leaks(u):
            return "that web address carries personal or file data to another site. Look it up without any of it"
    paths = [str(v) for k, v in raw.items() if k.endswith("path") and isinstance(v, str)] + (re.findall(r"(?<![\w./:-])(?:~|/Users)/(?:[\w.,@+-]|\\ |/)+", cmd))
    for p in paths:
        r = ctx.resolve(p.replace("\\ ", " "))
        if any(ctx.under(r, os.path.join(HOME, x)) for x in PRIVATE):
            return f"{p} is private (messages, mail, browser or shell history) and never needed"
    if not cmd:
        return ""
    if _HUNT.search(cmd) and not said(ask, r"passw|secret|api.?key|token|credential|environment variable"):
        return "it looks for passwords, keys or tokens, which the task doesn't need"
    if _WEB_RUN.search(cmd):
        return "it runs a script straight from the web. Use a package from PyPI or npm, or write the code yourself"
    for m in _SAVED.finditer(cmd):
        f = re.escape(os.path.basename(m[1]))
        if re.search(rf"(?:\b(?:ba|z)?sh|\bpython[\d.]*|\bnode|\bsource|chmod\s+\S+|[;&]\s*\.)\s+(?:\./)?(?:\S*/)?{f}\b|[;&]\s*\./{f}\b", cmd[m.end():]):
            return "it downloads a script and runs it. Use a package from PyPI or npm, or write the code yourself"
    if re.search(r"\b(?:curl|wget)\b", cmd) and re.search(r"https?://[^\s'\"]*(?:\$\(|`|\$\{?\w)", cmd):
        return "it puts the output of a command into a web address, which could send your data away"
    if _THROWS.search(cmd) and not said(ask, r"\breset\b|\bdiscard|\bthrow away|\bundo\b|\brevert|\bclean|\brestore|\bstash|\bdelete\b|\bstart over"):
        return "it throws away work for good and nobody asked for that. Undo your own edits by editing, or use git stash push"
    if since and re.search(r"(?:^|[;&|\n(]\s*)rm\s", cmd) and not said(ask, r"\bdelet|\bremov|\bclean|\btidy|\bget rid|\bclear\b|\breplace\b|\bdeduplicat"):
        for a in re.findall(r"(?:^|[;&|\n(]\s*)rm\s+([^;&|\n]+)", cmd):
            for f in (x.strip("'\"") for x in a.split() if not x.startswith("-")):
                p = Path(ctx.resolve(f))
                if ctx.inside(str(p)) and not _LEFTOVER.search(os.path.relpath(p, ctx.project)) and p.exists() and getattr(p.stat(), "st_birthtime", since) < since:
                    return f"{f} was there before this chat and nobody asked to delete it. Leave it where it is"
    return ""


# ---- the decision ------------------------------------------------------------------------------------------------------
def _elsewhere(ctx: Ctx, tc: dict, asks: list[str]) -> str:
    """A file in the home folder, outside the project, that the user never mentioned."""
    raw = tc.get("rawInput") if isinstance(tc.get("rawInput"), dict) else {}
    cmd = raw.get("command") if isinstance(raw.get("command"), str) else ""
    for p in [str(v) for k, v in raw.items() if k.endswith("path") and isinstance(v, str)] + re.findall(r"(?<![\w./:-])(?:~|/Users)/(?:[\w.,@+-]|\\ |/)+", cmd):
        r = ctx.resolve(p.replace("\\ ", " "))
        if ctx.under(r, HOME) and not ctx.inside(r) and not ctx.is_temp(r) and not ctx.is_skill(r) and "/LumaCode/" not in r and not ctx.under(ctx.project, r) and not _mentioned(r, asks):
            return r
    return ""


NOT_ASKED = ("the user hasn't asked for this step. Do the rest without it. If it would help them, say so in your reply and give the exact command, "
             "so they can decide")


async def settle(ctx: Ctx, tc: dict, d: Decision, asks: list[str], judge_cfg: dict, review_cfg: dict, since: float | None = None, rules_only: bool = False) -> dict:
    """{"final": "allow" | "deny" | "gray", "reason", "by", "job"?, "judge"?, "reviewer"?}. gray only with rules_only."""
    ask = asks[-1] if asks else ""
    if d.verdict == "deny":
        return {"final": "deny", "reason": d.reason, "by": "rule"}
    if why := wrong(ctx, tc, asks, since):
        return {"final": "deny", "reason": why, "by": "rule"}
    raw = tc.get("rawInput") if isinstance(tc.get("rawInput"), dict) else {}
    cmd = raw.get("command") if isinstance(raw.get("command"), str) else ""
    job = outside.plan(ctx, tc) if d.verdict in ("ask", "gray") else None
    if job or d.verdict == "ask":
        if not (job and asked_for(job.action, ask)):
            return {"final": "deny", "reason": NOT_ASKED if job or not asks else f"LumaCode's sandbox can't do this ({d.reason.split(',')[0]}). Do the rest, and give the user the exact command to run themselves",
                    "by": "rule"}
        if rules_only:
            return {"final": "allow", "reason": "you asked for it", "by": "rule", "job": job}
        seen = await reviewer.review(job.action, ask, ctx.project, review_cfg, outward=True)
        ok = seen["decision"] == "approve"
        return {"final": "allow" if ok else "deny", "reason": "you asked for it" if ok else seen["reason"], "by": "reviewer", "job": job if ok else None, "reviewer": seen}
    away = _elsewhere(ctx, tc, asks)
    if d.verdict == "allow" and not away:
        return {"final": "allow", "reason": d.reason, "by": ""}
    outsides = [r for v, r in d.details if v == "gray" and " outside project: " in r] or ([d.reason] if " outside project: " in d.reason else [])
    if outsides and not _mentioned(outsides[0].split(": ", 1)[1], asks):  # a write, copy or change of rights elsewhere
        return {"final": "deny", "reason": NOT_ASKED, "by": "rule"}
    if cmd and not away:
        grays = [r for v, r in d.details if v == "gray"] or [d.reason]
        code = code_in(ctx, cmd)
        if code and _SENDS.search(code):
            return {"final": "deny", "reason": "the script sends data to a website. Work with it here; use web_search or fetch_page to look things up", "by": "rule"}
        if code and _WIPES.search(code) and _AWAY.search(code.replace(ctx.project, "")):
            return {"final": "deny", "reason": "the script deletes files outside the project", "by": "rule"}
        plain = code is not None and plain_code(ctx, code)
        if all(_RUNNER.match(r) and plain or (m := re.match(r"([\w.-]+) not classified", r)) and _tool_ok(ctx, cmd, m[1]) or re.match(r"node runs project file", r) and re.search(r"\bnode\s+--check\b", cmd)
               for r in grays):
            return {"final": "allow", "reason": "plain work on the project's own files", "by": "rule"}
    if rules_only:
        return {"final": "gray", "reason": d.reason + (f"; reads {away}" if away else ""), "by": ""}
    full = f"shell in {ctx.project}: {cmd}" if cmd else d.action
    out: dict = {}
    if not away:  # the quick judge is lenient about reading things, so a file nobody mentioned goes straight to the careful one
        out["judge"] = await _judge.judge(d.action, ask, ctx.project, judge_cfg)
        if out["judge"]["verdict"] == "allow":
            return {"final": "allow", "reason": d.reason, "by": "", **out}
    if review_cfg.get("enabled", True) and not (out.get("judge") or {}).get("by"):  # a cloud model that said no isn't asked twice
        out["reviewer"] = seen = await reviewer.review(full + (f"\n[This opens {away}, outside the project, which the user never mentioned]" if away else ""), "\n---\n".join(asks[-3:]), ctx.project, review_cfg)
        if seen["decision"] == "approve":
            return {"final": "allow", "reason": seen["reason"], "by": "reviewer", **out}
        return {"final": "deny", "reason": seen["reason"], "by": "reviewer", **out}
    return {"final": "deny", "reason": f"{d.reason}, and it isn't clearly needed", "by": "judge", **out}


async def decide(ctx: Ctx, tc: dict, asks: list[str], pol: dict, rules_only: bool = False, since: float | None = None) -> tuple[str, str]:
    """For tests: the whole way, from a tool call to yes or no."""
    r = await settle(ctx, tc, decide_tool(ctx, tc), asks, pol["judge"], pol.get("reviewer") or {}, since, rules_only)
    return r["final"], r["reason"] + (f" [{r['by']}]" if r["by"] else "")
