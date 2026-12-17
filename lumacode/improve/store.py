"""The project's record on disk: ideas, questions for the owner, changes that went live, and the nights.

One file, .state/state.json, written only by the service and swapped in whole. What people read (the charter, the
journal, the lessons) are ordinary Markdown files beside it."""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import tomllib
import uuid
from pathlib import Path

from .. import config

HERE = Path(__file__).resolve().parent
# a LumaCode with data of its own, such as one started to test a change, has a project of its own too, or it would join in
FOLDER = config.DATA / "self-improvement" if os.environ.get("LUMACODE_HOME") else Path.home() / "LumaCode" / "lumacode-self-improvement"
FORTNIGHT = 14 * 86400
TRIES = 2          # an idea that failed this often is closed
STUDY_EVERY = 4 * 86400
THINK_EVERY = 20 * 3600  # an area is thought over again no sooner than this
MODES = ("off", "nights", "anytime")
EFFORTS = ("xhigh", "default")
FEW = 3            # fewer open ideas than this in an area, and it looks for more
SOURCES = {"signals", "web", "you", "review", "model"}


def areas() -> dict[str, dict]:
    return tomllib.loads((HERE / "areas.toml").read_text())


def words(text: str) -> set[str]:
    return {w[:6] for w in re.findall(r"[a-z]{3,}", (text or "").lower())} - {"the", "and", "for", "that", "with", "from", "when", "into", "make", "add", "use", "lumaco"}


def alike(a: str, b: str) -> bool:
    """Two titles for the same idea. A model words the same suggestion differently every time."""
    x, y = words(a), words(b)
    return bool(x and y) and len(x & y) / min(len(x), len(y)) >= 0.6 and len(x & y) >= 2


def clip(text, n: int) -> str:
    t = " ".join(str(text or "").split()).replace(" — ", ", ").replace("—", ", ")  # the owner never uses em dashes
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


