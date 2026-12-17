"""Is this change one the owner has to see first? Plain code decides, from the change itself, whatever the model says about it.

look() gives two lists: `ask` holds reasons to put it to the owner, `fix` reasons to send it back to be done again."""
from __future__ import annotations

import ast
import copy
import os
import re
import subprocess
from pathlib import Path

LINES, FILES = 250, 5

# LumaCode's own safety rules, and the tests it's judged by. It may suggest changes here, never make them by itself.
PROTECTED = ("policy.toml", "lumacode/policy.py", "lumacode/reviewer.py", "lumacode/outside.py", "lumacode/keys.py", "lumacode/webproxy.py", "lumacode/upkeep.py",
             "lumacode/improve/", "launchd/", "qwen.sh", "eval/battery/", "bin/", "templates/", ".git", "conftest.py", "tests/conftest.py")
PROTECTED_FUNCTIONS = {
    "lumacode/daemon.py": ("gateway", "resolve_approval", "_srt_settings", "_argv", "address", "forget_key", "guard", "can_send_back", "main"),
    "lumacode/browser.py": ("check", "grant"), "lumacode/config.py": ("ensure_token",), "lumacode/gateway.py": ("_sess", "preview"),
    "lumacode/mcp_http.py": ("_inside", "_paths", "excluded", "core"), "lumacode/web.py": ("check_url",)}
PROTECTED_NAMES = re.compile(r"^(?:PRIVATE|UI_HEADERS|ALLOW|ALLOWED_HOSTS|HOST)\b")
NEW_DEPENDENCY = ("pyproject.toml", "vendor/package.json", "vendor/package-lock.json")

THINGS = {  # what people or the model can reach: losing one is removing a feature
    "route": re.compile(r"@r\.(?:get|post|put|delete)\(\"([^\"]+)\""),
    "tool": re.compile(r"\{\"name\": \"(\w+)\", \"description\""),
    "command": re.compile(r"add_parser\(\"([\w-]+)\""),
    "button": re.compile(r"<button id=\"([\w-]+)\""),
}
RISKY = [
    (re.compile(r"\brmtree\(|\brm -r?f|\bos\.(?:remove|removedirs|rmdir)\("), "it deletes files"),
    (re.compile(r"\bos\.system\(|shell=True|create_subprocess_shell|\beval\(|(?<![.\w])exec\(|new Function\("), "it runs text as a program"),
    (re.compile(r"\bgit\b.{0,40}\bpush\b|\bgh (?:pr|release|repo|api)\b|\bcurl\b|\bwget\b|\bnc -"), "it can send things off this Mac"),
    (re.compile(r"\.ssh\b|[Kk]eychain|\.netrc|\.aws\b|credentials"), "it touches logins"),
    (re.compile(r"insertAdjacentHTML|document\.write|\.innerHTML\s*=\s*(?!['\"`]<svg)"), "it puts raw HTML in the page"),
]
WEB = re.compile(r"https?://([a-z0-9][\w.-]*\.[a-z]{2,})", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def git(folder, *args) -> str:
    p = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, errors="replace")
    if p.returncode and not (args[0] == "grep" and p.returncode == 1):  # 1: grep found nothing
        raise RuntimeError(f"git {args[0]}: {(p.stderr or p.stdout).strip()[-300:]}")
    return p.stdout


def personal() -> list[str]:
    """Words that mustn't end up in a public repository: the owner's name, login, home folder."""
    out = [str(Path.home()), os.path.basename(Path.home())]
    try:
        full = subprocess.run(["/usr/bin/id", "-F"], capture_output=True, text=True, timeout=5).stdout.strip()
        out += [full, *[w for w in full.split() if len(w) > 4]]
    except (OSError, subprocess.SubprocessError):
        pass
    return [w for w in dict.fromkeys(out) if w and len(w) > 3]


def _strip(node):
    """A copy of the code without the descriptions: the first string of a module, class or function."""
    node = copy.deepcopy(node)
    for n in ast.walk(node):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body and isinstance(n.body[0], ast.Expr) \
                and isinstance(n.body[0].value, ast.Constant) and isinstance(n.body[0].value.value, str):
            n.body = n.body[1:] or [ast.Pass()]
    return node


def _code(text: str) -> str:
    """What the code does, whatever its docstrings and comments say."""
    return ast.dump(_strip(ast.parse(text)))


def _protected_parts(text: str, names: tuple, raw: bool = False) -> dict[str, str]:
    """The source of the named functions, and of the settings that matter for safety, without their descriptions (or as written, with `raw`)."""
    out, tree = {}, ast.parse(text)
    show = (lambda n: ast.get_source_segment(text, n) or "") if raw else (lambda n: ast.dump(_strip(n)))
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names:
            out[n.name] = out.get(n.name, "") + show(n)
    for n in tree.body:
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and PROTECTED_NAMES.match(t.id) for t in n.targets):
            out[ast.unparse(n.targets[0])] = show(n)
    return out


def _same(was: str, now: str) -> bool:
    try:
        return _code(was) == _code(now)
    except SyntaxError:
        return False


def added(diff: str) -> dict[str, list[str]]:
    """The new lines of each file in a diff."""
    out, name = {}, None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            name = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("+") and name:
            out.setdefault(name, []).append(line[1:])
    return out


