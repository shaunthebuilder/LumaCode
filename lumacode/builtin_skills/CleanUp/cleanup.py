#!/usr/bin/env python3
"""CleanUp: finds junk that a Mac's apps rebuild by themselves, and moves it to the Trash after the user's yes.

Run as a command this only looks: `scan` prints a list, and there is no other command. Moving is done by LumaCode
itself (outside.py), which calls look(), shows the user a card with that list, and calls move() after their click.

What keeps it safe:
  1. A model names items ("chrome", "logs"), never paths. Every path comes from the rules below.
  2. Two locks: the rules find a path, and FENCE, written apart from them, must also match it, at scan and at move.
  3. Nothing in use: no app of that name is running, no program has a file open in it, nothing was written in the last hour.
     When that can't be checked, nothing is offered.
  4. Nothing is deleted. /usr/bin/trash moves things, a record is kept, and undo() puts them back.
Python 3.9, standard library only: a chat runs it with whatever python3 the Mac has."""
from __future__ import annotations

import bisect
import hashlib
import json
import os
import plistlib
import re
import shlex
import stat
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

TRASH = "/usr/bin/trash"  # part of macOS since 15.0
DAY, HOUR = 86400, 3600
SMALL = 20_000_000        # anything less isn't worth a line
LOG_DAYS, UPDATE_DAYS, DOWNLOAD_DAYS = 14, 7, 7

# The second lock. Relative to the home folder, whole path. Nothing that doesn't match is ever moved.
FENCE = re.compile(r"""
    Library/(?:Caches|Application\ Support|Containers/com\.microsoft\.teams2/Data/Library/Caches)/(?:[^/]+/)+(?:Cache|Code\ Cache|cache2)
  | Library/Caches/[^/]+/org\.sparkle-project\.Sparkle/PersistentDownloads/[^/]+
  | Library/Caches/Homebrew/downloads/[^/]+
  | Library/Caches/(?:pip|Yarn|CocoaPods|go-build)
  | \.npm/_cacache
  | Library/Developer/Xcode/DerivedData/[^/]+
  | Library/Logs/(?:[^/]+/)*[^/]+
  | Downloads/[^/]+\.(?:dmg|pkg|xip|crdownload|part|partial|opdownload|download)
""", re.X)
# Never, even where the fence would allow it: macOS's own, LumaCode's own, the model server's, and browsers' real data.
NEVER = re.compile(r"Library/(?:Caches/(?:com\.apple\.|Splash(?:/|$)|ms-playwright(?:/|$)|JetBrains(?:/|$)|CloudKit(?:/|$))"
                   r"|Application Support/(?:LumaCode|Splash|Google|Microsoft Edge|Firefox|BraveSoftware|Arc|com\.apple\.[^/]*|MobileSync)(?:/|$))")

# A web cache is known by what's in it, not by its name alone: Chromium keeps Cache/Cache_Data and "Code Cache"/js, Firefox cache2/entries.
SIGNS = {"Cache": "Cache_Data", "Code Cache": "js", "cache2": "entries"}
WEB_ROOTS = (("Library/Caches", 6), ("Library/Application Support", 4), ("Library/Containers/com.microsoft.teams2/Data/Library/Caches", 7))
MAKERS = {"Google": "Google ", "Microsoft": "Microsoft ", "BraveSoftware": ""}  # folders that hold several apps
REBUILT = (("homebrew", "Homebrew downloads", "Library/Caches/Homebrew/downloads", True, ""),
           ("npm", "npm package cache", ".npm/_cacache", False, ""),
           ("pip", "pip package cache", "Library/Caches/pip", False, ""),
           ("yarn", "Yarn package cache", "Library/Caches/Yarn", False, ""),
           ("cocoapods", "CocoaPods cache", "Library/Caches/CocoaPods", False, ""),
           ("go-build", "Go build cache", "Library/Caches/go-build", False, ""),
           ("xcode", "Xcode build files (DerivedData)", "Library/Developer/Xcode/DerivedData", True, "Xcode"))
INSTALLERS = (".dmg", ".pkg", ".xip")
UNFINISHED = (".crdownload", ".part", ".partial", ".opdownload", ".download")


@dataclass
class Item:
    id: str
    label: str
    group: str                                   # safe | open (its app is running) | yours (only when the user names it)
    paths: list = field(default_factory=list)    # [(path, inode)]
    bytes: int = 0
    note: str = ""
    apps: list = field(default_factory=list)     # names and bundle ids it belongs to
    homes: list = field(default_factory=list)    # folders where a running app has files open