class Book:
    def __init__(self, root: Path | None = None):
        self.root = Path(root or FOLDER)
        self.dir = self.root / ".state"
        self.file = self.dir / "state.json"
        self.work, self.base, self.shots = self.root / "work", self.dir / "base", self.dir / "shots"
        self.d: dict = {"mode": "off", "effort": "xhigh", "ideas": [], "questions": [], "changes": [], "nights": [], "studied": {}, "spent": [], "attempt": None,
                        "tonight": None}
        if self.file.exists():
            d = json.loads(self.file.read_text())
            if "mode" not in d:  # an older record has a plain switch
                d["mode"] = "nights" if d.get("on") else "off"
            d.pop("on", None)
            self.d.update(d)
            if self.d["mode"] not in MODES:
                self.d["mode"] = "off"
            if self.d["effort"] not in EFFORTS:
                self.d["effort"] = "xhigh"

    def set_up(self) -> None:
        """Make the project folder the first time, and give it the first ideas."""
        new = not self.d.get("seeded")
        for p in (self.dir, self.shots, self.root / "learned"):
            p.mkdir(parents=True, exist_ok=True)
        if not (self.root / "CHARTER.md").exists():
            shutil.copy(HERE / "CHARTER.md", self.root / "CHARTER.md")
        if new:
            for x in json.loads((HERE / "seeds.json").read_text()):
                self.add_idea(**x)
            self.d["seeded"] = True
        self.save()

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, indent=1))
        os.replace(tmp, self.file)

    def find(self, kind: str, xid: str) -> dict | None:
        return next((x for x in self.d[kind] if x["id"] == xid), None)

    # -- ideas
    def add_idea(self, title: str, area: str, why: str = "", what: str = "", source: str = "model", links=(), gain: int = 3, sure: int = 3,
                 effort: int = 2, next: bool = False, setting: dict | None = None) -> dict | None:
        """None when it's been suggested before, whatever became of it."""
        title = clip(title, 90).rstrip(".")
        if not title or area not in areas() or any(alike(title, x["title"]) and (x["area"] == area or words(title) == words(x["title"])) for x in self.d["ideas"]):
            return None
        score = lambda v: max(1, min(5, int(v))) if str(v).lstrip("-").isdigit() else 3
        idea = {"id": uuid.uuid4().hex[:6], "title": title, "area": area, "why": clip(why, 300), "what": clip(what, 900), "source": source if source in SOURCES else "model",
                "links": [u for u in links if str(u).startswith("http")][:3], "gain": score(gain), "sure": score(sure), "effort": score(effort), "next": bool(next),
                "status": "open", "tries": 0, "notes": [], "created": time.time(), **({"setting": setting} if setting else {})}
        self.d["ideas"].append(idea)
        self.save()
        return idea

    def open_ideas(self, area: str | None = None) -> list[dict]:
        """In the order they'd be worked on: what the owner asked to have next, then gain for effort."""
        rows = [x for x in self.d["ideas"] if x["status"] == "open" and (area is None or x["area"] == area)]
        worth = lambda x: x["gain"] * x["sure"] / x["effort"] * (1.3 if x["source"] == "you" else 1) / (1 + x["tries"])
        return sorted(rows, key=lambda x: (not x["next"], -worth(x), x["created"]))

    def owed(self) -> list[str]:
        """The areas, the one furthest behind its share of the last two weeks first."""
        since, spent = time.time() - FORTNIGHT, {}
        for t, a, m in self.d["spent"]:
            if t > since:
                spent[a] = spent.get(a, 0) + m
        every = areas()
        return sorted(every, key=lambda a: (spent.get(a, 0) / every[a]["weight"], -every[a]["weight"]))

    def choose(self) -> tuple[str, dict | str] | None:
        """("idea", it) or ("study", area): what to do next."""
        if (wanted := [x for x in self.open_ideas() if x["next"]]):
            return "idea", wanted[0]
        for a in self.owed():
            mine = self.open_ideas(a)
            if len(mine) < FEW and time.time() - self.d["studied"].get(a, 0) > STUDY_EVERY:
                return "study", a
            if mine:
                return "idea", mine[0]
        return None

    def to_think(self) -> str | None:
        """The area furthest behind that hasn't been thought over today, or None when there's nothing left to do."""
        return next((a for a in self.owed() if time.time() - self.d["studied"].get(a, 0) > THINK_EVERY), None)

    def took(self, area: str, minutes: float) -> None:
        self.d["spent"] = [x for x in self.d["spent"] if x[0] > time.time() - FORTNIGHT] + [[time.time(), area, round(minutes, 1)]]
        self.save()

    def close(self, idea: dict, status: str, note: str) -> None:
        """status: live, waiting, dropped, declined, undone; "open" puts it back after a failed try, until it's had enough of them."""
        idea["notes"] = (idea["notes"] + [clip(note, 300)])[-4:]
        if status == "open":
            idea["tries"] += 1
            status = "open" if idea["tries"] < TRIES else "dropped"
        idea.update(status=status, next=False, closed=time.time())
        self.save()

    def history(self, area: str, n: int = 12) -> list[str]:
        """What became of earlier ideas in an area, newest first: what a plan has to know so it doesn't repeat them."""
        say = {"live": "done, live", "dropped": "tried, dropped", "declined": "the owner said no", "undone": "went live, the owner undid it", "waiting": "waiting for the owner"}
        rows = sorted((x for x in self.d["ideas"] if x["area"] == area and x["status"] in say), key=lambda x: -x.get("closed", 0))
        return [f"{x['title']} ({say[x['status']]}{': ' + x['notes'][-1] if x['notes'] else ''})" for x in rows[:n]]

    def taste(self, n: int = 10) -> list[str]:
        """The owner's own yes and no. A few of one person's choices say more about their taste than any rule."""
        out = [f"Kept: {c['title']}" for c in self.d["changes"] if c["state"] == "live" and c["area"] in ("ux", "design", "output")][-n // 2:]
        for x in self.d["ideas"]:
            if x["status"] in ("declined", "undone"):
                out.append(f"{'Turned down' if x['status'] == 'declined' else 'Undone'}: {x['title']}" + (f" ({x['notes'][-1]})" if x["notes"] else ""))
        return out[-n:]

    # -- lessons and the journal
    def lessons(self, area: str) -> str:
        p = self.root / "learned" / f"{area}.md"
        return p.read_text() if p.exists() else ""

    def learn(self, area: str, rows: list[dict]) -> int:
        """Add lessons, newest first; at most 40 are kept, so a plan can still be shown the best of them."""
        p, old = self.root / "learned" / f"{area}.md", self.lessons(area)
        lines = [x for x in old.splitlines() if x.startswith("- ")]
        new = [f"- {clip(r['lesson'], 420)} Here: {clip(r.get('here'), 300) or 'nothing yet.'} ([source]({r['source']}), {time.strftime('%d %b %Y')})"
               for r in rows if r.get("lesson") and not any(alike(r["lesson"], x) for x in lines)]
        if new:
            p.write_text(f"# What LumaCode learned: {areas()[area]['name']}\n\nEach lesson names the page it was read on.\n\n" + "\n".join((new + lines)[:40]) + "\n")
        return len(new)

    def journal(self, text: str) -> None:
        p = self.root / "JOURNAL.md"
        head, old = "# Journal\n\nWhat happened each night, newest first.\n", p.read_text() if p.exists() else ""
        p.write_text(head + "\n" + text.strip() + "\n" + old.removeprefix(head))
