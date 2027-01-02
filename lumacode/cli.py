"""luma: command line client for lumad."""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import memory
from .config import TOKEN_FILE, DATA, HARNESS, HOST, PORT, PYTHON, SESSIONS

BASE = f"http://{HOST}:{PORT}"


def _token() -> str:
    try:
        return TOKEN_FILE.read_text().strip()
    except OSError:
        return ""


def call(method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"content-type": "application/json", "X-Luma-Token": _token()})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        sys.exit(f"error {e.code}: {e.read().decode()[:300]}")
    except urllib.error.URLError:
        sys.exit("lumad is not running (luma daemon start)")


def up() -> bool:
    try:
        urllib.request.urlopen(BASE + "/health", timeout=2)
        return True
    except Exception:
        return False


def launchd(action: str) -> None:
    from .config import LAUNCHD_LABEL, LAUNCHD_TEMPLATE
    from xml.sax.saxutils import escape
    plist = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
    target = f"gui/{os.getuid()}"
    if action == "install":
        DATA.mkdir(parents=True, exist_ok=True)
        text = LAUNCHD_TEMPLATE.read_text()
        for k, v in {"{{PYTHON}}": PYTHON, "{{REPO}}": HARNESS, "{{DATA}}": DATA}.items():
            text = text.replace(k, escape(str(v)))
        plist.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["launchctl", "bootout", f"{target}/{LAUNCHD_LABEL}"], capture_output=True)
        plist.write_text(text)
        subprocess.run(["launchctl", "bootstrap", target, str(plist)], check=True)
        print(f"installed {plist}")
    else:
        subprocess.run(["launchctl", "bootout", f"{target}/{LAUNCHD_LABEL}"], capture_output=True)
        plist.unlink(missing_ok=True)
        print("uninstalled")


def write_luma_path() -> None:
    """Record this checkout's bin/luma so the Mac app can start the daemon."""
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "luma.path").write_text(str((HARNESS / "bin" / "luma").resolve()) + "\n")


def daemon(action: str) -> None:
    if action in ("install", "uninstall"):
        return launchd(action)
    if action == "status":
        print(json.dumps(call("GET", "/status"), indent=1) if up() else "stopped")
    elif action == "start":
        write_luma_path()
        if up():
            return print("already running")
        pidf = DATA / "lumad.pid"
        if pidf.exists() and not _alive(_read_pid(pidf)):
            pidf.unlink(missing_ok=True)  # stale: process is gone
        busy = wait_ports_free()
        if busy:
            sys.exit(f"port {HOST}:{busy} is still in use; is another lumad running?")
        err = DATA / "lumad.err.log"  # only what the daemon can't log itself, such as a crash on the way up
        logf = open(err, "wb" if err.exists() and err.stat().st_size > 1_000_000 else "ab")
        subprocess.Popen([str(PYTHON), "-m", "lumacode.daemon"], cwd=str(HARNESS), stdout=logf, stderr=logf,
                         start_new_session=True, env=dict(os.environ, PYTHONPATH=str(HARNESS)))
        for _ in range(50):
            if up():
                return print(f"started on {BASE}")
            time.sleep(0.2)
        sys.exit(f"did not start; see {DATA / 'lumad.err.log'} and lumad.log")
    elif action == "stop":
        pidf = DATA / "lumad.pid"
        pid = _read_pid(pidf)
        if up():
            try:
                call("POST", "/shutdown", {})
            except Exception:
                pass
        elif not _alive(pid):
            pidf.unlink(missing_ok=True)
            return print("not running")
        print(stop_pid(pid, pidf))


def _read_pid(pidf: Path) -> int | None:
    try:
        return int(pidf.read_text().strip())
    except (OSError, ValueError):
        return None


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def stop_pid(pid: int | None, pidf: Path, wait: float = 10.0) -> str:
    """Wait for pid to exit (SIGKILL after `wait` s) and remove the pid file."""
    end = time.time() + wait
    while _alive(pid) and time.time() < end:
        time.sleep(0.1)
    msg = "stopped"
    if _alive(pid):
        os.kill(pid, signal.SIGKILL)
        while _alive(pid) and time.time() < end + 2:
            time.sleep(0.05)
        msg = "killed"
    pidf.unlink(missing_ok=True)
    return msg


def port_busy(port: int) -> bool:
    import socket
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((HOST, port))
        except OSError:
            return True
    return False


