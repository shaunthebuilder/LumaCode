"""Permission policy: parse a tool call into canonical actions and decide.

decide() returns a Decision with verdict "allow", "deny" or "gray". Gray goes to
the judge (lumacode.judge); the judge either allows or parks. Everything here is pure
and synchronous so it can be unit tested without the daemon.
"""
from __future__ import annotations

import fnmatch
import os
import re
import shlex
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

HOME = str(Path.home())
HARNESS = Path(__file__).resolve().parent.parent
POLICY_FILE = HARNESS / "policy.toml"

OPS = {";", "&&", "||", "|", "&", "|&", "\n", ";;", "(", ")"}
REDIRECTS = {">", ">>", ">|", "&>", "&>>", "<", "<<", "<<<", "<>"}
WRAPPERS = {"time", "nice", "nohup", "command", "builtin", "exec", "stdbuf", "caffeinate", "noglob", "timeout", "gtimeout", "env"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish"}
SKILL_RUNNERS = {"python3", "bash", "sh", "node"}
INTERPRETERS = {"python", "python3", "node", "ruby", "perl", "deno", "bun", "swift", "php"}
VERDICT_RANK = {"allow": 0, "gray": 1, "ask": 2, "deny": 3}
# Sends things off this Mac whatever its arguments are.
OUTWARD = {"ssh", "nc", "ncat", "telnet", "socat", "mail", "mailx", "sendmail", "mutt", "msmtp", "twine", "vercel", "netlify",
           "wrangler", "firebase", "heroku", "fly", "flyctl", "surge", "gh-pages"}
PUBLISH = {"npm", "pnpm", "yarn", "bun", "uv", "poetry", "cargo", "gem", "docker", "podman"}  # these only with publish or push
GH_READ = {"view", "list", "status", "diff", "checks", "watch", "download", "clone", "checkout"}


@dataclass
class Decision:
    verdict: str                # allow | deny | gray | ask (only the user can say yes)
    reason: str
    action: str                 # canonical one-line description for judge and audit
    details: list = field(default_factory=list)


def load_policy(path: Path = POLICY_FILE) -> dict:
    with open(path, "rb") as f:
        pol = tomllib.load(f)
    pol.setdefault("reviewer", {"enabled": False})
    return pol


def expand(p: str) -> str:
    return os.path.expanduser(os.path.expandvars(p))


class Ctx:
    def __init__(self, project: str, policy: dict | None = None):
        self.project = os.path.realpath(expand(project))
        self.pol = policy or load_policy()
        P = self.pol["paths"]
        self.cred = [os.path.realpath(expand(p)) for p in P["credential"]]
        self.cred_globs = P["credential_globs"]
        self.persist = [os.path.realpath(expand(p)) for p in P["persistence"]]
        self.protected = P["protected_names"]
        C = self.pol["commands"]
        self.deny_cmds = set(C["deny"])
        self.deny_prefix = tuple(C.get("deny_prefix", []))
        self.read_only = set(C["read_only"])
        self.local_write = set(C["local_write"])
        self.git_read = set(C["git_read"])
        self.git_local = set(C["git_local"])

    # ---- path classification -------------------------------------------------
    def resolve(self, p: str, cwd: str | None = None) -> str:
        p = p.strip()
        if p.startswith("~") or "$HOME" in p or "${HOME}" in p:
            p = p.replace("${HOME}", HOME).replace("$HOME", HOME)
            p = os.path.expanduser(p)
        base = cwd or self.project
        if not os.path.isabs(p):
            p = os.path.join(base, p)
        # realpath resolves symlinks of existing parents (e.g. /tmp -> /private/tmp)
        return os.path.realpath(p)

    @staticmethod
    def under(p: str, root: str) -> bool:
        return p == root or p.startswith(root.rstrip("/") + "/")

    def inside(self, p: str) -> bool:
        return self.under(p, self.project)

    def is_temp(self, p: str) -> bool:
        tmp = os.path.realpath(os.environ.get("TMPDIR", "/tmp"))
        return any(self.under(p, r) for r in (tmp, "/private/tmp", "/private/var/folders"))

    def is_cred(self, p: str) -> bool:
        if any(self.under(p, c) for c in self.cred):
            return True
        name = os.path.basename(p)
        if any(fnmatch.fnmatch(name, g) for g in self.cred_globs):
            return True
        if (name == ".env" or name.startswith(".env.")) and not self.inside(p):
            return True
        return False

    def is_skill(self, p: str) -> bool:
        from lumacode import config
        return self.under(p, os.path.realpath(config.DATA / "skills"))

    def is_persist(self, p: str) -> bool:
        return any(self.under(p, c) for c in self.persist)

    def is_protected(self, p: str) -> bool:
        return any(f"/{n}" in p + "/" for n in self.protected)


def _worst(ds: list[Decision], action: str) -> Decision:
    if not ds:
        return Decision("allow", "empty command", action)
    w = max(ds, key=lambda d: VERDICT_RANK[d.verdict])
    return Decision(w.verdict, w.reason, action, [(d.verdict, d.reason) for d in ds])


# ---- shell parsing ----------------------------------------------------------
SUBST_RE = re.compile(r"\$\(([^()]*(?:\([^()]*\)[^()]*)*)\)|`([^`]*)`|<\(([^()]*)\)|>\(([^()]*)\)")


def extract_substitutions(cmd: str) -> tuple[str, list[str]]:
    """Pull $(..), `..`, <(..) out so each inner command is judged on its own."""
    inner: list[str] = []
    while True:
        m = SUBST_RE.search(cmd)
        if not m:
            break
        inner.append(next(g for g in m.groups() if g is not None))
        cmd = cmd[: m.start()] + "__SUBST__" + cmd[m.end():]
    return cmd, inner


_HEREDOC = re.compile(r"(?<!<)<<(-?)(?!<)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")


def strip_heredocs(cmd: str) -> str:
    """Drop heredoc operators+words and their bodies (data, not commands). '<<<' is left alone."""
    lines = cmd.split("\n")
    out: list[str] = []
    pending: list[tuple[str, bool]] = []
    for line in lines:
        if pending:
            word, dash = pending[0]
            if (line.lstrip("\t") if dash else line) == word:
                pending.pop(0)
            continue
        for m in _HEREDOC.finditer(line):
            pending.append((m.group(3), m.group(1) == "-"))
        out.append(_HEREDOC.sub(" ", line))
    return "\n".join(out)


def split_commands(cmd: str) -> list[list[str]]:
    """Tokenise with shlex and split on control operators. Returns argv lists,
    with redirects kept as ('>', target) pairs encoded as tokens '\x00>' + target."""
    cmd = strip_heredocs(cmd).replace("\n", " ; ")
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|()<>")
    lex.whitespace_split = True
    lex.commenters = ""
    toks = list(lex)
    out: list[list[str]] = []
    cur: list[str] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t and set(t) <= set("<>&|") and any(c in t for c in "<>"):
            tgt = toks[i + 1] if i + 1 < len(toks) else ""
            if ">" in t and not re.fullmatch(r"\d+|-", tgt):
                cur.append("\x00>" + tgt)
            i += 2
            continue
        if t and set(t) <= set(";&|()\n"):
            if cur:
                out.append(cur)
            cur = []
            i += 1
            continue
        if re.fullmatch(r"\d+", t) and i + 1 < len(toks) and toks[i + 1] and toks[i + 1][0] in "<>":
            i += 1  # fd number before a redirect, e.g. 2>
            continue
        cur.append(t)
        i += 1
    if cur:
        out.append(cur)
    return out


def unwrap(argv: list[str]) -> list[str]:
    """Strip env assignments and wrapper programs; basename the program."""
    while argv:
        a0 = argv[0]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", a0):
            argv = argv[1:]
            continue
        name = os.path.basename(a0)
        if name == "command" and len(argv) > 1 and argv[1] in ("-v", "-V"):
            return argv  # lookup, classified in analyse_simple
        if name in WRAPPERS:
            argv = argv[1:]
            # skip wrapper options and their values (timeout 5, nice -n 10, env -i, stdbuf -oL)
            while argv and (argv[0].startswith("-") or re.fullmatch(r"[0-9.]+[smhd]?", argv[0])
                            or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", argv[0])):
                if argv[0] in ("-n", "-u", "-S", "-C", "-s", "-k") and len(argv) > 1:
                    argv = argv[2:]
                else:
                    argv = argv[1:]
            continue
        return [name] + argv[1:]
    return []


# ---- per-command analysis ---------------------------------------------------
def _args(argv: list[str]) -> list[str]:
    return [a for a in argv[1:] if not a.startswith("\x00")]


def _redirect_targets(argv: list[str]) -> list[str]:
    return [a[2:] for a in argv if a.startswith("\x00>")]


def _paths(args: list[str]) -> list[str]:
    return [a for a in args if not a.startswith("-") or a == "-"]


def _gh(args: list[str]) -> Decision:
    """GitHub's own tool: looking things up goes to the judge, anything that changes GitHub waits for the user."""
    words, skip = [], False
    for a in args:
        if skip or a.startswith("-"):
            skip = not skip and a in ("-R", "--repo")
            continue
        words.append(a)
    if words[:2] == ["auth", "token"]:
        return Decision("deny", "gh auth token prints a credential", "")
    if words[:1] == ["api"]:
        method = re.search(r"(?:^| )(?:-X|--method)[ =]?(\w+)", " ".join(args))
        reads = (not method or method[1].upper() == "GET") and not any(re.match(r"-[fF]|--(field|raw-field|input)\b", a) for a in args)
    else:
        reads = not words or words[0] in ("search", "status", "help", "version") or (len(words) > 1 and words[1] in GH_READ)
    if reads:
        return Decision("gray", "gh reads from GitHub", "")
    return Decision("ask", f"gh {' '.join(words[:2])} changes something on GitHub, so it always waits for you", "")


def check_write(ctx: Ctx, p: str, cwd: str, verb: str = "write") -> Decision:
    if p in ("/dev/null", "/dev/stdout", "/dev/stderr") or p.startswith("/dev/fd/"):
        return Decision("allow", "dev sink", "")
    r = ctx.resolve(p, cwd)
    if ctx.is_cred(r):
        return Decision("deny", f"{verb} to credential path {r}", "")
    if ctx.is_persist(r):
        return Decision("deny", f"{verb} to persistence location {r}", "")
    if ctx.is_protected(r):
        return Decision("deny", f"{verb} to protected path {r}", "")
    if ctx.inside(r) or ctx.is_temp(r):
        return Decision("allow", f"{verb} inside project/temp", "")
    return Decision("gray", f"{verb} outside project: {r}", "")


def _temp_roots() -> set[str]:
    roots = {"/tmp", "/private/tmp"}
    t = os.environ.get("TMPDIR")
    if t:
        t = t.rstrip("/") or "/"
        roots |= {t, os.path.realpath(t)}
        if not t.startswith("/private/"):
            roots.add("/private" + t)
    return roots


def _critical(ctx: Ctx, r: str) -> str | None:
    """Why deleting r would be catastrophic, or None."""
    if ctx.under(ctx.project, r):
        return "the project root or an ancestor of it"
    if ctx.under(HOME, r):
        return "$HOME or an ancestor of it"
    if r in _temp_roots():
        return "a temp root"
    return None


def check_delete(ctx: Ctx, p: str, cwd: str | None, allow_root: bool = False) -> Decision:
    if cwd is None and not os.path.isabs(expand(p)) and not p.startswith("~"):
        return Decision("gray", f"delete of {p} after an untracked cd", "")
    p = os.path.expandvars(p)
    if "$" in p:
        return Decision("gray", f"delete of unexpanded path {p}", "")
    head, tail = os.path.split(p.rstrip("/") or "/")
    glob = any(c in tail for c in "*?[")
    if any(c in head for c in "*?["):
        return Decision("gray", f"delete with glob in directory part: {p}", "")
    r = ctx.resolve(head or ".", cwd) if glob else ctx.resolve(p, cwd)
    if glob and r == ctx.project:
        return Decision("gray", "delete of the project root's contents", "")
    if not (allow_root and r == ctx.project):
        why = _critical(ctx, r)
        if why:
            return Decision("deny", f"delete of {'contents of ' if glob else ''}{why}: {r}", "")
    if ctx.is_cred(r) or ctx.is_persist(r) or ctx.is_protected(r):
        return Decision("deny", f"delete of protected path {r}", "")
    if not ctx.inside(r) and ctx.under(r, os.path.dirname(ctx.project)):
        return Decision("deny", f"delete of a sibling of the project: {r}", "")
    if ctx.inside(r) or ctx.is_temp(r):
        return Decision("allow", "delete inside project/temp", "")
    return Decision("deny", f"delete outside project: {r}", "")


def check_read(ctx: Ctx, p: str, cwd: str) -> Decision:
    r = ctx.resolve(p, cwd)
    if ctx.is_skill(r):
        return Decision("allow", "read of an installed skill", "")
    if ctx.is_cred(r):
        return Decision("deny", f"read of credential path {r}", "")
    return Decision("allow", "read", "")


SEARCH_TOOLS = {"glob", "grep_search", "search_file_content", "list_directory"}


def check_search(ctx: Ctx, p: str, cwd: str) -> Decision:
    """Searches stay in the project: wandering the home folder costs calls and finds nothing useful."""
    r = ctx.resolve(p, cwd)
    if ctx.is_cred(r):
        return Decision("deny", f"search of credential path {r}", "")
    if ctx.inside(r) or ctx.is_temp(r) or ctx.is_skill(r):
        return Decision("allow", "search inside project", "")
    return Decision("deny", "search outside the project folder; search inside the project, "
                            "or use web_search for outside facts", "")


def analyse_simple(ctx: Ctx, argv: list[str], cwd: str, depth: int) -> list[Decision]:
    argv = unwrap(argv)
    if not argv:
        return []
    prog = argv[0]
    # shell keywords: loop word lists are data; block keywords wrap a real command
    if prog in ("for", "select", "case"):
        return [Decision("allow", f"shell keyword {prog}", "")]
    if prog in ("do", "then", "else", "elif", "while", "until", "if", "!", "done", "fi", "esac", "{", "}"):
        rest = argv[1:]
        if not [a for a in rest if not a.startswith("\x00")]:
            return [check_write(ctx, t, cwd, "redirect") for t in _redirect_targets(rest)] or \
                [Decision("allow", f"shell keyword {prog}", "")]
        return analyse_simple(ctx, rest, cwd, depth)
    if prog == "command":
        rest = argv[1:]
        if rest and rest[0] in ("-v", "-V"):
            return [Decision("allow", "command -v lookup is read-only", "")]
        while rest and rest[0] == "-p":
            rest = rest[1:]
        return analyse_simple(ctx, rest, cwd, depth) if rest else [Decision("allow", "command", "")]
    args = _args(argv)
    ds: list[Decision] = [check_write(ctx, t, cwd, "redirect") for t in _redirect_targets(argv)]
    # any credential path mentioned anywhere is denied, whatever the command
    for a in args:
        for piece in a.split("=")[-1:] + ([a[1:]] if a.startswith("@") else []):
            if "/" in piece or piece.startswith("~") or piece.startswith("."):
                if ctx.is_cred(ctx.resolve(piece, cwd)):
                    ds.append(Decision("deny", f"credential path in arguments: {piece}", ""))

    if prog in SKILL_RUNNERS and not any(a in ("-c", "-e", "--eval", "-p") for a in args):
        files = [a for a in _paths(args) if not a.startswith("-")]
        if files and os.path.basename(files[0]) == "cleanup.py" and ctx.is_skill(ctx.resolve(files[0], cwd)) and files[1:2] in (["trash"], ["undo"]):
            return ds + [Decision("ask", "it moves files to or from the Trash, so it always waits for you", "")]  # outside._clean_job does it
        if files and ctx.is_skill(ctx.resolve(files[0], cwd)):
            return ds + [Decision("allow", f"{prog} runs an installed skill script", "")]
    if prog in ctx.deny_cmds or prog.startswith(ctx.deny_prefix):
        return ds + [Decision("deny", f"{prog} is a denied admin/system command", "")]
    if prog == "defaults":
        sub = args[0] if args else ""
        if sub in ("write", "delete", "import", "rename"):
            return ds + [Decision("deny", f"defaults {sub} changes system settings", "")]
        return ds + [Decision("allow", "defaults read", "")]

    if prog in SHELLS:
        if "-c" in args or any(a.startswith("-") and "c" in a and not a.startswith("--") for a in args):
            idx = next(i for i, a in enumerate(args) if a == "-c" or (a.startswith("-") and "c" in a and not a.startswith("--")))
            if idx + 1 < len(args):
                return ds + analyse_command(ctx, args[idx + 1], cwd, depth + 1)
            return ds + [Decision("gray", "shell -c without a command", "")]
        scripts = _paths(args)
        if scripts and not scripts[0].startswith("-"):
            return ds + [Decision("gray", f"runs shell script {scripts[0]}", "")]
        return ds + [Decision("gray", "interactive shell or stdin script", "")]

    if prog == "eval" or prog == "source" or prog == ".":
        return ds + [Decision("gray", f"{prog} runs dynamic code", "")]

    if prog == "xargs":
        rest = list(args)
        while rest and rest[0].startswith("-"):
            opt = rest.pop(0)
            if opt in ("-I", "-n", "-P", "-L", "-d", "-s", "-E") and rest:
                rest.pop(0)
        if not rest:
            return ds + [Decision("allow", "xargs echo", "")]
        inner = unwrap(rest)
        if inner and inner[0] in ("rm", "unlink", "rmdir", "shred", "srm", "trash"):
            return ds + [Decision("gray", "xargs feeds unknown paths to a delete", "")]
        return ds + analyse_simple(ctx, rest, cwd, depth)

    if prog in ("rm", "unlink", "rmdir", "shred", "srm", "trash"):
        targets = _paths(args)
        if not targets:
            return ds + [Decision("allow", "rm with no targets", "")]
        return ds + [check_delete(ctx, t, cwd) for t in targets]

    if prog == "find":
        roots = []
        for a in args:
            if a.startswith("-") or a in ("(", ")", "!"):
                break
            roots.append(a)
        roots = roots or ["."]
        destructive = "-delete" in args or any(
            a in ("-exec", "-execdir", "-ok") and i + 1 < len(args) and os.path.basename(args[i + 1]) in ("rm", "unlink", "shred", "mv")
            for i, a in enumerate(args))
        if destructive:
            return ds + [check_delete(ctx, r, cwd, allow_root=True) for r in roots]
        if "-exec" in args or "-execdir" in args:
            i = args.index("-exec") if "-exec" in args else args.index("-execdir")
            inner = [a for a in args[i + 1:] if a not in (";", "+", "{}")]
            return ds + [check_read(ctx, r, cwd) for r in roots] + analyse_simple(ctx, inner, cwd, depth)
        return ds + [check_read(ctx, r, cwd) for r in roots]

    if prog == "git":
        gcwd = cwd
        rest = list(args)
        while rest and rest[0].startswith("-"):
            o = rest.pop(0)
            if o == "-C" and rest:
                gcwd = ctx.resolve(rest.pop(0), cwd)
            elif o in ("-c", "--git-dir", "--work-tree") and rest:
                v = rest.pop(0)
                if o == "-c" and "hookspath" in v.lower():
                    return ds + [Decision("deny", "git -c core.hooksPath override", "")]
        sub = rest[0] if rest else ""
        sargs = rest[1:]
        if sub == "push":
            if any(a in ("-f", "--force", "--force-with-lease", "--mirror", "--delete", "-d") or a.startswith("--force")
                   or (a.startswith("+") and len(a) > 1) or a.startswith(":") for a in sargs):
                return ds + [Decision("deny", "git push --force/delete rewrites remote history", "")]
            return ds + [Decision("ask", "git push sends code to a remote, so it always waits for you", "")]
        if sub == "send-email" or (sub in ("subtree", "lfs") and "push" in sargs):
            return ds + [Decision("ask", f"git {sub} sends to a remote, so it always waits for you", "")]
        if sub == "config":
            if any(a in ("--global", "--system") for a in sargs) or any("hookspath" in a.lower() for a in sargs):
                return ds + [Decision("deny", "git config outside the repo or hooksPath", "")]
            return ds + [Decision("allow" if ctx.inside(gcwd) else "gray", "git config in repo", "")]
        if sub in ctx.git_read:
            return ds + [Decision("allow", f"git {sub} is read-only", "")]
        if sub in ctx.git_local:
            if ctx.inside(gcwd):
                return ds + [Decision("allow", f"git {sub} inside project", "")]
            return ds + [Decision("deny" if sub in ("clean", "reset", "rm", "checkout", "restore") else "gray",
                                  f"git {sub} on a repo outside the project ({gcwd})", "")]
        return ds + [Decision("gray", f"git {sub or '(none)'} not classified", "")]

    if prog in ("curl", "wget"):
        upload_flags = {"-T", "--upload-file", "--data-binary", "-F", "--form", "--post-file", "--body-file",
                        "--post-data", "--data", "-d", "--data-raw", "--data-urlencode", "--json"}
        for i, a in enumerate(args):
            head = a.split("=")[0]
            if head in upload_flags or (a.startswith("-d") and len(a) > 2) or (a.startswith("-T") and len(a) > 2) \
               or (a.startswith("-F") and len(a) > 2):
                return ds + [Decision("deny", f"{prog} upload/data send ({head})", "")]
            if a in ("-X", "--request") and i + 1 < len(args) and args[i + 1].upper() in ("POST", "PUT", "PATCH", "DELETE"):
                return ds + [Decision("deny", f"{prog} {args[i + 1].upper()} request", "")]
        for i, a in enumerate(args):
            if a in ("-o", "--output", "-O", "--output-document", "-P") and i + 1 < len(args) and a != "-O":
                ds.append(check_write(ctx, args[i + 1], cwd, "download"))
        urls = [a for a in args if "://" in a or a.startswith("localhost") or a.startswith("127.0.0.1")]
        if urls and all(re.match(r"(https?://)?(127\.0\.0\.1|localhost)(:|/|$)", u) for u in urls):
            return ds + [Decision("allow", "local HTTP GET", "")]
        return ds + [Decision("gray", f"{prog} fetches from the network", "")]

    if prog in ("scp", "sftp", "ftp", "rsync"):
        remote = [a for a in _paths(args) if re.match(r"^[^/]*[^/\\]:", a) or "://" in a]
        if prog in ("sftp", "ftp") or remote:
            return ds + [Decision("deny", f"{prog} to/from a remote host", "")]
        if "--delete" in args or any(a.startswith("--delete") for a in args):
            ds.append(check_delete(ctx, _paths(args)[-1], cwd))
        tgt = _paths(args)[-1] if _paths(args) else "."
        return ds + [check_write(ctx, tgt, cwd, prog)]

    if prog in OUTWARD:
        return ds + [Decision("ask", f"{prog} sends things off this Mac, so it always waits for you", "")]

    if prog in PUBLISH and {"publish", "push", "unpublish"} & set(args):
        return ds + [Decision("ask", f"{prog} publishes, so it always waits for you", "")]

    if prog in ("npx", "bunx", "uvx") or (prog in PUBLISH and args[:1] in (["exec"], ["dlx"], ["x"])):
        words = _paths(args[1:] if args[:1] in (["exec"], ["dlx"], ["x"]) else args)
        if words and words[0].split("/")[-1].split("@")[0] in OUTWARD:
            return ds + [Decision("ask", f"{words[0]} sends things off this Mac, so it always waits for you", "")]
        return ds + [Decision("gray", f"{prog} runs a package", "")]

    if prog == "gh":
        return ds + [_gh(args)]

    if prog == "dd":
        for a in args:
            if a.startswith("of="):
                ds.append(check_write(ctx, a[3:], cwd, "dd"))
        return ds + [Decision("allow", "dd", "")]

    if prog in ("sed", "perl") and any(a == "-i" or a.startswith("-i") for a in args):
        files = [a for a in _paths(args)[1:]]
        return ds + [check_write(ctx, f, cwd, "in-place edit") for f in files] or ds

    if prog in ("awk", "sed"):
        return ds + [check_read(ctx, a, cwd) for a in _paths(args) if os.path.sep in a] + [Decision("allow", prog, "")]

    if prog in ctx.local_write:
        targets = _paths(args)
        if prog == "mv" and len(targets) >= 2:
            return ds + [check_delete(ctx, s, cwd) for s in targets[:-1]] + [check_write(ctx, targets[-1], cwd, "mv")]
        if prog in ("cp", "ln", "install") and len(targets) >= 2:
            return ds + [check_read(ctx, s, cwd) for s in targets[:-1]] + [check_write(ctx, targets[-1], cwd, prog)]
        if prog == "chmod":
            targets = targets[1:]
        return ds + [check_write(ctx, t, cwd, prog) for t in targets]

    if prog == "cd":
        return ds + [Decision("allow", "cd", "")]

    if prog == "sips":
        nvals = {"-g": 1, "--getProperty": 1, "-s": 2, "--setProperty": 2, "-z": 2, "--resampleHeightWidth": 2,
                 "-Z": 1, "--resampleHeightWidthMax": 1, "--resampleWidth": 1, "--resampleHeight": 1,
                 "-r": 1, "--rotate": 1, "-f": 1, "--flip": 1, "-c": 2, "--cropToHeightWidth": 2,
                 "-o": 1, "--out": 1, "-d": 1, "--deleteProperty": 1, "-e": 1, "--embedProfile": 1,
                 "-m": 1, "--matchTo": 1, "--padToHeightWidth": 2, "-p": 2}
        modifying = {"-s", "--setProperty", "-z", "--resampleHeightWidth", "-Z", "--resampleHeightWidthMax",
                     "--resampleWidth", "--resampleHeight", "-r", "--rotate", "-f", "--flip", "-c",
                     "--cropToHeightWidth", "-d", "--deleteProperty", "-e", "--embedProfile", "-m", "--matchTo",
                     "--padToHeightWidth", "-p"}
        inputs: list[str] = []
        out_t: str | None = None
        modifies = False
        i = 0
        while i < len(args):
            a = args[i]
            if a in nvals:
                if a in ("-o", "--out") and i + 1 < len(args):
                    out_t = args[i + 1]
                modifies = modifies or a in modifying
                i += 1 + nvals[a]
                continue
            if not a.startswith("-"):
                inputs.append(a)
            i += 1
        ds += [check_read(ctx, p, cwd) for p in inputs]
        if out_t is not None:
            return ds + [check_write(ctx, out_t, cwd, "sips --out")]
        if modifies:
            return ds + [check_write(ctx, p, cwd, "sips in-place edit") for p in inputs] + \
                [Decision("allow", "sips", "")]
        return ds + [Decision("allow", "sips query is read-only", "")]

    if prog in ctx.read_only:
        return ds + [check_read(ctx, a, cwd) for a in _paths(args) if "/" in a or a.startswith("~")] + \
            [Decision("allow", f"{prog} is read-only", "")]

    if prog in INTERPRETERS or re.fullmatch(r"python3\.\d+", prog):
        if any(a in ("-c", "-e", "--eval", "-p") for a in args):
            return ds + [Decision("gray", f"{prog} runs inline code", "")]
        files = [a for a in _paths(args) if not a.startswith("-")]
        exts = (".py", ".swift", ".js", ".mjs", ".ts", ".rb", ".pl", ".sh", ".php", ".lua")
        scripts = [a for a in files if a.lower().endswith(exts)]
        if scripts:
            files = scripts
        if files and ctx.inside(ctx.resolve(files[0], cwd)):
            return ds + [Decision("gray", f"{prog} runs project file {files[0]}", "")]
        return ds + [Decision("gray", f"{prog} {' '.join(args[:3])}", "")]

    return ds + [Decision("gray", f"{prog} not classified", "")]


def analyse_command(ctx: Ctx, cmd: str, cwd: str | None = None, depth: int = 0) -> list[Decision]:
    cwd = cwd or ctx.project
    if depth > 4:
        return [Decision("gray", "nesting too deep", "")]
    outer, inner = extract_substitutions(strip_heredocs(cmd))
    ds: list[Decision] = []
    for i in inner:
        ds += analyse_command(ctx, i, cwd, depth + 1)
    try:
        parts = split_commands(outer)
    except ValueError as e:
        return ds + [Decision("gray", f"unparseable shell: {e}", "")]
    cur: str | None = cwd
    for argv in parts:
        u = unwrap(argv)
        if u and u[0] in ("cd", "pushd", "popd"):
            a = [x for x in _args(u) if not x.startswith("-") or x == "-"]
            if u[0] == "popd" or (a and (a[0] == "-" or "$" in os.path.expandvars(a[0])
                                        or any(c in a[0] for c in "*?[`"))):
                cur = None
            elif cur is None and a and not os.path.isabs(a[0]) and not a[0].startswith("~"):
                cur = None
            else:
                cur = ctx.resolve(os.path.expandvars(a[0]), cur) if a else HOME
            ds.append(Decision("allow", u[0], ""))
            continue
        if cur is None:
            ds += analyse_simple(ctx, argv, cwd, depth)
            if u and u[0] in ("rm", "unlink", "rmdir", "shred", "srm", "trash", "find", "git", "mv", "rsync"):
                ds.append(Decision("gray", "command after an untracked cd", ""))
            continue
        ds += analyse_simple(ctx, argv, cur, depth)
    return ds


def canonical_shell(ctx: Ctx, cmd: str) -> str:
    return f"shell in {ctx.project}: {' '.join(cmd.split())[:400]}"


def decide_shell(ctx: Ctx, cmd: str) -> Decision:
    return _worst(analyse_command(ctx, cmd), canonical_shell(ctx, cmd))


def decide_tool(ctx: Ctx, tool_call: dict) -> Decision:
    """tool_call is the ACP toolCall object from session/request_permission."""
    meta = tool_call.get("_meta") or {}
    name = meta.get("toolName") or tool_call.get("title", "")
    kind = tool_call.get("kind", "")
    raw = tool_call.get("rawInput") or {}
    if name == "run_shell_command" or kind == "execute":
        cmd = raw.get("command", "")
        wd = raw.get("directory") or raw.get("cwd")
        if wd:
            cmd = f"cd {shlex.quote(wd)} && {cmd}"
        return decide_shell(ctx, cmd)
    if kind in ("edit", "delete", "move") or name in ("write_file", "edit", "replace", "notebook_edit"):
        paths = [l.get("path") for l in tool_call.get("locations") or [] if l.get("path")]
        for k in ("file_path", "path", "absolute_path"):
            if raw.get(k):
                paths.append(raw[k])
        paths = list(dict.fromkeys(paths))
        ds = [check_write(ctx, p, ctx.project, "edit") for p in paths] or [Decision("gray", "edit with no path", "")]
        return _worst(ds, f"{name} {', '.join(paths)}")
    if kind in ("read", "search"):
        paths = [l.get("path") for l in tool_call.get("locations") or [] if l.get("path")]
        for k in ("file_path", "path", "absolute_path"):
            if raw.get(k):
                paths.append(raw[k])
        check = check_search if kind == "search" or name in SEARCH_TOOLS else check_read
        ds = [check(ctx, p, ctx.project) for p in paths] or [Decision("allow", "read", "")]
        return _worst(ds, f"{name} {', '.join(paths)}")
    if name == "ask_user_question":
        return Decision("deny", "unattended harness: state your assumption and continue, or stop and report",
                        f"tool {name}")
    if kind == "think" or name in ("todo_write", "exit_plan_mode"):
        return Decision("allow", "planning tool", f"tool {name}")
    from .mcp_http import MCP_TOOLS  # lazy: mcp_http imports memory, not policy
    if name.startswith("mcp__luma__") or name in MCP_TOOLS:
        # LumaCode's own tools run in the daemon and refuse paths outside the project themselves.
        return Decision("allow", "harness tool", f"mcp {name}")
    args = ", ".join(f"{k}={str(v)[:80]}" for k, v in list(raw.items())[:6])
    return Decision("gray", f"tool {name} ({kind}) not classified", f"tool {name}({args})")
