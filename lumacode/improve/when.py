"""May LumaCode work on itself now? On mains power and when its owner isn't at the Mac: at night, or at any time."""
from __future__ import annotations

import datetime as dt
import logging
import os
import re
import subprocess
import time

from .. import crafts

log = logging.getLogger("lumacode.improve")

FROM, TO = "23:00", "05:00"
AWAY = 600       # seconds without a key or the mouse before it starts at night
AWAY_ANYTIME = 300  # the same, when it may work at any time
BACK = 20        # a touch within this many seconds means the owner is back
KEEP_FROM = 60   # minutes before the hours begin from which the Mac is kept awake, so that it's still up when they do


def hours() -> tuple[str, str]:
    s = crafts.load_settings().get("self_improvement") or {}
    ok = lambda v, d: v if isinstance(v, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v) else d
    return ok(s.get("from"), FROM), ok(s.get("to"), TO)


def spoken(hhmm: str) -> str:
    h, m = map(int, hhmm.split(":"))
    return f"{h % 12 or 12}{f':{m:02}' if m else ''} {'am' if h < 12 else 'pm'}"


def minutes_left(now: dt.datetime | None = None) -> int:
    """Minutes until the night's hours end, 0 outside them."""
    now = now or dt.datetime.now()
    (a, b), at = [int(x[:2]) * 60 + int(x[3:]) for x in hours()], now.hour * 60 + now.minute
    inside = a <= at < b if a < b else at >= a or at < b
    return (b - at) % 1440 if inside else 0


def soon(now: dt.datetime | None = None) -> bool:
    now = now or dt.datetime.now()
    return minutes_left(now) > 0 or minutes_left(now + dt.timedelta(minutes=KEEP_FROM)) > 0


def plugged_in() -> bool:
    try:
        return "AC Power" in subprocess.run(["/usr/bin/pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return False  # it mustn't run the battery down, so not knowing counts as unplugged


def away() -> float:
    """Seconds since the last key press or mouse movement."""
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-c", "IOHIDSystem", "-r", "-d", "1"], capture_output=True, text=True, timeout=5).stdout
        m = re.search(r'"HIDIdleTime" = (\d+)', out)
        return int(m.group(1)) / 1e9 if m else 0.0
    except (OSError, subprocess.SubprocessError):
        return 0.0


def quiet_needed(mode: str) -> int:
    """Seconds without a touch before it starts."""
    return AWAY_ANYTIME if mode == "anytime" else AWAY


def day(t: float) -> dt.date:
    """The working day a moment belongs to. A day begins when the night's hours end, so 02:00 belongs to the day before."""
    h, m = map(int, hours()[1].split(":"))
    return (dt.datetime.fromtimestamp(t) - dt.timedelta(hours=h, minutes=m)).date()


def ahead(mode: str, now: float | None = None) -> list[list[float]]:
    """The stretches ([start, end], epoch seconds) in the next 24 hours in which it may work."""
    now = time.time() if now is None else now
    if mode == "anytime":
        return [[now, now + 86400]]
    if mode != "nights":
        return []
    (a, b), out = hours(), []
    length = ((int(b[:2]) * 60 + int(b[3:])) - (int(a[:2]) * 60 + int(a[3:]))) % 1440 or 1440
    for back in (1, 0, -1):
        start = dt.datetime.combine(dt.datetime.fromtimestamp(now).date() - dt.timedelta(days=back), dt.time(int(a[:2]), int(a[3:])))
        lo, hi = max(now, start.timestamp()), min(now + 86400, (start + dt.timedelta(minutes=length)).timestamp())
        if lo < hi:
            out.append([lo, hi])
    return out


def watching() -> bool:
    """A film, a call or a presentation keeps the screen on: somebody's there, though no key is touched."""
    try:
        out = subprocess.run(["/usr/bin/pmset", "-g", "assertions"], capture_output=True, text=True, timeout=5).stdout
        return bool(re.search(r"^\s*PreventUserIdleDisplaySleep\s+1", out, re.M))
    except (OSError, subprocess.SubprocessError):
        return False


def held_back(started: bool, chat_busy: bool, mode: str = "nights") -> str:
    """Why it can't work now, as a sentence, or "" when it can. `started`: it's already working, so only the owner's return stops it."""
    a, _ = hours()
    if mode != "anytime" and not minutes_left():
        return f"Starts at {spoken(a)}, if the Mac is plugged in and you're away."
    if not plugged_in():
        return "Waiting for the Mac to be plugged in. Until then it can sleep as usual."
    if chat_busy:
        return "Waiting for your own task to finish."
    need = quiet_needed(mode)
    if away() < (BACK if started else need):
        return f"Starts once you've been away for {need // 60} minutes."
    if mode == "anytime" and not started and watching():  # not at night, when a forgotten video would cost the whole night
        return "Waiting for the film or call that keeps the screen on."
    return ""


class Awake:
    """Keeps the Mac from sleeping while it may work and is plugged in. A closed lid still puts it to sleep."""

    def __init__(self):
        self.p: subprocess.Popen | None = None

    def keep(self, on: bool) -> None:
        if self.p and self.p.poll() is not None:
            self.p = None
        if on and not self.p:
            try:
                self.p = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-s", "-w", str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                log.info("keeping the Mac awake for its work")
            except OSError as e:
                log.warning("caffeinate: %s", e)
        elif self.p and not on:
            self.p.terminate()
            self.p.wait()
            self.p = None