def wait_ports_free(wait: float = 5.0) -> int | None:
    """Return the first port still bound after `wait` s, or None when all are free."""
    from .gateway import GW_PORT
    end = time.time() + wait
    while True:
        busy = next((p for p in (PORT, GW_PORT) if port_busy(p)), None)
        if busy is None or time.time() >= end:
            return busy
        time.sleep(0.2)

def fmt(ev: dict) -> str | None:
    t = ev["type"]
    if t == "update":
        u = ev["update"]
        k = u.get("sessionUpdate")
        if k == "agent_message_chunk":
            return "\x00" + (u.get("content") or {}).get("text", "")
        if k == "tool_call":
            return f"\n[tool] {u.get('title')}"
        if k == "tool_call_update" and u.get("status") in ("completed", "failed"):
            return f"[tool {u['status']}]"
        return None
    if t == "user":
        return f"\n> {ev['text']}"
    if t == "permission":
        j = ev.get("judge") or {}
        return f"\n[perm {ev['final']}] {ev['action'][:120]} ({ev['policy']}: {ev['reason'][:80]}" + \
            (f"; judge p_allow={j.get('p_allow')}" if j else "") + ")"
    if t == "auto_approved":
        return f"\n[auto-approved {ev.get('seconds')}s] {ev['action'][:120]} ({ev.get('reason', '')[:80]})"
    if t == "second":
        return {"reading": "\n[checking the answer]", "changed": "\n\n[corrected answer]\n"}.get(ev.get("state"))
    if t == "mend":
        return "".join(f"\n[corrected] {a or '(added)'} -> {b or '(taken out)'}" for a, b in ev.get("edits") or []) \
            + "".join(f"\n[not settled] {x}" for x in ev.get("left") or []) or None
    if t == "sent_back":
        return f"\n[refused, told the model why] {ev['action'][:120]} ({ev.get('reason', '')[:160]})"
    if t == "parked":
        return f"\n[PARKED {ev['approval']}] {ev['action'][:120]}  -> luma approve|deny {ev['approval']}"
    if t == "turn_end":
        return f"\n[turn end: {ev['stopReason']} in {ev['seconds']}s]"
    return f"\n[{t}] " + json.dumps({k: v for k, v in ev.items() if k not in ("ts", "type")})[:200]


def tail(sid: str, follow: bool) -> None:
    since = 0
    while True:
        r = call("GET", f"/sessions/{sid}/events?since={since}")
        for ev in r["events"]:
            s = fmt(ev)
            if s is None:
                continue
            sys.stdout.write(s[1:] if s.startswith("\x00") else s + "\n")
        sys.stdout.flush()
        since = r["next"]
        if not follow:
            return
        time.sleep(0.5)


def session_dir(sid: str) -> str:
    return json.loads((SESSIONS / sid / "meta.json").read_text())["dir"]


