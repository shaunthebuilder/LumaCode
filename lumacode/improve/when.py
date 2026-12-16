"""May LumaCode work on itself now? Only at night, on mains power, and when its owner isn't at the Mac."""
from __future__ import annotations

import datetime as dt
import logging
import os
import re
import subprocess

from .. import crafts

log = logging.getLogger("lumacode.improve")

FROM, TO = "23:00", "05:00"
AWAY = 600       # seconds without a key or the mouse before it starts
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


def held_back(started: bool, chat_busy: bool) -> str:
    """Why it can't work now, as a sentence, or "" when it can. `started`: it's already working, so only the owner's return stops it."""
    a, _ = hours()
    if not minutes_left():
        return f"Starts at {spoken(a)}, if the Mac is plugged in and you're away."
    if not plugged_in():
        return "Waiting for the Mac to be plugged in."
    if chat_busy:
        return "Waiting for your own task to finish."
    quiet = away()
    if quiet < (BACK if started else AWAY):
        return f"Waiting until you've been away for {AWAY // 60} minutes."
    return ""


class Awake:
    """Keeps the Mac from sleeping through the night's hours, while it's plugged in. A closed lid still puts it to sleep."""

    def __init__(self):
        self.p: subprocess.Popen | None = None

    def keep(self, on: bool) -> None:
        if self.p and self.p.poll() is not None:
            self.p = None
        if on and not self.p:
            try:
                self.p = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-s", "-w", str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                log.info("keeping the Mac awake for the night")
            except OSError as e:
                log.warning("caffeinate: %s", e)
        elif self.p and not on:
            self.p.terminate()
            self.p.wait()
            self.p = None