def real_home() -> str:
    return os.path.realpath(os.path.expanduser("~"))


def size(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def plain(name: str, most: int = 70) -> str:
    """A file name as text for a list. It comes from outside, so it gets one line and no odd characters."""
    name = "".join(c if c.isprintable() else "?" for c in name)
    return name if len(name) <= most else name[:most - 12] + "..." + name[-9:]


# ---- what is in use right now ------------------------------------------------------------------------------------------
class Now:
    """The files programs have open and the apps that run. `known` is False when macOS wouldn't say."""

    def __init__(self, opened=None, images=None):
        if opened is None:
            try:
                p = subprocess.run(["/usr/sbin/lsof", "-nP", "-w", "-Fn"], capture_output=True, timeout=30)
                opened = [x[1:] for x in p.stdout.decode("utf-8", "replace").splitlines() if x.startswith("n/")]
            except (OSError, subprocess.SubprocessError):
                opened = []
            self.known = len(opened) > 20
        else:
            self.known = True
        self.opened = sorted(set(opened))
        self.apps = set()
        for app in {m[1] for x in self.opened for m in [re.match(r"(.+?\.app)/Contents/MacOS/", x)] if m}:
            self.apps.add(os.path.basename(app)[:-4].lower())
            try:
                with open(app + "/Contents/Info.plist", "rb") as f:
                    self.apps.add(str(plistlib.load(f).get("CFBundleIdentifier", "")).lower())
            except Exception:  # a broken Info.plist must not stop the check; the name still counts
                pass
        self.apps.discard("")
        if images is None:
            try:
                out = subprocess.run(["/usr/bin/hdiutil", "info", "-plist"], capture_output=True, timeout=20).stdout
                images = [i.get("image-path", "") for i in plistlib.loads(out).get("images", [])]
            except Exception:
                images = None
        self.images = None if images is None else {os.path.realpath(i) for i in images if i}

    def inside(self, folder: str) -> bool:
        """Some program has this file, or a file in this folder, open."""
        i = bisect.bisect_left(self.opened, folder)
        if i < len(self.opened) and self.opened[i] == folder:
            return True
        i = bisect.bisect_left(self.opened, folder + "/")
        return i < len(self.opened) and self.opened[i].startswith(folder + "/")

    def runs(self, *names: str) -> bool:
        return any(n.lower() in self.apps for n in names if n)


# ---- one path ----------------------------------------------------------------------------------------------------------
def fits(path: str, home: str) -> os.stat_result | None:
    """The path's own details when it may be moved at all, else None: inside the fence, really there and not through a
    link, yours, and on the home folder's disk."""
    if not path.startswith(home + "/") or any(ord(c) < 32 or c == '"' for c in path):
        return None
    rel = path[len(home) + 1:]
    if not FENCE.fullmatch(rel) or NEVER.match(rel) or os.path.realpath(path) != path:
        return None
    try:
        st, h = os.lstat(path), os.lstat(home)
    except OSError:
        return None
    if st.st_uid != h.st_uid or st.st_dev != h.st_dev or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
        return None
    if rel.startswith("Library/Logs/") and not stat.S_ISREG(st.st_mode):
        return None  # old log files one by one, never a folder with newer ones in it
    return st


def touched(st: os.stat_result) -> float:
    return max(st.st_mtime, st.st_ctime, getattr(st, "st_birthtime", 0))


def newest(path: str) -> float:
    """When anything in a small folder last changed."""
    last_, todo = 0.0, [path]
    while todo:
        p = todo.pop()
        try:
            st = os.lstat(p)
            last_ = max(last_, touched(st))
            if stat.S_ISDIR(st.st_mode):
                with os.scandir(p) as it:
                    todo += [e.path for e in it]
        except OSError:
            return time.time()  # can't tell, so it counts as new
    return last_


def weigh(path: str) -> int:
    """Bytes on disk. du does it: some of these folders hold 180,000 files, and it is three times as fast as a loop here."""
    try:
        return int(subprocess.run(["/usr/bin/du", "-skx", path], capture_output=True, timeout=90).stdout.split(b"\t")[0]) * 1024
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def busy(path: str) -> bool:
    """Something in it was written in the last hour, or that can't be told."""
    try:
        p = subprocess.run(["/usr/bin/find", "-x", path, "(", "-mmin", "-60", "-o", "-cmin", "-60", ")", "-print", "-quit"], capture_output=True, timeout=90)
        return p.returncode != 0 or bool(p.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return True


def children(folder: str) -> list:
    try:
        with os.scandir(folder) as it:
            return sorted(e.path for e in it if not e.name.startswith("."))
    except FileNotFoundError:
        return []


# ---- the rules ---------------------------------------------------------------------------------------------------------
def web_caches(home: str) -> dict:
    """{(id, label): (paths, folders the app works in)} for every folder that has the inside of a browser cache."""
    found: dict = {}
    for root, deep in WEB_ROOTS:
        base = os.path.join(home, root)
        todo = [(base, 0)]
        while todo:
            folder, depth = todo.pop()
            try:
                with os.scandir(folder) as it:
                    subs = [e for e in it if e.is_dir(follow_symlinks=False)]
            except OSError:
                continue
            for e in subs:
                rel = e.path[len(home) + 1:]
                if NEVER.match(rel):
                    continue
                if e.name in SIGNS and depth > 0:
                    if os.path.isdir(os.path.join(e.path, SIGNS[e.name])):
                        parts = e.path[len(base) + 1:].split("/")
                        if "teams2" in root:
                            key, app, homes = ("teams", "Microsoft Teams"), "", [os.path.join(home, "Library/Containers/com.microsoft.teams2")]
                        else:
                            many = parts[0] in MAKERS and len(parts) > 2
                            app = "/".join(parts[:2] if many else parts[:1])
                            label = MAKERS[parts[0]] + parts[1] if many else parts[0]
                            key = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40] or "app", plain(label, 40)
                            # An app that runs always has files open in its data folder, if not in its cache.
                            homes = [os.path.join(home, r, app) for r in ("Library/Caches", "Library/Application Support")]
                        paths, where = found.setdefault(key, ([], set()))
                        paths.append(e.path)
                        where.update(homes)
                elif depth + 1 < deep:
                    todo.append((e.path, depth + 1))
    return found


def scan(home: str | None = None, now: Now | None = None) -> dict:
    """Look only. {"items": [Item], "blind": [what couldn't be looked at]}"""
    home, now, t = home or real_home(), now or Now(), time.time()
    if not now.known:
        return {"items": [], "blind": ["macOS wouldn't say which files are in use, so nothing is offered"]}
    # (id, label, group, paths, names of the app, folders it works in, age in days each path needs, note)
    plans, blind = [], []
    for (key, label), (paths, homes) in web_caches(home).items():
        plans.append((key, f"{label} web cache", "safe", paths, [label, label.replace("-", " ")], homes, 0, label))
    for key, label, rel, split, app in REBUILT:
        path = os.path.join(home, rel)
        try:
            paths = children(path) if split else [path]
        except OSError:
            continue
        plans.append((key, label, "safe", paths, [app], {path}, 0, app or label))
    updates: dict = {}
    for app in children(os.path.join(home, "Library/Caches")) if os.access(os.path.join(home, "Library/Caches"), os.R_OK) else []:
        try:
            if got := children(os.path.join(app, "org.sparkle-project.Sparkle/PersistentDownloads")):
                updates[os.path.basename(app)] = got
        except OSError:
            continue
    for bundle, paths in updates.items():
        name = re.sub(r"[^A-Za-z0-9 ]+", " ", bundle.split(".")[-1]).strip() or "app"
        plans.append((f"{re.sub(r'[^a-z0-9]+', '-', name.lower())}-update"[:40], f"Old {name} update download", "safe", paths, [bundle, name], set(), UPDATE_DAYS, name))
    logs, todo = [], [os.path.join(home, "Library/Logs")]
    while todo:
        try:
            with os.scandir(todo.pop()) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        todo.append(e.path)
                    elif e.is_file(follow_symlinks=False):
                        logs.append(e.path)
        except OSError:
            continue
    plans.append(("logs", f"Log files older than {LOG_DAYS} days", "safe", logs, [], None, LOG_DAYS, ""))
    try:
        downloads = children(os.path.join(home, "Downloads"))
    except OSError:
        downloads = []
        blind.append("Downloads: macOS hasn't given LumaCode access to it")
    for p in downloads:
        ext = os.path.splitext(p)[1]
        if ext in INSTALLERS + UNFINISHED and not (now.images is None and ext == ".dmg") and os.path.realpath(p) not in (now.images or ()):
            what = "installer" if ext in INSTALLERS else "unfinished download"
            plans.append(("dl-" + hashlib.sha1(os.path.basename(p).encode("utf-8", "replace")).hexdigest()[:6], plain(os.path.basename(p)), "yours", [p], [], {p}, DOWNLOAD_DAYS, what))

    items, caches = [], []
    for key, label, group, paths, names, homes, days, note in plans:
        ok = [(p, st) for p in paths for st in [fits(p, home)] if st]
        if days:  # each one stands by itself: old enough, and not open
            ok = [(p, st) for p, st in ok if t - (touched(st) if stat.S_ISREG(st.st_mode) else newest(p)) >= days * DAY and not now.inside(p)]
        if not ok:
            continue
        item = Item(key, label, group, [(p, st.st_ino) for p, st in ok], apps=[n for n in names if n], homes=sorted(homes or ()))
        if group == "yours":
            item.note = f"{note} from {time.strftime('%d %b %Y', time.localtime(touched(ok[0][1])))}"
        elif now.runs(*item.apps) or any(now.inside(h) for h in item.homes):
            item.group, item.note = "open", f"{note} is open"
        elif not days:
            caches.append(item)
        items.append(item)
    with ThreadPoolExecutor(8) as pool:  # du and find do the work, so threads are enough
        recent = pool.map(busy, [p for i in caches for p, _ in i.paths])
        # Log files are many and small: their size is known from the look above.
        heavy = [p for i in items if i.id != "logs" for p, _ in i.paths]
        weights = dict(zip(heavy, pool.map(weigh, heavy)))
        recent = dict(zip([p for i in caches for p, _ in i.paths], recent))
    for i in items:
        i.bytes = sum(os.lstat(p).st_blocks * 512 if i.id == "logs" and os.path.lexists(p) else weights.get(p, 0) for p, _ in i.paths)
    for i in caches:
        if any(recent[p] for p, _ in i.paths):
            i.group, i.note = "open", "was used in the last hour"
    items = [i for i in items if i.bytes >= (1_000_000 if i.group == "yours" else SMALL)]
    items.sort(key=lambda i: -i.bytes)
    merged: dict = {}
    for i in items:  # two folders can lead to one id; they stay one line, and open if either is
        m = merged.setdefault(i.id, i)
        if m is not i:
            m.paths += i.paths
            m.bytes += i.bytes
            m.apps += i.apps
            m.homes += i.homes
            if i.group == "open":
                m.group, m.note = i.group, i.note
    return {"items": list(merged.values()), "blind": blind}


def report(found: dict, script: str | None = None, home: str | None = None) -> str:
    """The scan as text for a small model: what there is, and the exact next command."""
    run = f"python3 {shlex.quote(script or os.path.realpath(__file__))}"
    by = {g: [i for i in found["items"] if i.group == g] for g in ("safe", "open", "yours")}
    out = ["CleanUp scan. Nothing has been moved."]
    try:
        v = os.statvfs(home or real_home())
        out.append(f"Disk: {size(v.f_bavail * v.f_frsize)} free of {size(v.f_blocks * v.f_frsize)}.")
    except OSError:
        pass
    for g, title in (("safe", "SAFE: apps rebuild these by themselves"), ("open", "NOT NOW: in use, so left alone. Quitting the app would add it"),
                     ("yours", "THE USER'S OWN DOWNLOADS: only if the user names one")):
        if by[g]:
            out += ["", f"{title} ({size(sum(i.bytes for i in by[g]))})"]
            out += [f"- {i.id}: {i.label}, {size(i.bytes)}" + (f" ({i.note})" if i.note else "") for i in by[g]]
    out += [f"Couldn't look: {b}" for b in found["blind"]]
    out.append("")
    if by["safe"]:
        out.append(f"NEXT, to clean: run exactly this, on its own. LumaCode then asks the user.\n{run} trash safe")
    else:
        out.append("There is no safe junk to move right now. Tell the user so.")
    if by["yours"]:
        out.append(f"For a download the user named, put its id at the end, for example: {run} trash {by['yours'][0].id}")
    return "\n".join(out)


# ---- moving: only LumaCode calls these, after the user's click ---------------------------------------------------------
def look(wanted: list, home: str | None = None, now: Now | None = None) -> tuple:
    """(items to put on the card, why some were left out). "safe" stands for every safe item, never for the user's files."""
    found = scan(home, now)
    known, take, left = {i.id: i for i in found["items"]}, [], list(found["blind"]) if not found["items"] else []
    for w in dict.fromkeys(wanted or ["safe"]):
        if w == "safe":
            take += [i for i in found["items"] if i.group == "safe"]
        elif w not in known:
            left.append(f"there is no item called {w}")
        elif known[w].group == "open":
            left.append(f"{known[w].label}: {known[w].note}")
        else:
            take.append(known[w])
    return list({i.id: i for i in take}.values()), left


def _save(record: dict, folder: str) -> None:
    path = os.path.join(folder, record["id"] + ".json")
    with open(path + ".new", "w") as f:
        json.dump(record, f, indent=1)
    os.replace(path + ".new", path)


def move(items: list, records: str, home: str | None = None, now: Now | None = None, trash: str = TRASH) -> dict:
    """Move what was on the card to the Trash. Each path is checked again first: the card may have waited for hours."""
    home, now = home or real_home(), now or Now()
    done, left = [], []
    if not os.access(trash, os.X_OK):
        return {"bytes": 0, "moved": [], "left": ["this needs macOS 15 or later, which has the trash command"]}
    if not now.known:
        return {"bytes": 0, "moved": [], "left": ["macOS wouldn't say which files are in use, so nothing was moved"]}
    os.makedirs(records, mode=0o700, exist_ok=True)
    record = {"id": time.strftime("%Y%m%d-%H%M%S"), "moves": [], "undone": False}
    for item in items:
        if now.runs(*item.apps) or any(now.inside(h) for h in item.homes):
            left.append(f"{item.label}: its app was opened in the meantime")
            continue
        ok = []
        for path, inode in item.paths:
            st = fits(path, home)
            if st and st.st_ino == inode and not now.inside(path) and path not in (now.images or ()):  # else gone, replaced or opened since
                ok.append(path)
        moved = 0
        for i in range(0, len(ok), 40):
            part = ok[i:i + 40]
            try:
                out = subprocess.run([trash, "-v", *part], capture_output=True, timeout=300).stdout.decode("utf-8", "replace")
            except (OSError, subprocess.SubprocessError):
                out = ""
            for p in part:
                if os.path.lexists(p) and f'Moved "{p}" to "' not in out:
                    continue
                m = re.search(re.escape(f'Moved "{p}" to "') + r'(.+)"$', out, re.M)
                record["moves"].append({"from": p, "to": m[1] if m else "", "item": item.id})
                moved += 1
            _save(record, records)
        if moved:
            done.append(item if moved == len(item.paths) else Item(item.id, item.label, item.group, ok[:moved], item.bytes * moved // len(item.paths)))  # min: a share by count, not by size
        if moved < len(item.paths):
            left.append(f"{item.label}: {len(item.paths) - moved} of {len(item.paths)} stayed where they are, in use or changed")
    return {"bytes": sum(i.bytes for i in done), "moved": done, "left": left}


def last(records: str) -> dict | None:
    """The newest clean that hasn't been undone."""
    try:
        names = sorted((n for n in os.listdir(records) if n.endswith(".json")), reverse=True)
    except OSError:
        return None
    for n in names:
        try:
            with open(os.path.join(records, n)) as f:
                r = json.load(f)
        except (OSError, ValueError):
            continue
        if not r.get("undone") and r.get("moves"):
            return r
    return None


def undo(records: str, home: str | None = None) -> dict:
    """Put the last clean back. Whatever an app has made again in the meantime is left as it is."""
    home, r = home or real_home(), last(records)
    back, left, bin_ = 0, [], os.path.join(home, ".Trash") + "/"
    for m in (r or {}).get("moves", []):
        src, dst, name = m["to"], m["from"], os.path.basename(m["from"])
        rel = dst[len(home) + 1:] if dst.startswith(home + "/") else ""
        if not src.startswith(bin_) or os.path.normpath(src) != src or os.path.normpath(dst) != dst or not FENCE.fullmatch(rel) or NEVER.match(rel):
            left.append(f"{name}: use Put Back in the Trash")
        elif os.path.lexists(dst):
            left.append(f"{name}: its app has made a new one, so the old one stays in the Trash")
        else:
            try:
                os.lstat(src)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                if os.path.realpath(os.path.dirname(dst)) != os.path.dirname(dst):  # a link has taken the folder's place
                    left.append(f"{name}: use Put Back in the Trash")
                    continue
                os.rename(src, dst)
                back += 1
            except FileNotFoundError:
                left.append(f"{name}: no longer in the Trash")
            except OSError:
                left.append(f"{name}: macOS wouldn't let LumaCode take it out. In the Trash, right-click it and choose Put Back")
    if r and back:
        r["undone"] = True
        _save(r, records)
    return {"back": back, "left": left, "any": bool(r)}


def main(argv: list) -> int:
    if argv[:1] == ["scan"] or not argv:
        print(report(scan()))
        return 0
    if argv[0] in ("trash", "undo"):
        print("Nothing was moved. LumaCode does this step itself, after the user's yes. Send the command as a shell command of its own, "
              f"with nothing joined to it:\npython3 {shlex.quote(os.path.realpath(__file__))} {' '.join(argv)}")
        return 2
    print("Use: cleanup.py scan")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