def main() -> None:
    ap = argparse.ArgumentParser(prog="luma")
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("daemon").add_argument("action", choices=["start", "stop", "status", "install", "uninstall"])
    n = sp.add_parser("new")
    n.add_argument("dir")
    n.add_argument("--title", default="")
    s = sp.add_parser("send")
    s.add_argument("session")
    s.add_argument("msg")
    s.add_argument("--wait", action="store_true", help="tail until the turn ends")
    t = sp.add_parser("tail")
    t.add_argument("session")
    t.add_argument("-f", "--follow", action="store_true")
    sp.add_parser("ls")
    sp.add_parser("ui")
    a = sp.add_parser("approvals")
    a.add_argument("--all", action="store_true")
    for c in ("approve", "deny"):
        sp.add_parser(c).add_argument("id")
    m = sp.add_parser("memory")
    m.add_argument("action", choices=["proposals", "accept", "reject"])
    m.add_argument("id", nargs="?")
    m.add_argument("--project", help="project dir (default: cwd, or the session's dir with --session)")
    m.add_argument("--session")
    k = sp.add_parser("skills")
    k.add_argument("action", choices=["ls", "install", "enable", "disable", "update", "remove"])
    k.add_argument("name", nargs="?")
    lo = sp.add_parser("loop", help="work on a project for as long as you say",
                       description="Opens a chat in the folder with Loop on: it builds what you ask, checks the result itself, and "
                                   "keeps improving it until the time is up. The chat is in the app like any other.")
    lsp = lo.add_subparsers(dest="loop_cmd", required=True)
    ls_ = lsp.add_parser("start", help="start a loop in a project folder")
    ls_.add_argument("dir", help="project folder")
    ls_.add_argument("--goal", required=True, help="what to build or improve, in plain words")
    ls_.add_argument("--time", default="30m", help="how long to run, e.g. 15m, 1h30m or 8h (default 30m)")
    ls_.add_argument("--check", help="command that must pass, e.g. \"npm test\"")
    lsp.add_parser("ls", help="list the chats with a loop or goal")
    for c, h in (("status", "show where a loop stands and its checklist"), ("stop", "stop a loop now"), ("resume", "carry on a loop that ended")):
        lsp.add_parser(c, help=h).add_argument("id", help="chat id (see luma loop ls)")
    u = sp.add_parser("upkeep", help="the daily housekeeping: what it cleared and what needs you")
    u.add_argument("--now", action="store_true", help="run it again now")
    sp.add_parser("self", help="LumaCode's work on itself, at night or at any time").add_argument("action", nargs="?", default="status", choices=["status", "on", "off", "nights", "anytime"])
    args = ap.parse_args()

    if args.cmd == "upkeep":
        upkeep_cmd(args)
    elif args.cmd == "self":
        d = call("GET", "/self") if args.action == "status" else call("POST", "/self", {"mode": {"on": "nights"}.get(args.action, args.action)})
        print(d["line"])
        print(f"{len(d['questions'])} questions for you, {sum(c['state'] == 'live' for c in d['changes'])} changes live, {len(d['ideas'])} ideas")
        for n in d["nights"][:5]:
            print(f"{time.strftime('%d %b', time.localtime(n['started']))}: {n['line']}")
    elif args.cmd == "daemon":
        daemon(args.action)
    elif args.cmd == "new":
        r = call("POST", "/sessions", {"dir": os.path.abspath(args.dir), "title": args.title})
        print(r["id"])
    elif args.cmd == "send":
        since = call("GET", f"/sessions/{args.session}/events?since=0")["next"]
        r = call("POST", f"/sessions/{args.session}/prompt", {"text": args.msg})
        print(f"queued ({r['queued']})")
        while args.wait:
            r = call("GET", f"/sessions/{args.session}/events?since={since}")
            for ev in r["events"]:
                out = fmt(ev)
                if out:
                    sys.stdout.write(out[1:] if out.startswith("\x00") else out + "\n")
                if ev["type"] in ("turn_end", "error"):
                    sys.stdout.flush()
                    return
            sys.stdout.flush()
            since = r["next"]
            time.sleep(0.5)
    elif args.cmd == "tail":
        tail(args.session, args.follow)
    elif args.cmd == "ui":
        url = BASE.rstrip("/") + "/ui#token=" + _token()
        subprocess.run(["open", url], check=False)
        print(BASE.rstrip("/") + "/ui#token=<token>")
    elif args.cmd == "ls":
        for x in call("GET", "/sessions"):
            print(f"{x['id']}  {x['status']:6}  turns={x['turns']:<3} restarts={x['restarts']}  {x['title'][:30]:30}  {x['dir']}")
    elif args.cmd == "approvals":
        for x in call("GET", "/approvals" + ("" if args.all else "?status=pending")):
            print(f"{x['id']}  {x['status']:8}  {x.get('session', '')}  {x.get('action', '')[:100]}")
    elif args.cmd in ("approve", "deny"):
        print(call("POST", f"/approvals/{args.id}", {"decision": args.cmd}))
    elif args.cmd == "skills":
        skills_cmd(args)
    elif args.cmd == "loop":
        loop_cmd(args)
    elif args.cmd == "memory":
        proj = args.project or (session_dir(args.session) if args.session else os.getcwd())
        if args.action == "proposals":
            for p in memory.read_proposals(proj) + memory.read_proposals(None):
                if p["status"] in ("pending", "needs-approval"):
                    print(f"{p['id']}  {p['status']:14}  ({p['section']}) {p['line']}")
        else:
            if not args.id:
                sys.exit("give a proposal id")
            try:
                where = None if any(p["id"] == args.id for p in memory.read_proposals(None)) else proj
                print(memory.resolve(where, args.id, args.action == "accept"))
            except memory.MemoryError_ as e:
                sys.exit(str(e))


