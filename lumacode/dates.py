"""The calendar behind "Saturday" and "next week". Small local models slip when they count days, so LumaCode does it."""
from __future__ import annotations

import datetime as dt
import re

DAYS = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
MONTHS = "January February March April May June July August September October November December".split()
_ASKS = re.compile(rf"(?i)\b(?:{'|'.join(DAYS)})s?\b|\b(?:tomorrow|weekend|fortnight|(?:this|next) (?:week|month)|in (?:\d+|two|three|ten) (?:days|weeks))\b")
_DAY = "(?P<day>" + "|".join(f"{d[:3]}(?:{d[3:]})?" for d in DAYS) + r")(?:s|rs|nes|ur)?\.?"
_MONTH = "(?P<month>" + "|".join(f"{m[:3]}(?:{m[3:]})?" for m in MONTHS) + r")\.?"
_NUM, _YEAR = r"(?P<num>\d{1,2})(?:st|nd|rd|th)?", r"(?:,?\s+(?P<year>\d{4})\b)?"
_WRITTEN = [re.compile(rf"\b{_DAY},?\s+(?:the\s+)?{_NUM}\s+(?:of\s+)?{_MONTH}\b{_YEAR}"), re.compile(rf"\b{_DAY},?\s+{_MONTH}\s+{_NUM}\b{_YEAR}")]


def said(d: dt.date) -> str:
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"


def hint(ask: str, today: dt.date | None = None) -> str:
    """The next two weeks, day by day, when the request names a day. Otherwise nothing."""
    if not _ASKS.search(ask):
        return ""
    today = today or dt.date.today()
    days = [today + dt.timedelta(i) for i in range(1, 15)]
    return (f"\n\n[Calendar, from LumaCode: today is {said(today)} {today.year}. Then: " + ", ".join(f"{DAYS[d.weekday()][:3]} {d.day} {MONTHS[d.month - 1][:3]}" for d in days)
            + ". Take dates from here; don't count days yourself.]")


def wrong(text: str, ask: str = "", today: dt.date | None = None) -> list[str]:
    """Dates whose weekday isn't theirs. One without a year is judged only when the request itself names a day, as the one nearest to today."""
    today, out, near = today or dt.date.today(), [], bool(_ASKS.search(ask))
    for rx in _WRITTEN:
        for m in rx.finditer(text):
            month, num, year = next(i for i, x in enumerate(MONTHS, 1) if x.startswith(m["month"][:3])), int(m["num"]), m["year"]
            if not year and not near or year and not 1930 <= int(year) <= 2200:  # older ones may be in another calendar
                continue
            try:
                d = dt.date(int(year), month, num) if year else min((dt.date(y, month, num) for y in (today.year - 1, today.year, today.year + 1)), key=lambda x: abs((x - today).days))
            except ValueError:
                out.append(f'"{m[0]}" is not a date')
                continue
            if not DAYS[d.weekday()].startswith(m["day"][:3]):
                other = min((d + dt.timedelta(k) for k in range(-3, 4)), key=lambda x: not DAYS[x.weekday()].startswith(m["day"][:3]))
                out.append(f'"{m[0]}" is wrong: {d.day} {MONTHS[month - 1]} {d.year} is a {DAYS[d.weekday()]}, and the nearest {DAYS[other.weekday()]} is {other.day} {MONTHS[other.month - 1]}')
    return list(dict.fromkeys(out))