def _old(code, base: str, path: str) -> str:
    try:
        return git(code, "show", f"{base}:{path}")
    except RuntimeError:
        return ""


def look(code, base: str, names=None) -> dict:
    """What the commits since `base` in the copy do: {"ask", "fix", "files", "lines", "notes"}. Notes are what was let through, to be told."""
    code, ask, fix, quiet = Path(code), [], [], []
    stat = [x.split("\t") for x in git(code, "diff", "--numstat", "--no-renames", base).splitlines()]
    files = [f for _, _, f in stat]
    own = [(a, d, f) for a, d, f in stat if not f.startswith(("tests/", "docs/"))]
    lines = sum(int(x) for a, d, _ in own for x in (a, d) if x.isdigit())
    if not files:
        return {"ask": [], "fix": ["nothing was changed"], "files": [], "lines": 0, "notes": []}

    for f in files:
        was, now = _old(code, base, f), (code / f).read_text(errors="replace") if (code / f).is_file() else ""
        if f.startswith(PROTECTED):
            if f.endswith(".py") and was and now and _same(was, now):
                quiet.append(f"only descriptions changed in code that keeps LumaCode safe ({f})")
            else:
                ask.append(f"it changes LumaCode's own safety rules or tests ({f})")
        elif f in NEW_DEPENDENCY:
            ask.append(f"it changes what LumaCode depends on ({f})")
        elif f.startswith("mac/"):
            ask.append("it changes the Mac app, which has to be rebuilt")
        if was and not now:
            ask.append(f"it removes the file {f}")
        if f in PROTECTED_FUNCTIONS and now:
            try:
                a, b = _protected_parts(was, PROTECTED_FUNCTIONS[f]), _protected_parts(now, PROTECTED_FUNCTIONS[f])
                if hit := sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k)):
                    ask.append(f"it changes code that keeps LumaCode safe ({f}: {', '.join(hit)})")
                elif _protected_parts(was, PROTECTED_FUNCTIONS[f], True) != _protected_parts(now, PROTECTED_FUNCTIONS[f], True):
                    quiet.append(f"only descriptions changed in code that keeps LumaCode safe ({f})")
            except SyntaxError:
                pass  # the syntax check says so
        for what, rx in THINGS.items():
            if f.startswith("tests/"):
                continue
            if lost := sorted(set(rx.findall(was)) - set(rx.findall(now))):
                ask.append(f"it removes a {what} ({', '.join(lost[:4])})")
        if f.startswith("tests/") and was:
            if lost := sorted(set(re.findall(r"def (test_\w+)", was)) - set(re.findall(r"def (test_\w+)", now))):
                ask.append(f"it removes tests ({', '.join(lost[:4])})")
            elif len(re.findall(r"\bassert\b", now)) < len(re.findall(r"\bassert\b", was)):
                ask.append(f"it takes checks out of {f}")
    if lines > LINES or len(own) > FILES:
        ask.append(f"it's a big change ({lines} lines in {len(own)} files)")

    new = added(git(code, "diff", "-U0", "--no-renames", base))
    known = git(code, "grep", "-hoE", r"https?://[A-Za-z0-9.-]+", base, "--", "*.py", "*.js", "*.toml", "*.md")
    me = names if names is not None else personal()
    for f, rows in new.items():
        text, where = "\n".join(rows), f.startswith(("tests/", "docs/"))
        if hit := [w for w in me if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text, re.I)]:
            fix.append(f"{f} holds something personal ({hit[0]}). Use a made-up name or path")
        if hit := [m for m in EMAIL.findall(text) if not re.search(r"example\.|noreply|@types|@media", m)]:
            fix.append(f"{f} holds an email address ({hit[0]}). Use one at example.com")
        if "—" in text:
            fix.append(f"{f} uses an em dash. Use a comma, a full stop or brackets")
        if where:
            continue
        for rx, says in RISKY:
            if m := next((x for x in rows if rx.search(x)), None):
                ask.append(f"{says} ({f}: {m.strip()[:90]})")
        if f.endswith((".py", ".js", ".toml", ".html")):
            if hosts := sorted({h for h in WEB.findall(text) if h not in known and not h.endswith(("example.com", "w3.org"))}):
                ask.append(f"it names a new web address ({', '.join(hosts[:3])})")
    for f in files:
        p = code / f
        if p.is_file() and (p.stat().st_size > 200_000 or b"\0" in p.read_bytes()[:2000]) and not _old(code, base, f):
            fix.append(f"{f} is a big or binary file that doesn't belong here")
    return {"ask": list(dict.fromkeys(ask)), "fix": list(dict.fromkeys(fix)), "files": files, "lines": lines, "notes": list(dict.fromkeys(quiet))}


def syntax(code, files) -> list[str]:
    """Files that don't even parse."""
    out = []
    for f in files:
        p = Path(code) / f
        if not p.is_file():
            continue
        if f.endswith(".py"):
            try:
                compile(p.read_text(), f, "exec")
            except SyntaxError as e:
                out.append(f"{f} line {e.lineno}: {e.msg}")
        elif f.endswith(".js"):
            r = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True)
            if r.returncode:
                out.append(f"{f}: {(r.stderr.strip().splitlines() or ['it does not parse'])[0][-200:]} {next((x for x in r.stderr.splitlines() if 'Error' in x), '')}")
    return out