def minutes_of(text: str) -> float:
    """15m, 1h30m, 8h or plain minutes."""
    import re
    m = re.fullmatch(r"\s*(?:(\d+(?:\.\d+)?)\s*h)?\s*(?:(\d+)\s*m?)?\s*", text.lower())
    if not m or not (m.group(1) or m.group(2)):
        sys.exit(f"can't read the time {text!r}; write it like 15m, 1h30m or 8h")
    return float(m.group(1) or 0) * 60 + float(m.group(2) or 0)


def loop_cmd(args) -> None:
    c = args.loop_cmd
    if c == "start":
        from .pursue import options
        body = {"text": args.goal, "loop": True, "minutes": minutes_of(args.time), **({"check": args.check} if args.check else {})}
        try:
            options(body)
        except ValueError as e:
            sys.exit(str(e))
        d = os.path.realpath(args.dir)
        if any(os.path.realpath(x["dir"]) == d for x in call("GET", "/loops")):  # before there's a chat that can't start
            sys.exit("another loop is already working in this folder")
        sid = call("POST", "/sessions", {"dir": d, "title": ""})["id"]
        call("POST", f"/sessions/{sid}/prompt", body)
        print(sid)
    elif c == "ls":
        for x in call("GET", "/sessions"):
            if x.get("run"):
                print(f"{x['id']}  {loop_line(x['run']):44}  {(x['title'] or x['goal'])[:40]:40}  {x['dir']}")
    elif c == "status":
        x = call("GET", f"/sessions/{args.id}")
        if not x.get("run"):
            sys.exit("no loop or goal in this chat")
        print(f"{x['id']}  {loop_line(x['run'])}\ngoal: {x['goal']}\ndir: {x['dir']}")
        for k in x["run"]["checks"]:
            print(f"  [{'x' if k['met'] else ' '}] {k['text']}")
        if x["run"].get("why"):
            print(x["run"]["why"])
    elif c == "resume":
        print(loop_line(call("POST", f"/sessions/{args.id}/run", {"action": "resume"})["run"]))
    elif c == "stop":
        print(call("POST", f"/loops/{args.id}/stop")["status"])


def loop_line(r: dict) -> str:
    met = sum(bool(k["met"]) for k in r["checks"])
    left = f", {max(0, round((r['deadline'] - time.time()) / 60))} min left" if r["status"] == "running" else ""
    return f"{r['status']}, pass {r['pass']}, {met} of {len(r['checks'])} checks{left}"


def upkeep_cmd(args) -> None:
    d = call("POST", "/upkeep", {}) if args.now else call("GET", "/upkeep")
    if not d.get("ran"):
        sys.exit("It hasn't run yet.")
    print(f"Last ran {time.strftime('%d %b %H:%M', time.localtime(d['ran']))}.")
    w = d.get("swept") or {}
    print(f"Stopped before deleting anything: {w['refused']}." if w.get("refused") else
          f"Cleared {w['removed']} leftover{'' if w['removed'] == 1 else 's'} ({w['bytes'] / 1e6:.1f} MB)." if w.get("removed") else "Nothing to clear.")
    for f in d["flags"]:
        print(f"- {f['text']} ({f['where']})")
    z = d["sizes"]
    mb = lambda k: f"{z.get(k, 0) / 1e6:.0f} MB"
    print(f"Space used: chats {mb('chats')}, skills {mb('skills')}, self-improvement {mb('self_improvement')}, logs {mb('logs')}.")


def skills_cmd(args) -> None:
    if args.action == "ls":
        for x in call("GET", "/skills"):
            print(f"{x['name']:24} {x['source'] or '-':7} {x['verdict']:12} {'installed' if x['installed'] else '-':9} "
                  f"{'on' if x['enabled'] else 'off':4} {'update ' if x['update_available'] else ''}"
                  f"tok={x['desc_tokens']}/{x['body_tokens']}" + (f"  missing={','.join(x['missing'])}" if x['missing'] else ""))
        return
    if not args.name:
        sys.exit("give a skill name")
    if args.action in ("enable", "disable"):
        cur = next((x for x in call("GET", "/skills") if x["name"] == args.name), None)
        if not cur:
            sys.exit(f"no skill named {args.name}")
        r = call("POST", f"/skills/{args.name}/kinds", {"kinds": cur["allowed_kinds"] if args.action == "enable" else []})
    else:
        r = call("POST", f"/skills/{args.name}/{args.action}", {})
    if isinstance(r, dict) and r.get("error"):
        sys.exit(r["error"])
    print(json.dumps(r))


if __name__ == "__main__":
    main()
