"""Slide layouts for deck.py, drawn on a PptxCanvas as native shapes, charts and tables in the theme's colours.

Every content slide shares one frame: title (a real title placeholder, so outline view and screen readers work),
body, an optional takeaway strip, and a footer. The spec never carries positions or colours."""
from __future__ import annotations

import math
import re
from copy import deepcopy

from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_AXIS_CROSSES, XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls, qn
from pptx.util import Emu, Inches, Pt

from . import figures, theme
from .canvas import PptxCanvas, fit_size, text_width

W, H, M = 13.333, 7.5, 0.6
CW = W - 2 * M
BOTTOM = 6.7
R = 0.08
CHARTS = {"bar": XL_CHART_TYPE.BAR_CLUSTERED, "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
          "line": XL_CHART_TYPE.LINE_MARKERS, "pie": XL_CHART_TYPE.PIE, "stacked": XL_CHART_TYPE.COLUMN_STACKED,
          "stacked_bar": XL_CHART_TYPE.BAR_STACKED, "area": XL_CHART_TYPE.AREA_STACKED}
CURRENCY = "$€£₹¥"
PLAIN_TABLE = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"  # PowerPoint's built-in "No Style, No Grid"
TONES = {"positive": "tint_positive", "negative": "tint_negative", "gold": "tint_gold", "info": "tint_info",
         "neutral": "tint_neutral"}


# ---------- small parts ----------

def mix(a: str, b: str, k: float) -> str:
    """a with share k of b, both #RRGGBB."""
    pair = zip((1, 3, 5), (1, 3, 5))
    return "#" + "".join(f"{round(int(a[i:i + 2], 16) * (1 - k) + int(b[j:j + 2], 16) * k):02X}" for i, j in pair)


def need_h(paras, size: int, w: float, bold: bool = False) -> float:
    """Height in inches of paras at one size."""
    return fit_size(paras, w, 99, size, size, bold)[1]


def title(cv, text: str, lay: str, x, y, w, h, lo, hi, color="ink", anchor="t") -> None:
    cv.text(x, y, w, h, text, lo=lo, hi=hi, color=color, font="head", bold=cv.theme["head_bold"], anchor=anchor,
            into=cv.slide.shapes.title, name=f"title:{lay}")


def body(cv, x, y, w, h, paras, lo=14, hi=18, **kw) -> int:
    return cv.text(x, y, w, h, paras, lo=lo, hi=hi, **{"name": "body", **kw})


def backdrop(cv, role: str) -> None:
    fill = cv.slide.background.fill
    fill.solid()
    fill.fore_color.rgb = cv._rgb(role)


def tone(good) -> tuple[str, str]:
    """(fill, ink) for a change that is good, bad or neither."""
    return ("tint_positive", "positive") if good is True else ("tint_negative", "negative") if good is False \
        else ("tint_neutral", "soft")


def pill(cv, x, y, text: str, fill: str, ink: str, size=14, align="l", most=9.0) -> None:
    w, h = min(most, text_width(text, size, True) + 0.32), size * 1.75 / 72
    x -= w if align == "r" else w / 2 if align == "c" else 0
    cv.box(x, y, w, h, fill=fill, radius=h / 2, name="marker")
    body(cv, x + 0.08, y, w - 0.16, h, text, size, size, color=ink, bold=True, align="c", anchor="m")


def entry(it) -> tuple[str, list[str], str | None]:
    """(text, lines under it, icon). "Lead: the rest" splits into a bold lead and a line under it."""
    if isinstance(it, dict):
        sub = it.get("sub") or []
        return it["text"], [sub] if isinstance(sub, str) else list(sub), it.get("icon")
    lead, _, rest = it.partition(": ")
    return (lead, [rest], None) if rest and len(lead.split()) <= 5 else (it, [], None)


def _paras(it, soft) -> list[tuple]:
    text, sub, _ = entry(it)
    return [(text, 1.0, None, bool(sub))] + [(s, 0.82, soft, False) for s in sub]


def measure(items: list, w: float, h: float, lo: int, hi: int) -> tuple[int, list[float], float]:
    """(size, height of each item, space between) for a list in a box; the size is lo when nothing fits."""
    indent = 0.75 if any(entry(i)[2] for i in items) else 0.32
    for size in range(hi, lo - 1, -1):
        hs, space = [need_h(_paras(i, None), size, w - indent) for i in items], size * 0.6 / 72
        if sum(hs) + space * (len(hs) - 1) <= h:
            break
    return size, hs, space


def listing(cv, items: list, x, y, w, h, lo=14, hi=20, size=None, mark="accent", ink="ink", soft="soft", air=0.0,
            rule=None) -> None:
    """A list with square marks or icons; air is the most extra space to open between items, rule a line colour."""
    if size:
        lo = hi = size
    size, hs, space = measure(items, w, h, lo, hi)
    space += min(air, max(0.0, (h - sum(hs) - space * (len(hs) - 1)) / len(hs)))
    indent = 0.75 if any(entry(i)[2] for i in items) else 0.32
    for k, (it, ih) in enumerate(zip(items, hs)):
        icon = entry(it)[2]
        if icon:
            cv.box(x, y, 0.5, 0.5, fill="tint_accent", radius=R, name="marker")
            cv.icon(icon, x + 0.1, y + 0.1, 0.3, mark)
        else:
            cv.box(x, y + size * 0.61 / 72 - 0.05, 0.1, 0.1, fill=mark, name="marker")
        room = max(0.05, min(ih + 0.02, H - 0.1 - y))
        body(cv, x + indent, y, w - indent, room, _paras(it, soft), size, size, color=ink)
        y += ih + space
        if rule and k < len(items) - 1:
            cv.line(x, y - space / 2, x + w, y - space / 2, rule, 0.75)


def points(cv, items: list, x, y, w, h, size: int, mark="accent", air=0.0) -> None:
    """A real bulleted list in one text box, so pressing Enter adds the next point."""
    paras = [p for it in items for p in _paras(it, "soft")]
    body(cv, x, y, w, h, paras, size, size)
    _, hs, space = measure(items, w, h, size, size)
    space += min(air, max(0.0, (h - sum(hs) - space * (len(hs) - 1)) / len(hs)))
    ps, heads = cv.slide.shapes[-1].text_frame.paragraphs, []
    for it in items:
        heads += [True] + [False] * len(entry(it)[1])
    for k, (p, head) in enumerate(zip(ps, heads)):
        pPr = p._p.get_or_add_pPr()
        pPr.set("marL", str(Inches(0.32)))
        pPr.set("indent", str(-Inches(0.32) if head else 0))
        p.space_before = Pt(round(space * 72)) if head and k else Pt(2 if k else 0)
        if head:  # order matters: colour, size, font, character, after the spacing
            for tag, attrs in (("buClr", {}), ("buSzPct", {"val": "80000"}), ("buFont", {"typeface": "Arial"}),
                               ("buChar", {"char": "■"})):
                el = pPr.makeelement(qn(f"a:{tag}"), attrs)
                if tag == "buClr":
                    el.append(el.makeelement(qn("a:srgbClr"), {"val": cv.hex(mark)[1:]}))
                pPr.append(el)


def settle(y: float, h: float, used: float) -> float:
    """Where a block shorter than its space starts: a little above the middle, which reads as centred."""
    return y + max(0.0, h - used) * 0.35


def cols(n: int, x: float, w: float, gap=0.3) -> tuple[list[float], float]:
    cw = (w - gap * (n - 1)) / n
    return [x + i * (cw + gap) for i in range(n)], cw


def motif(cv) -> None:
    """Stacked blocks rising in the lower right corner of a dark slide."""
    t, (bw, bh, g) = cv.theme, (0.56, 0.34, 0.07)
    shades = [mix(t["dark"], t["on_dark"], k) for k in (0.07, 0.12, 0.18)]
    bright = {(1, 1): "accent", (2, 3): "accent2", (4, 2): "accent2", (4, 5): "accent", (5, 0): "accent",
              (6, 4): "accent", (6, 7): "accent2", (6, 1): "accent2"}
    for i, n in enumerate((1, 2, 4, 3, 6, 5, 8)):
        for j in range(n):
            cv.box(W - (7 - i) * (bw + g) + g, H - (j + 1) * (bh + g), bw, bh,
                   fill=bright.get((i, j), shades[(i * 2 + j) % 3]), name="marker")


# ---------- slides without the frame ----------

def s_title(c, cv, s):
    backdrop(cv, "dark")
    motif(cv)
    title(cv, s["title"], "title", 0.9, 1.0, 9.2, 2.95, 30, 48, "on_dark", "b")
    cv.box(0.9, 4.2, 1.1, 0.07, fill="dark_accent", name="marker")
    if s.get("subtitle"):
        body(cv, 0.9, 4.45, 7.4, 1.1, s["subtitle"], 16, 22, color="on_dark_muted")
    line = " · ".join(x for x in (s.get("author") or c.spec.get("author"), s.get("date")) if x)
    if line:
        body(cv, 0.9, 6.5, 7.4, 0.4, line, 14, 14, color="on_dark_muted", anchor="m")


def s_section(c, cv, s):
    number = str(s.get("number") or f"{c.sections:02d}")
    cv.box(0, 0, 4.4, H, fill="dark", name="marker")
    cv.text(0.6, 2.1, 3.4, 1.9, number, lo=60, hi=110, color="dark_accent", font="num", bold=True, anchor="m",
            name="number")
    title(cv, s["title"], "section", 5.1, 1.5, 7.6, 2.25, 28, 44, anchor="b")
    if s.get("kicker"):
        body(cv, 5.1, 3.95, 7.6, 1.2, s["kicker"], 16, 22, color="soft")


def s_statement(c, cv, s):
    t = cv.theme
    fill = "accent" if theme.contrast(t["accent"], t["on_dark"]) >= 4.5 else "dark"
    backdrop(cv, fill)
    if not c.stars:
        cv.box(0, 0, 0.35, H, fill="accent2" if fill == "accent" else "accent", name="marker")
    tall = 3.5 if s.get("support") else 5.5
    title(cv, s["text"], "statement", 1.1, 1.0, 11.1, tall, 30, 50, "on_dark", "b" if s.get("support") else "m")
    if s.get("support"):
        body(cv, 1.1, 4.75, 11.1, 1.2, s["support"], 18, 24, color=mix(t["on_dark"], t[fill], 0.12))


def s_quote(c, cv, s):
    backdrop(cv, "panel")
    size, used, _ = fit_size(s["text"], 10.6, 3.0, 24, 38, cv.theme["head_bold"])
    y = settle(1.9, 4.4, used + 0.9)
    cv.box(0.9, y - 1.0, 0.09, used + 1.95, fill="accent", name="marker")
    cv.text(1.35, y - 1.15, 1.6, 1.7, "“", lo=96, hi=96, color="accent2", font="head", bold=True, name="number")
    title(cv, s["text"], "quote", 1.4, y, 10.6, min(3.0, used + 0.05), 24, size)
    body(cv, 1.4, y + used + 0.3, 10.6, 0.55, s["by"], 16, 18, color="soft", bold=True, anchor="m")


def s_closing(c, cv, s):
    backdrop(cv, "dark")
    items = s.get("items") or []
    if not items:
        motif(cv)
    title(cv, s["title"], "closing", 0.9, 0.75 if items else 2.0, 11.5 if items else 8.6, 1.45 if items else 2.6,
          28, 40, "on_dark", "m")
    if items:
        rows = [(*entry(i)[:2], i if isinstance(i, dict) else {}) for i in items]
        whos = [" · ".join(str(d[f]) for f in ("owner", "date") if d.get(f)) for *_, d in rows]
        ww = min(3.9, max(text_width(v, 16, True) for v in whos) + 0.25)  # the widest owner stays on one line
        tw = 10.3 - (ww if any(whos) else 0)
        top, room = 2.5, 3.55 if s.get("contact") else 4.2
        rh = min(1.25 if len(rows) < 4 else 1.0, room / len(rows) - 0.14)
        size = min(fit_size([t] + [(u, 0.8) for u in sub], tw, rh - 0.16, 14, 24 if len(rows) < 4 else 20)[0] for t, sub, _ in rows)
        for k, (text, sub, _) in enumerate(rows):
            y = top + k * (rh + 0.14)
            cv.box(0.9, y, 11.53, rh, fill=mix(cv.theme["dark"], cv.theme["on_dark"], 0.09), radius=R, name="card")
            cv.text(1.1, y, 0.7, rh, str(k + 1), lo=24, hi=24, color="dark_accent", font="num", bold=True,
                    anchor="m", name="number")
            body(cv, 1.85, y + 0.06, tw if whos[k] else 10.3, rh - 0.12,
                 [text] + [(u, 0.8, "on_dark_muted", None) for u in sub], size, size, color="on_dark", anchor="m")
            if whos[k]:
                body(cv, 12.2 - ww, y + 0.06, ww, rh - 0.12, whos[k], 14, 16, color="dark_accent", bold=True, align="r",
                     anchor="m")
    if s.get("contact"):
        body(cv, 0.9, 6.5, 11.5, 0.45, s["contact"], 14, 16, color="on_dark_muted", anchor="m")


# ---------- content layouts: (c, cv, s, x, y, w, h) ----------

def l_bullets(c, cv, s, x, y, w, h):
    items = s["items"]
    size, hs, space = measure(items, w, h, 14, 24)
    if not any(entry(i)[1] or entry(i)[2] for i in items):
        used = sum(hs) + min(space + 0.3, (h - sum(hs)) / len(hs)) * (len(hs) - 1)
        return points(cv, items, x, settle(y, h, used), w, min(h, used + 0.1), size, air=0.3)
    used = sum(hs) + space * (len(hs) - 1)
    air = min(0.55, max(0.0, (h - used) / len(hs)))
    listing(cv, items, x, settle(y, h, used + air * (len(hs) - 1)), w, h, size=size, air=air, rule="line")


def l_two_col(c, cv, s, x, y, w, h):
    sides = [s["left"], s["right"]]
    xs, cw = cols(2, x, w)
    size = min(measure(d["items"], cw - 0.6, h - 1.2, 14, 22)[0] for d in sides)
    used = [measure(d["items"], cw - 0.6, h - 1.2, size, size) for d in sides]
    ch = min(h, max(0.76 * h, 1.25 + max(sum(u[1]) + u[2] * (len(u[1]) - 1) for u in used)))
    y = settle(y, h, ch)
    for d, cx, (fill, mark) in zip(sides, xs, (("muted", "muted"), ("accent", "accent"))):
        cv.box(cx, y, cw, ch, fill="card", line="line", radius=R, name="card")
        cv.box(cx, y, cw, 0.09, fill=fill, name="marker")
        if d.get("heading"):
            body(cv, cx + 0.3, y + 0.25, cw - 0.6, 0.55, d["heading"], 16, 22, font="head", bold=True, anchor="m",
                 color="ink" if mark == "muted" else "accent")
        points(cv, d["items"], cx + 0.3, y + 1.0, cw - 0.6, ch - 1.15, size, mark, air=0.2)


def l_compare(c, cv, s, x, y, w, h):
    from .deck import pick_row
    ops = s["options"]
    hot = pick_row(s.get("highlight"), [o["name"] for o in ops], key="highlight")
    xs, cw = cols(len(ops), x, w)
    foot = 0.75 if any(o.get("verdict") for o in ops) else 0.15
    size = min(measure(o["points"], cw - 0.6, h - 1.05 - foot, 14, 22)[0] for o in ops)
    used = [measure(o["points"], cw - 0.6, h, size, size) for o in ops]
    ch = min(h, max(0.8 * h, 1.15 + foot + max(sum(u[1]) + u[2] * (len(u[1]) - 1) for u in used)))
    y = settle(y, h, ch)
    for i, (o, cx) in enumerate(zip(ops, xs)):
        on = i == hot
        cv.box(cx, y, cw, ch, fill="card", line="accent" if on else "line", radius=R, weight=2 if on else 0.75,
               name="card")
        cv.box(cx, y, cw, 0.78, fill="accent" if on else "tint_neutral", radius=R, name="marker")
        ink = "ink" if not on else "on_dark" if theme.contrast(cv.hex("accent"), cv.hex("on_dark")) >= 3 else "dark"
        body(cv, cx + 0.3, y + 0.08, cw - 0.6, 0.62, o["name"], 16, 22, font="head", bold=True, anchor="m", color=ink)
        points(cv, o["points"], cx + 0.3, y + 1.05, cw - 0.6, ch - 1.05 - foot, size, "accent" if on else "muted", 0.2)
        if o.get("verdict"):
            pill(cv, cx + 0.3, y + ch - 0.6, o["verdict"], *(("tint_accent", "accent") if on else tone(None)),
                 most=cw - 0.6)


def spark(cv, x, y, w, h, values: list) -> None:
    """A bare trend line: a native chart without axes."""
    data = CategoryChartData()
    data.categories = [str(i + 1) for i in range(len(values))]
    data.add_series("Trend", values)
    gf = cv.slide.shapes.add_chart(XL_CHART_TYPE.LINE, *(Inches(v) for v in (x, y, w, h)), data)
    gf.name, ch = "figure trend", gf.chart
    ch.has_legend = ch.has_title = False
    va, ca = ch.value_axis, ch.category_axis
    va.visible = ca.visible = va.has_major_gridlines = False
    pad = (max(values) - min(values) or 1) * 0.15
    va.minimum_scale, va.maximum_scale = min(values) - pad, max(values) + pad
    se = ch.plots[0].series[0]
    se.format.line.color.rgb, se.format.line.width, se.smooth = cv._rgb("accent2"), Pt(2.5), False
    describe(gf, f"Trend from {values[0]} to {values[-1]}")


def l_kpis(c, cv, s, x, y, w, h):
    items = s["items"]
    xs, cw = cols(len(items), x, w)
    extra = {k: any(i.get(k) for i in items) for k in ("delta", "text", "trend")}
    th = max([need_h(str(i.get("text") or ""), 14, cw - 0.56) for i in items]) + 0.1 if extra["text"] else 0
    need = 2.75 + (0.55 if extra["delta"] else 0) + th + (0.95 if extra["trend"] else 0)
    ch = min(h, max(need, 0.84 * h))
    air = max(0.0, ch - need) / 4  # spare height goes between the rows
    y = settle(y, h, ch)
    vs = min(next((z for z in range(72, 30, -2) if text_width(str(i["value"]), z, True) <= cw - 0.56), 30)
             for i in items)
    for i, cx in zip(items, xs):
        cv.box(cx, y, cw, ch, fill="card", line="line", radius=R, name="card")
        cv.box(cx, y, cw, 0.09, fill="accent", name="marker")
        if i.get("icon"):
            cv.icon(i["icon"], cx + cw - 0.72, y + 0.34, 0.42, "accent")
        cv.text(cx + 0.28, y + 0.24 + air, cw - 0.56 - (0.5 if i.get("icon") and len(str(i["value"])) > 5 else 0), 1.3,
                str(i["value"]), lo=vs, hi=vs, color="accent", font="num", bold=True, anchor="m", name="body")
        body(cv, cx + 0.28, y + 1.55 + 1.5 * air, cw - 0.56, 0.95, str(i["label"]), 14, 20 if air > 0.1 else 18)
        at = y + 2.5 + 2.5 * air
        if i.get("delta"):
            pill(cv, cx + 0.28, at, str(i["delta"]), *tone(i.get("good")), most=cw - 0.56)
        at += 0.55 if extra["delta"] else 0
        if i.get("text"):
            body(cv, cx + 0.28, at, cw - 0.56, th, str(i["text"]), 14, 14, color="soft")
        if i.get("trend"):
            spark(cv, cx + 0.18, y + ch - 1.1, cw - 0.36, 0.95, i["trend"])


def describe(gf, text: str) -> None:
    """Alt text, for screen readers."""
    gf._element.xpath(".//p:cNvPr")[0].set("descr", text[:250])


def number_format(s) -> str:
    """Excel number format from number_format and unit. Short units (%, $, M, $K) join the number; words don't."""
    vals, u = [v for se in s["series"] for v in se["values"]], str(s.get("unit") or "").replace('"', "")
    base = s.get("number_format") or ("#,##0" if all(float(v).is_integer() for v in vals) else "#,##0.0")
    if "%" in base or '"' in base or not u or not _short(u):
        return base
    lead, tail = (u[0], u[1:]) if u[0] in CURRENCY else ("", u)
    return (f'"{lead}"' if lead else "") + base + (f'"{tail}"' if tail else "")


def _short(unit: str) -> bool:
    return len(unit) <= 3 and (unit[0] in CURRENCY or unit in ("%", "K", "M", "B", "k", "m", "bn", "Cr", "L", "x"))


def bridge(s) -> tuple[list, list[tuple[str, list, str]]]:
    """A waterfall as stacked columns: an invisible base, then totals, rises and falls."""
    cats, vals = [str(v) for v in s["categories"]], s["series"][0]["values"]
    totals = {str(t).lower() for t in s.get("totals") or [cats[0], cats[-1]]}
    level, base, total, up, down = 0.0, [], [], [], []
    for cat, v in zip(cats, vals):
        is_total = cat.lower() in totals
        start, level = level, v if is_total else level + v
        if min(level, start) < 0:
            raise ValueError("a waterfall can't go below zero; use a column chart")
        base.append(None if is_total else min(start, level))
        total.append(v if is_total else None)
        up.append(v if not is_total and v >= 0 else None)
        down.append(-v if not is_total and v < 0 else None)
    return cats, [("Base", base, ""), ("Total", total, "accent"), ("Increase", up, "positive"),
                  ("Decrease", down, "negative")]


def l_chart(c, cv, s, x, y, w, h):
    if s.get("takeaway"):
        tw = 3.5
        w -= tw + 0.35
        short = len(s["takeaway"].split()) < 16   # a line to remember is set big; a whole explanation reads better plain
        size, th, _ = fit_size(s["takeaway"], tw - 0.6, h - 1.0, 18, 26 if short else 20, short)
        cv.box(x + w + 0.35, y, tw, h, fill="tint_accent", radius=R, name="card")
        cv.box(x + w + 0.35, y, 0.09, h, fill="accent", name="marker")
        body(cv, x + w + 0.7, y + 0.3, tw - 0.6, h - 0.6, s["takeaway"], 18, size, font="head" if short else "body", bold=short, anchor="m")
    kind, data = s["type"], CategoryChartData()
    unit, one = str(s.get("unit") or ""), len(s["series"]) == 1 and kind != "pie"
    what = ", ".join(v for v in (str(s["series"][0].get("name") or "") if one else "",
                                 unit if unit and not _short(unit) else "") if v)
    if one and unit and unit.lower() in str(s["series"][0].get("name", "")).lower().split():
        what = str(s["series"][0]["name"])
    if what:  # what the numbers are, since there's no axis title
        body(cv, x + 0.1, y, w - 0.1, 0.3, what, 14, 14, color="soft", anchor="m", name="unit")
        y, h = y + 0.35, h - 0.35
    if kind == "waterfall":
        names, parts = bridge(s)
    else:
        names, parts = [str(v) for v in s["categories"]], [(str(d.get("name", "")), d["values"], f"cat:{i}")
                                                           for i, d in enumerate(s["series"])]
    data.categories = names
    for name, vals, _ in parts:
        data.add_series(name, vals)
    gf = cv.slide.shapes.add_chart(CHARTS.get(kind, XL_CHART_TYPE.COLUMN_STACKED), *(Inches(v) for v in (x, y, w, h)),
                                   data)
    gf.name, ch, plot = "chart", gf.chart, gf.chart.plots[0]
    describe(gf, f"{kind} chart: {s['title']}. {', '.join(p[0] for p in parts if p[0] != 'Base')}"
                 f" by {', '.join(names)}")
    ch.has_title, ch.font.name, ch.font.size = False, cv.theme["fonts"]["body"], Pt(14)
    ch.font.color.rgb = cv._rgb("ink")
    ch.has_legend = len(s["series"]) > 1 and kind != "pie"
    if ch.has_legend:
        ch.legend.position, ch.legend.include_in_layout, ch.legend.font.size = XL_LEGEND_POSITION.TOP, False, Pt(14)
    nf = number_format(s)
    if "%" in unit and any(every := [abs(v) for d in s["series"] for v in d["values"]]) and max(every) <= 1:
        cv.warn("values of 1 or less with the unit % show as less than 1%; write 91 for 91%")
    if kind == "pie":
        _pie(cv, plot, len(names))
        return
    hot = figures_index(s.get("highlight"), names)
    pale = mix(cv.hex("accent"), cv.hex("bg"), 0.62)
    for se, (name, _, role) in zip(plot.series, parts):
        if kind == "line":
            se.format.line.color.rgb, se.format.line.width, se.smooth = cv._rgb(role), Pt(2.75), False
            se.marker.format.fill.solid()
            se.marker.format.fill.fore_color.rgb = se.marker.format.line.color.rgb = cv._rgb(role)
        elif not role:
            se.format.fill.background()
        else:
            se.format.fill.solid()
            se.format.fill.fore_color.rgb = cv._rgb(role)
            if hot is not None and len(parts) == 1:
                for i in range(len(names)):
                    fill = se.points[i].format.fill
                    fill.solid()
                    fill.fore_color.rgb = cv._rgb("accent" if i == hot else pale)
    several = kind == "line" and len(parts) > 1  # a label on every point of every line is a tangle
    _axes(cv, ch, plot, kind, nf, parts, s.get("labels", True) and kind != "area" and not several,
          len(names) * len(parts) > 24)
    if several:
        _end_labels(cv, ch, plot, parts, nf, w, h)
    if kind == "waterfall" and plot.has_data_labels:
        plot.series[0].data_labels.show_value = False


def figures_index(value, names: list) -> int | None:
    from .deck import pick_row
    return pick_row(value, names, key="highlight")


def _pie(cv, plot, n: int) -> None:
    for i in range(n):
        fill = plot.series[0].points[i].format.fill
        fill.solid()
        fill.fore_color.rgb = cv._rgb(f"cat:{i}")
    plot.has_data_labels = True
    dl = plot.data_labels
    dl.font.size, dl.show_category_name, dl.show_percentage, dl.show_value = Pt(14), True, True, False
    dl.number_format, dl.number_format_is_linked, dl.position = "0%", False, XL_LABEL_POSITION.OUTSIDE_END


def _end_labels(cv, ch, plot, parts: list, nf: str, w: float, h: float) -> None:
    """Name and latest value beside the end of each line, in place of a legend. Lines that end too close together
    for that keep the legend, with the top value above its line and the rest below."""
    ends, every = [vals[-1] for _, vals, _ in parts], [v for _, vals, _ in parts for v in vals if v is not None]
    low, high, _ = ticks(every)
    order = sorted(ends)
    wide = max(text_width(f"{name}  {v:,.1f}", 14, True) for (name, *_), v in zip(parts, ends)) + 0.25
    beside = wide < 0.3 * w and all((b - a) / (high - low) * h * 0.8 > 0.3 for a, b in zip(order, order[1:]))
    if beside:
        ch.has_legend = False
        area = ch._chartSpace.find(".//" + qn("c:plotArea"))
        for old in area.findall(qn("c:layout")):
            area.remove(old)
        area.insert(0, parse_xml(
            f'<c:layout {nsdecls("c")}><c:manualLayout><c:layoutTarget val="inner"/><c:xMode val="edge"/>'
            f'<c:yMode val="edge"/><c:x val="{0.6 / w:.3f}"/><c:y val="0.04"/><c:w val="{1 - (0.6 + wide + 0.1) / w:.3f}"/>'
            f'<c:h val="{0.96 - 0.5 / h:.3f}"/></c:manualLayout></c:layout>'))
    for se, (_, vals, role) in zip(plot.series, parts):
        lab = se.points[len(vals) - 1].data_label
        el = lab._get_or_add_dLbl()
        lab.position = (XL_LABEL_POSITION.RIGHT if beside else XL_LABEL_POSITION.ABOVE if vals[-1] == order[-1]
                        else XL_LABEL_POSITION.BELOW)
        el.find(qn("c:showVal")).set("val", "1")
        strong = theme.contrast(cv.hex(role), cv.hex("bg")) >= 4.5
        lab.font.size, lab.font.bold, lab.font.color.rgb = Pt(14), True, cv._rgb(role if strong else "ink")
        if beside:
            el.find(qn("c:showSerName")).set("val", "1")
            sep = el.makeelement(qn("c:separator"), {})
            sep.text = "  "
            el.append(sep)
        fmt = el.makeelement(qn("c:numFmt"), {"formatCode": nf, "sourceLinked": "0"})
        el.find(qn("c:idx")).addnext(fmt)  # c:idx, c:layout?, c:tx?, c:numFmt, c:spPr, c:txPr


def ticks(vals: list) -> tuple[float, float, float]:
    """(low, high, step) with about five round steps. The axis starts at zero unless the values sit far from it."""
    lo, hi = min(vals), max(vals)
    if 0 <= lo < 0.6 * hi or lo == hi:
        lo = min(0, lo)
    raw = (hi - lo or 1) / 5
    ten = 10 ** math.floor(math.log10(raw))
    step = next(m * ten for m in (1, 2, 2.5, 5, 10) if m * ten >= raw * 0.999)
    low, high = math.floor(lo / step) * step, math.ceil(hi / step) * step
    return round(low, 10), round(high, 10), round(step, 10)


def _axes(cv, ch, plot, kind: str, nf, parts: list, labels: bool, crowded: bool) -> None:
    va, ca = ch.value_axis, ch.category_axis
    if kind not in ("line", "area"):
        plot.gap_width = 55
    if kind != "line" and all((v or 0) >= 0 for _, vals, _ in parts for v in vals):
        va.minimum_scale = 0  # left to itself PowerPoint may cut the axis, and bars stop being comparable
    if "stacked" in kind or kind == "waterfall":
        plot.overlap = 100
    va.has_minor_gridlines, va.has_major_gridlines = False, not labels or crowded
    va.format.line.fill.background()
    ca.format.line.color.rgb = cv._rgb("line")
    va.tick_labels.font.size = ca.tick_labels.font.size = Pt(14)
    va.tick_labels.font.color.rgb = cv._rgb("muted")
    if kind == "line":
        low, high, step = ticks([v for _, vals, _ in parts for v in vals if v is not None])
        va.minimum_scale, va.maximum_scale, va.major_unit = low, high, step
        if all(float(v).is_integer() for v in (low, step)):
            nf_axis = nf.replace("0.00", "0").replace("0.0", "0")
        else:
            nf_axis = nf
    else:
        nf_axis = nf
    va.tick_labels.number_format, va.tick_labels.number_format_is_linked = nf_axis, False
    if va.has_major_gridlines:
        va.major_gridlines.format.line.color.rgb = cv._rgb("line")
        va.major_gridlines.format.line.width = Pt(0.75)
    if kind in ("bar", "stacked_bar"):  # first category on top, value axis stays at the bottom
        ca.reverse_order, ca.crosses = True, XL_AXIS_CROSSES.MAXIMUM
    if not labels or crowded:
        return
    plot.has_data_labels = True
    dl = plot.data_labels
    dl.font.size, dl.show_value, dl.font.bold = Pt(14), True, kind != "line"
    dl.font.color.rgb = cv._rgb("ink")
    dl.number_format, dl.number_format_is_linked = nf, False
    if "stacked" in kind or kind == "waterfall":
        dl.position = XL_LABEL_POSITION.CENTER
        for se, part in zip(plot.series, parts):
            rgb = se.format.fill.fore_color.rgb if se.format.fill.type == 1 else None
            if rgb is not None:
                light = theme.contrast(f"#{rgb}", cv.hex("on_dark")) >= 3
                lab = se.data_labels
                lab.show_value, lab.font.size, lab.font.bold, lab.position = True, Pt(14), True, XL_LABEL_POSITION.CENTER
                lab.font.color.rgb = cv._rgb("on_dark" if light else "dark")
                sign = {"Increase": '"+"', "Decrease": '"-"'}.get(part[0], "") if kind == "waterfall" else ""
                lab.number_format, lab.number_format_is_linked = sign + nf, False
    else:
        dl.position = XL_LABEL_POSITION.ABOVE if kind == "line" else XL_LABEL_POSITION.OUTSIDE_END
    va.visible = False


# ---------- tables ----------

def _cell_lines(cell, theme_hex: dict) -> None:
    """Bottom and top rules only. a:lnX must come before the fill, or PowerPoint offers a repair."""
    tcPr = cell._tc.get_or_add_tcPr()
    for at, side in enumerate(("L", "R", "T", "B")):
        ln = tcPr.makeelement(qn(f"a:ln{side}"), {})
        hexc, pt = theme_hex.get(side, (None, 0))
        if hexc:
            ln.set("w", str(int(pt * 12700)))
            fill = ln.makeelement(qn("a:solidFill"), {})
            fill.append(fill.makeelement(qn("a:srgbClr"), {"val": hexc.lstrip("#")}))
        else:
            ln.set("w", "0")
            fill = ln.makeelement(qn("a:noFill"), {})
        ln.append(fill)
        tcPr.insert(at, ln)


def _text_of(v) -> str:
    return str(v["text"]) if isinstance(v, dict) else str(v)


def l_table(c, cv, s, x, y, w, h):
    from .deck import _NUM, col_shares, pick_row
    heads, rows = [str(v) for v in s["columns"]], s["rows"]
    plain = [[_text_of(v) for v in r] for r in rows]
    shares = col_shares(heads, plain)
    num = [all(_NUM.match(r[k]) for r in plain) and any(r[k].strip() for r in plain) for k in range(len(heads))]
    pad = 0.14
    def height(r, size, bold):
        return max(need_h(v or " ", size, w * sh - 2 * pad, bold) for v, sh in zip(r, shares)) + 0.2
    for size in range(20 if len(rows) < 5 else 18, 11, -1):
        hs = [height(heads, size, True)] + [height(r, size, False) for r in plain]
        if sum(hs) <= h:
            break
    else:
        cv.warn("the table has more text than the slide can hold; cut rows or words")
    even = min({1: 1.2, 2: 1.2, 3: 1.2, 4: 1.0}.get(len(rows), 0.9), (h - hs[0]) / max(1, len(hs) - 1))
    tall = [max(0.45, hs[0])] + [max(v, even) for v in hs[1:]]
    hs = tall if sum(tall) <= h + 0.01 else hs
    gf = cv.slide.shapes.add_table(len(hs), len(heads), *(Inches(v) for v in (x, y, w, sum(hs))))
    gf.name, tb = "table", gf.table
    describe(gf, f"Table: {s['title']}")
    tb.horz_banding = False
    gf._element.find(".//" + qn("a:tableStyleId")).text = PLAIN_TABLE
    hot = pick_row(s.get("highlight_row"), [r[0] for r in plain])
    total = len(rows) - 1 if s.get("total") else None
    for k, sh in enumerate(shares):
        tb.columns[k].width = Inches(w * sh)
    for r, rh in enumerate(hs):
        tb.rows[r].height = Inches(rh)
        for k in range(len(heads)):
            cell, v = tb.cell(r, k), heads[k] if r == 0 else rows[r - 1][k]
            t = v.get("tone") if isinstance(v, dict) else None
            strong = r == 0 or r - 1 in (hot, total) or bool(t)
            color = "ink" if r == 0 else t if t and t != "neutral" else "accent" if r - 1 == hot and not t else "ink"
            fill = TONES[t] if t else "tint_accent" if r and r - 1 == hot else None
            if fill:
                cell.fill.solid()
                cell.fill.fore_color.rgb = cv._rgb(fill)
            else:
                cell.fill.background()
            _cell_lines(cell, {"B": (cv.hex("accent"), 1.75) if r == 0 else (cv.hex("line"), 0.75),
                               **({"T": (cv.hex("ink"), 1.25)} if r and r - 1 == total else {})})
            cell.margin_left = cell.margin_right = Inches(pad)
            cell.margin_top = cell.margin_bottom = Inches(0.05)
            cell.vertical_anchor = MSO_ANCHOR.BOTTOM if r == 0 else MSO_ANCHOR.MIDDLE
            cell.text_frame.word_wrap = True
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.RIGHT if num[k] else PP_ALIGN.LEFT
            run = p.add_run()
            run.text, f = _text_of(v), run.font
            f.name, f.size, f.bold, f.color.rgb = cv.theme["fonts"]["body"], Pt(size), strong, cv._rgb(color)


def l_scorecard(c, cv, s, x, y, w, h):
    heads, rows = [str(v) for v in s["columns"]], s["rows"]
    n = len(heads) - 1
    changed = any(len(r) > n + 1 and str(r[n + 1]).strip() for r in rows)
    hot = s.get("highlight_col")
    mw = w * (0.38 if changed else 0.46)
    vw = (w - mw) / (n + changed)
    hh, rh = 0.6, min(0.95, (h - 0.6) / len(rows))
    y = settle(y, h, hh + rh * len(rows))
    if changed:
        heads.append(s.get("change_label") or "Change")
    xs = [x] + [x + mw + j * vw for j in range(len(heads) - 1)]
    ws = [mw] + [vw] * (len(heads) - 1)
    if isinstance(hot, int) and 1 <= hot <= n:
        cv.box(xs[hot], y, vw, hh + rh * len(rows), fill="tint_accent", radius=R, name="card")
    for j, (hx, hw, t) in enumerate(zip(xs, ws, heads)):
        body(cv, hx, y, hw, hh, t, 14, 16, bold=True, color="accent" if j == hot else "soft", anchor="m",
             align="c" if j else "l")
    cv.line(x, y + hh, x + w, y + hh, "accent", 1.75)
    for i, r in enumerate(rows):
        ry = y + hh + i * rh
        if i:
            cv.line(x, ry, x + w, ry, "line", 0.75)
        body(cv, x, ry, mw - 0.1, rh, str(r[0]), 14, 18, anchor="m")
        for j in range(1, n + 1):
            cv.text(xs[j], ry, vw, rh, str(r[j]), lo=14, hi=24, font="num", bold=j == hot, anchor="m", align="c",
                    color="accent" if j == hot else "ink", name="body")
        if changed and len(r) > n + 1 and str(r[n + 1]).strip():
            bad = len(r) > n + 2 and str(r[n + 2]).lower() == "bad"
            pill(cv, xs[-1] + vw / 2, ry + rh / 2 - 0.195, str(r[n + 1]), *tone(not bad), size=16, align="c", most=vw)


# ---------- the rest ----------

def l_summary(c, cv, s, x, y, w, h):
    reasons = s["reasons"]
    if s.get("ask"):
        cv.box(x, y, 4.1, h, fill="dark", radius=R, name="card")
        body(cv, x + 0.35, y + 0.35, 3.4, 0.35, s.get("ask_label") or "The ask", 14, 14, color="dark_accent", bold=True)
        body(cv, x + 0.35, y + 0.8, 3.4, h - 1.15, s["ask"], 18, 32, font="head", bold=True, color="on_dark",
             anchor="m")
        x, w = x + 4.45, w - 4.45
    rh = h / len(reasons)
    tw = w - 0.95
    for size in range(22, 15, -1):
        tall = [need_h(r["head"], size, tw, True) + 0.05 + (need_h(str(r["text"]), size - 4, tw) if r.get("text") else 0)
                for r in reasons]
        if max(tall) <= rh - 0.3:
            break
    for i, (r, used) in enumerate(zip(reasons, tall)):
        ry = y + i * rh
        if i:
            cv.line(x, ry, x + w, ry, "line", 0.75)
        at = ry + max(0.1, (rh - used) / 2)
        cv.box(x, ry + rh / 2 - 0.31, 0.62, 0.62, fill="tint_accent", radius=0.31, name="marker")
        cv.text(x, ry + rh / 2 - 0.31, 0.62, 0.62, str(i + 1), lo=20, hi=20, color="accent", font="num", bold=True,
                align="c", anchor="m", name="number")
        hh = need_h(r["head"], size, tw, True)
        body(cv, x + 0.95, at, tw, hh + 0.02, r["head"], size, size, font="head", bold=True)
        if r.get("text"):
            body(cv, x + 0.95, at + hh + 0.05, tw, max(0.2, ry + rh - at - hh - 0.07), str(r["text"]), 12, size - 4,
                 color="soft")


def l_image(c, cv, s, x, y, w, h):
    from .deck import safe
    p = safe(s["path"], c.root)
    if not p.is_file():
        raise ValueError(f"slide {c.n} (image): file not found: {s['path']}")
    side = s.get("items")
    bw, bh = w * (0.6 if side else 1.0), h - (0.45 if s.get("caption") else 0)
    pic = cv.slide.shapes.add_picture(str(p), Inches(x), Inches(y), width=Inches(bw))
    if pic.height > Inches(bh):
        pic.width, pic.height = int(pic.width * Inches(bh) / pic.height), Inches(bh)
    if not side:
        pic.left = Inches(x) + (Inches(bw) - pic.width) // 2
    pic.name = "picture"
    describe(pic, str(s.get("alt") or s.get("caption") or s["title"]))
    pic.line.color.rgb, pic.line.width = cv._rgb("line"), Pt(0.75)
    if s.get("caption"):
        body(cv, Emu(pic.left).inches, y + Emu(pic.height).inches + 0.1, bw, 0.35, s["caption"], 12, 14, color="muted")
    if side:
        points(cv, side, x + bw + 0.4, y, w - bw - 0.4, h, measure(side, w - bw - 0.4, h, 14, 20)[0], air=0.2)


def l_timeline(c, cv, s, x, y, w, h):
    steps = s["steps"]
    xs, cw = cols(len(steps), x, w, 0.25)
    size = min(fit_size(str(k.get("text") or " "), cw - 0.4, h - 2.2, 14, 20)[0] for k in steps)
    th = max(need_h(str(k.get("text") or " "), size, cw - 0.4) for k in steps)
    any_text = any(k.get("text") for k in steps)
    ls = min(fit_size(k["label"], cw, 0.8, 16, 26, True)[0] for k in steps)
    ch = min(h - 1.5, max(1.9, th + 0.6)) if any_text else 0
    y = settle(y, h, 1.5 + ch)
    ly = y + 1.1
    cv.line(x, ly, x + w, ly, "line", 2.5)
    for i, (k, cx) in enumerate(zip(steps, xs)):
        state = k.get("state") or ("active" if i == len(steps) - 1 and not any(z.get("state") for z in steps) else "todo")
        body(cv, cx, y, cw, 0.85, k["label"], 14, ls, font="head", bold=True, anchor="b",
             color="accent" if state == "active" else "ink")
        d = 0.3
        cv.box(cx, ly - d / 2, d, d, fill={"done": "positive", "active": "accent"}.get(state, "bg"),
               line={"done": "positive"}.get(state, "accent"), weight=2.25, shape="ellipse", name="marker")
        if any_text:
            cv.box(cx, ly + 0.4, cw, ch, fill="tint_accent" if state == "active" else "card", line="line", radius=R,
                   name="card")
            body(cv, cx + 0.2, ly + 0.6, cw - 0.4, ch - 0.4, str(k.get("text") or ""), 12, size, color="soft")


# ---------- picture-led slides ----------

def _picture(c, s, key="path"):
    from .deck import safe
    p = safe(s[key], c.root)
    if not p.is_file():
        raise ValueError(f"slide {c.n} ({s.get('layout', 'inset')}): picture not found: {s[key]}. Get it with find_pictures first")
    return p


def _behind(cv, data: bytes, alt: str) -> None:
    import io
    pic = cv.slide.shapes.add_picture(io.BytesIO(data), 0, 0, Inches(W), Inches(H))
    pic.name = "figure backdrop"
    describe(pic, alt)
    tree = cv.slide.shapes._spTree
    tree.remove(pic._element)
    tree.insert(2, pic._element)  # under everything, after the two group properties


def _who(p) -> str:
    """Who made a picture, from the book find_pictures keeps beside it."""
    import json
    try:
        return json.loads((p.parent / "credits.json").read_text())[p.name]["credit"].replace(", Wikimedia Commons", "")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""


def _credit(c, cv, s, p, side) -> None:
    """The photographer, small, in the corner away from the words."""
    who = s.get("credit") or _who(p)
    if not who:
        return
    who = "Picture: " + (who if not re.match(r"(?i)public domain|cc0|cc |no restrictions|free licence", who) else f"Wikimedia Commons, {who}")
    while text_width(who, 12) > 5.2:
        who = who[:-6].rstrip(" ,/") + "…"
    if c.t["name"] == "day":  # under the words, on the paper: over a photo nobody can read it
        body(cv, 0.75 if side != "right" else W - 0.75 - 5.4, 7.08, 5.4, 0.28, who, 12, 12, color="muted", anchor="m", name="footer")
        return
    x = 0.5 if side == "right" else W - 5.9
    body(cv, x, 7.08, 5.4, 0.28, who, 12, 12, color="muted", align="l" if side == "right" else "r", anchor="m", name="footer")


# ---------- scenes drawn for the deck (explain.stills): the picture behind, the words and every label real text ----------

def _fact_size(value, w: float, h: float, lo: int, hi: int) -> int:
    """The largest size that keeps a number on one line. Georgia Bold, the numbers' face, runs a fifth wider than the estimate."""
    size = hi
    while size > lo and (text_width(str(value), size, True) * 1.2 > w or size * 1.25 / 72 > h + 0.1):
        size -= 1
    return size


def _quiet(jpg: bytes, side: str, tone: str) -> bytes:
    """The picture with its words' side calmed towards one colour, so stars and sparks never sit under text."""
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(jpg)).convert("RGB")
    wide, tall = im.size
    row = [round(255 * 0.72 * (1 - max(0.0, min(1.0, (i / wide - 0.34) / 0.16)))) for i in range(wide)]
    mask = Image.new("L", (wide, 1))
    mask.putdata(row if side == "left" else row[::-1])
    im.paste(Image.new("RGB", im.size, tuple(int(tone[i:i + 2], 16) for i in (1, 3, 5))), (0, 0), mask.resize(im.size))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def _side(c, s, n: int) -> str:
    """Where the words go. Left, then right, by turns, so the deck doesn't read as one template; the cover starts left."""
    return s.get("side") or ("left" if s["layout"] == "cover" or n % 2 else "right")


def drawn(c) -> dict[int, dict]:
    """{slide number: its drawn scene}, all drawn in one go before the slides are laid out."""
    todo = [(n, s) for n, s in enumerate(c.spec["slides"], 1) if s.get("draw")]
    if not todo:
        return {}
    from .. import explain
    from .deck import safe
    src = safe(c.spec["scenes"], c.root)
    if not src.is_file():
        raise ValueError(f"scenes file not found: {c.spec['scenes']}")
    if bad := explain.syntax(src):
        raise ValueError(f"{src.name} doesn't run. {bad}")
    k, wants = 0, []
    for n, s in todo:
        k += s["layout"] == "scene"
        s["side"] = _side(c, s, k)
        big = s["layout"] == "cover"
        x, w = (0.46, 0.53) if big else (0.45, 0.525)
        wants.append({"name": s["draw"], "room": [x if s["side"] == "left" else 1 - x - w, 0.05 if big else 0.07, w, 0.88 if big else 0.85],
                      "tint": c.t["ground"], "dark": c.t["name"] != "day"})
    got = explain.stills(src.read_text(encoding="utf-8"), wants, name=src.name)
    if errors := list(dict.fromkeys(e for r in got for e in r["errors"])):
        raise ValueError(f"{src.name}: " + " / ".join(errors[:4]))
    for (n, s), r, w in zip(todo, got, wants):
        where, sub = f"slide {n} ({s['layout']})", r["subject"]
        if r["dark"] != (c.t["name"] != "day"):
            c.warnings.append(f"{where}: this scene's look is {'dark' if r['dark'] else 'light'} and the deck is {'dark' if c.t['name'] != 'day' else 'light'}. "
                              f"Use a {'light look (studio, sky)' if c.t['name'] == 'day' else 'dark look (lab, space, dusk, sea)'}")
        c.warnings += [f"{where}: {x}" for x in (r.get("odd") or [])[:2]]
        if not sub:
            c.warnings.append(f"{where}: the scene is empty")
        elif max((sub["x1"] - sub["x0"]) / (w["room"][2] * 1920), (sub["y1"] - sub["y0"]) / (w["room"][3] * 1080)) < 0.45:
            c.warnings.append(f"{where}: the scene is small in its space; bring things closer together, or view: {{ zoom: 1.4 }}")
        if len([x for x in r["labels"] if not x["pin"]]) > 4:
            c.warnings.append(f"{where}: more than 4 labels; keep the ones the words talk about")
    return {n: r for (n, _), r in zip(todo, got)}


def _set_scene(c, cv, s) -> dict:
    """The drawn picture behind everything, its labels as real text boxes with a line to what they name. Returns its colours."""
    r = c.stills[c.n]
    look = {"ink": r["colors"]["--ink"], "accent": r["colors"]["--accent"]} if r["dark"] else {"ink": cv.theme["ink"], "accent": cv.theme["accent"]}
    look["soft"] = mix(look["ink"], r["bottom"].upper(), 0.14) if r["dark"] else cv.theme["soft"]
    said = ", ".join(x["text"] for x in r["labels"])
    _behind(cv, _quiet(r["jpg"], s["side"], r["bottom"].upper()) if r.get("stars") else r["jpg"], str(s.get("alt") or f"Illustration for: {s['title']}" + (f". It shows {said}" if said else "")))
    card, ink = r["colors"]["--card"].upper(), r["colors"]["--ink"].upper()
    at = lambda x: (x["x0"] * W, x["y0"] * H, (x["x1"] - x["x0"]) * W, (x["y1"] - x["y0"]) * H)
    for x in r["labels"]:
        if not x["pin"]:
            bx, by, bw, bh = at(x)
            ax, ay = x["ax"] * W, x["ay"] * H
            cv.line(ax, ay, min(max(ax, bx), bx + bw), min(max(ay, by), by + bh), color=x["color"].upper(), weight=2)
            cv.box(ax - 0.06, ay - 0.06, 0.12, 0.12, fill=x["color"].upper(), line=card, weight=1.5, shape="ellipse", name="figure dot")
    for x in r["labels"]:
        bx, by, bw, bh = at(x)
        cv.box(bx, by, bw, bh, fill=x["color"].upper() if x["pin"] else card, line=None if x["pin"] else mix(card, x["color"].upper(), 0.5), radius=bh / 2 if x["pin"] else 0.13, weight=1.25, name="figure label")
        cv.text(bx - 0.1, by, bw + 0.2, bh, x["text"], lo=12, hi=16, color=card if x["pin"] else ink, bold=True, align="c", anchor="m", name="figure label text")
    return look


def l_scene(c, cv, s):
    """One idea, drawn: a sentence for a title, two or three to explain it, and a scene that shows it."""
    look = _set_scene(c, cv, s)
    w = 5.0
    x, facts = 0.75 if s["side"] == "left" else W - 0.75 - w, s.get("facts") or []
    for k in range(5):  # smaller words before a crowded slide
        tp, bp = 44 - 3 * k, 21 - k
        ts, th, _ = fit_size(s["title"], w, 2.9 - 0.2 * k, 26, tp, cv.theme["head_bold"])
        bh = need_h(s["text"], bp, w) if s.get("text") else 0
        fw = (w - 0.3 * (len(facts) - 1)) / len(facts) if facts else 0
        vs = min((_fact_size(f["value"], fw, 0.62, 18, 40 - 2 * k) for f in facts), default=0)
        lh = max((need_h(str(f["label"]), 15, fw) for f in facts), default=0)
        fh = vs * 1.25 / 72 + lh + 0.08 if facts else 0
        wh = need_h(s["wonder"], bp - 1, w - 0.1) if s.get("wonder") else 0
        parts = [v for v in (0.3 if s.get("kicker") else 0, th, bh, fh, wh + 0.22 if wh else 0) if v]
        gap = 0.3
        if sum(parts) + gap * (len(parts) - 1) <= 6.3:
            break
    else:
        cv.warn("too much on this slide: shorten the text, or drop the facts or the wonder line")
    y = max(0.55, (H - sum(parts) - gap * (len(parts) - 1)) / 2 - 0.05)
    if s.get("kicker"):
        body(cv, x, y, w, 0.3, s["kicker"].upper(), 14, 14, color=look["accent"], bold=True, anchor="m", name="unit")
        y += 0.3 + gap * .4
    title(cv, s["title"], "scene", x, y, w, th + 0.05, ts, ts, look["ink"])
    y += th + gap
    if bh:
        body(cv, x, y, w, bh + 0.05, s["text"], bp, bp, color=look["soft"])
        y += bh + gap
    for k, f in enumerate(facts):
        fx = x + k * (fw + 0.3)
        cv.text(fx, y, fw, vs * 1.25 / 72 + 0.03, str(f["value"]), lo=vs, hi=vs, color=look["accent"], font="num", bold=True, name="number")
        body(cv, fx, y + 0.04 + vs * 1.25 / 72, fw, lh + 0.05, str(f["label"]), 15, 15, color=look["soft"], name="unit")
    y += fh + gap if facts else 0
    if wh:
        cv.box(x, y, 0.6, 0.05, fill=look["accent"], name="marker")
        cv.text(x, y + 0.2, w, wh + 0.05, s["wonder"], lo=bp - 1, hi=bp - 1, color=look["ink"], font="head", italic=True, name="body")


def s_cover(c, cv, s):
    from . import scene
    side = s.get("side") or "left"
    if s.get("draw"):
        look, p = _set_scene(c, cv, s), None
        col, x, w = look["accent"], 0.8 if side == "left" else W - 0.8 - 5.9, 5.9
    else:
        look, p = {"ink": "on_dark", "soft": "soft"}, _picture(c, s)
        data, col, _ = scene.bake(p, side, s.get("frame") or "horizon", cv.theme["dark"], c.stars, c.n, day=c.t["name"] == "day")
        _behind(cv, data, str(s.get("alt") or s["title"]))
        x, w = (0.8, 7.6) if side != "right" else (W - 8.4, 7.6)
        if c.t["name"] == "day":
            col, w = cv.theme["accent"], 5.0 if (s.get("frame") or "horizon") == "horizon" else 5.9   # clear of the picture, which starts at 6.1 or 7.1
            x = 0.8 if side != "right" else W - 0.8 - w
    size, used, _ = fit_size(s["title"], w, 3.3, 40, 80, cv.theme["head_bold"])
    sub = need_h(s["subtitle"], 22, w - 0.4) if s.get("subtitle") else 0
    y = max(0.9, (H - used - sub - 1.0) / 2) if side != "bottom" else H - 0.9 - used - sub - 0.4
    if s.get("kicker"):
        body(cv, x, y - 0.5, w, 0.36, s["kicker"].upper(), 14, 14, color=col, bold=True, anchor="m", name="unit")
    title(cv, s["title"], "cover", x, y, w, used + 0.1, size, size, look["ink"])
    if sub:
        cv.box(x, y + used + 0.28, 0.9, 0.05, fill=col, name="marker")
        body(cv, x, y + used + 0.5, w - 0.4, sub + 0.1, s["subtitle"], 18, 22, color=look["soft"])
    if p:
        _credit(c, cv, s, p, side)


def l_photo(c, cv, s):
    """One subject, one great picture: its name, the line that hooks you, a little to read, numbers, close-ups, a last thought."""
    from . import scene
    p = _picture(c, s)
    c.photos += 1
    side = s.get("side") or ("left" if c.photos % 2 else "right")
    data, col, _ = scene.bake(p, side, s.get("frame") or "whole", cv.theme["dark"], c.stars, c.n, day=c.t["name"] == "day")
    col = cv.theme["accent"] if c.t["name"] == "day" else col
    _behind(cv, data, str(s.get("alt") or s["title"]))
    x, w = (0.75 if side != "right" else W - 0.75 - 5.9), 5.9
    facts, insets, gap = s.get("facts") or [], s.get("insets") or [], 0.2
    low = 7.0
    for lo in (18, 17, 16, 15, 14):  # smaller words before a crowded slide
        hook_pt, text_pt = lo + 6, lo
        ts, th, _ = fit_size(s["title"], w, 1.5, 34, 66 - 5 * (18 - lo), cv.theme["head_bold"])
        hh = need_h(s["hook"], hook_pt, w) if s.get("hook") else 0
        bh = need_h(s["text"], text_pt, w) if s.get("text") else 0
        wh = need_h(s["wonder"], text_pt + 1, w - 0.3) if s.get("wonder") else 0
        fw = (w - 0.2 * (len(facts) - 1)) / len(facts) if facts else 0
        vs = min((_fact_size(f["value"], fw, 0.5, 16, 30) for f in facts), default=0)
        lh = max((need_h(str(f["label"]), 14, fw) for f in facts), default=0)
        fh = 0.12 + vs * 1.25 / 72 + lh + 0.05 if facts else 0
        tall = 1.25 if len(insets) > 1 or lo < 16 else 1.6
        ih = tall + (0.3 if len(insets) > 1 and any(i.get("caption") for i in insets) else 0) if insets else 0
        parts = [v for v in (0.3 if s.get("kicker") else 0, th, hh, bh, fh, ih, wh) if v]
        need = sum(parts) + gap * (len(parts) - 1)
        if need <= low - 0.45:
            break
    else:
        cv.warn("too much on this slide: shorten the text, or drop the insets or a fact")
    if facts and insets and wh and bh:
        cv.warn("facts, close-ups and a wonder line under the text: too many small pieces. Keep one or two of them")
    gap = min(0.34, gap + max(0, low - 0.45 - need) / max(1, len(parts) - 1) * .5)
    y = max(0.4, (H - sum(parts) - gap * (len(parts) - 1)) / 2 - 0.05)
    if s.get("kicker"):
        body(cv, x, y, w, 0.3, s["kicker"].upper(), 14, 14, color=col, bold=True, anchor="m", name="unit")
        y += 0.3 + gap * .5
    title(cv, s["title"], "photo", x, y, w, th + 0.05, ts, ts, "on_dark")
    y += th + gap * .7
    if hh:
        cv.text(x, y, w, hh + 0.05, s["hook"], lo=hook_pt, hi=hook_pt, color=col, font="head", italic=True, name="body")
        y += hh + gap
    if bh:
        body(cv, x, y, w, bh + 0.05, s["text"], text_pt, text_pt, color="soft")
        y += bh + gap
    if facts:
        cv.line(x, y, x + w, y, mix(col, cv.theme["dark"], .55), 1)
        for k, f in enumerate(facts):
            fx = x + k * (fw + 0.2)
            cv.text(fx, y + 0.12, fw, vs * 1.25 / 72 + 0.03, str(f["value"]), lo=vs, hi=vs, color="on_dark", font="num", bold=True, name="number")
            body(cv, fx, y + 0.14 + vs * 1.25 / 72, fw, lh + 0.05, str(f["label"]), 14, 14, color="soft", name="unit")
        y += fh + gap
    if insets:
        import io
        iw = tall * 1.6 if len(insets) == 1 else min(2.2, (w - 0.2 * (len(insets) - 1)) / len(insets))
        for k, i in enumerate(insets):
            q, ix = _picture(c, i), x + k * (iw + 0.2)
            pic = cv.slide.shapes.add_picture(io.BytesIO(scene.inset(q, 480, iw / tall)), Inches(ix), Inches(y), Inches(iw), Inches(tall))
            pic.name = "picture"
            describe(pic, str(i.get("alt") or i.get("caption") or q.stem))
            pic.line.color.rgb, pic.line.width = cv._rgb(mix(col, cv.theme["dark"], .4)), Pt(1)
            if i.get("caption") and len(insets) == 1:   # beside it, where there is room to read
                body(cv, ix + iw + 0.2, y, w - iw - 0.2, tall, i["caption"], 15, 16, color="soft", anchor="m", name="unit")
            elif i.get("caption"):
                body(cv, ix, y + tall + 0.03, iw, 0.27, i["caption"], 13, 13, color="soft", name="unit")
        y += ih + gap
    if wh:
        cv.box(x, y + 0.02, 0.05, wh, fill=col, name="marker")
        cv.text(x + 0.25, y, w - 0.3, wh + 0.05, s["wonder"], lo=text_pt + 1, hi=text_pt + 1, color="on_dark", font="body", italic=True, name="body")
    _credit(c, cv, s, p, side)


def l_gallery(c, cv, s):
    """The slide that goes wide: three or four pictures in a row, each with a name or a date and a sentence or two."""
    import io
    from . import scene
    items, x0, gap, y, wide = s["items"], 0.75, 0.32, 0.55, W - 1.5
    n = len(items)
    w, col, ps = (wide - gap * (n - 1)) / n, cv.theme["accent" if c.t["name"] == "day" else "accent2"], [_picture(c, i) for i in items]
    if s.get("kicker"):
        body(cv, x0, y, wide, 0.3, s["kicker"].upper(), 14, 14, color=col, bold=True, anchor="m", name="unit")
        y += 0.36
    ts, th, _ = fit_size(s["title"], wide, 1.25, 30, 42, cv.theme["head_bold"])
    title(cv, s["title"], "gallery", x0, y, wide, th + 0.05, ts, ts, "on_dark")
    y += th + 0.08
    if s.get("hook"):
        hh = need_h(s["hook"], 20, wide)
        cv.text(x0, y, wide, hh + 0.05, s["hook"], lo=20, hi=20, color=col, font="head", italic=True, name="body")
        y += hh + 0.05
    y += 0.17
    for pt in (17, 16, 15, 14):
        nh = max(need_h(str(i["title"]), pt + 4, w, True) for i in items)
        bh = max(need_h(str(i.get("text") or " "), pt, w) for i in items)
        tall = 6.9 - y - 0.12 - nh - bh
        if tall >= (2.5 if pt > 14 else 0):
            break
    if tall < 1.5:
        cv.warn("the words leave the pictures too little room: shorten the text under them")
    tall = max(1.2, min(tall, w * 1.05))
    y += max(0, (6.95 - y - tall - 0.12 - nh - bh) * 0.4)   # a little air when there's plenty
    for k, (i, p) in enumerate(zip(items, ps)):
        x = x0 + k * (w + gap)
        pic = cv.slide.shapes.add_picture(io.BytesIO(scene.inset(p, 720, w / tall)), Inches(x), Inches(y), Inches(w), Inches(tall))
        pic.name = "picture"
        describe(pic, str(i.get("alt") or i["title"]))
        body(cv, x, y + tall + 0.12, w, nh + 0.05, str(i["title"]), pt + 4, pt + 4, color="on_dark", font="head", bold=True, name="body")
        body(cv, x, y + tall + 0.12 + nh, w, bh + 0.05, str(i.get("text") or ""), pt, pt, color="soft", name="body")
    who = "; ".join(dict.fromkeys(v for v in map(_who, ps) if v))
    while text_width(who, 12) > wide - 0.8:
        who = who[:-6].rstrip(" ,;/") + "…"
    if who:
        body(cv, x0, 7.08, wide, 0.28, f"Pictures: {who}", 12, 12, color="muted", anchor="m", name="footer")


def fade(slide) -> None:
    """A soft cross-fade between picture slides: the plain 2007 transition, in its place in the schema."""
    el = slide._element
    t = parse_xml(f'<p:transition {nsdecls("p")} spd="med"><p:fade/></p:transition>')
    after = el.find(qn("p:clrMapOvr"))
    (after if after is not None else el.find(qn("p:cSld"))).addnext(t)


FULL = {"cover": s_cover, "photo": l_photo, "gallery": l_gallery, "scene": l_scene, "title": s_title, "section": s_section, "statement": s_statement, "quote": s_quote, "closing": s_closing}
CONTENT = {"summary": l_summary, "bullets": l_bullets, "two_col": l_two_col, "compare": l_compare, "kpis": l_kpis,
           "chart": l_chart, "table": l_table, "scorecard": l_scorecard, "image": l_image, "timeline": l_timeline}
FIGURES = tuple(k for k in figures.KINDS if k != "chart")


def footer(c, cv, s) -> None:
    y, name = 6.95, c.spec["title"]
    if s.get("source"):
        body(cv, M, y, 7.4, 0.3, f"Source: {s['source']}", 12, 12, color="muted", anchor="m", name="footer")
    keep = len(name)
    while text_width(name[:keep], 12) > 4.0:
        keep -= 1
    name = name if keep == len(name) else name[:keep].rstrip() + "…"
    cv.text(W - M - 4.6, y, 4.6, 0.3, name + "   ", lo=12, hi=12, color="muted", align="r", anchor="m", name="footer")
    p = cv.slide.shapes[-1].text_frame.paragraphs[0]._p
    run = p.find(qn("a:r"))  # a real slide number field, so it stays right when slides move
    fld = p.makeelement(qn("a:fld"), {"id": "{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}", "type": "slidenum"})
    rpr = run.find(qn("a:rPr"))
    fld.append(deepcopy(rpr))
    t = fld.makeelement(qn("a:t"), {})
    t.text = str(c.n)
    fld.append(t)
    run.addnext(fld)


def strip(cv, text: str) -> None:
    """The so-what, across the bottom of the body."""
    cv.box(M, 5.95, CW, 0.72, fill="tint_accent", radius=R, name="card")
    cv.box(M, 5.95, 0.09, 0.72, fill="accent", name="marker")
    body(cv, M + 0.35, 5.99, CW - 0.6, 0.64, text, 14, 18, bold=True, anchor="m")


def draw(c, slide, s: dict) -> None:
    lay = s["layout"]
    cv = PptxCanvas(slide, c.t, c.warnings, f"slide {c.n} ({lay})")
    backdrop(cv, "bg")
    if lay == "section":
        c.sections += 1
        c.section = s["title"]
    if lay in FULL:
        FULL[lay](c, cv, s)
        if c.stars and lay not in ("cover", "photo", "scene", "quote", "section"):
            import io
            from . import scene
            buf = io.BytesIO()
            scene.sky(c.t["dark"], c.t["accent2"], (.75, .4), True, c.n).save(buf, "JPEG", quality=88)
            _behind(cv, buf.getvalue(), "")
    else:
        kicker = s.get("kicker") or c.section
        if kicker:
            body(cv, M, 0.3, CW, 0.26, kicker, 12, 12, color="accent", bold=True, anchor="m", name="footer")
        ty = 0.58 if kicker else 0.45
        size, used, _ = fit_size(s["title"], CW, 0.95, 20, 28 if c.t["name"] not in ("night", "day") else 36, cv.theme["head_bold"])
        title(cv, s["title"], lay, M, ty, CW, 0.95, size, size)
        top = max(1.4, ty + used + 0.25)
        low = BOTTOM
        if s.get("takeaway") and lay != "chart":
            strip(cv, s["takeaway"])
            low = 5.75
        if lay in FIGURES:
            figures.draw(cv, {**{k: v for k, v in s.items() if k != "title"}, "kind": lay}, M, top, CW, low - top)
        else:
            CONTENT[lay](c, cv, s, M, top, CW, low - top)
        footer(c, cv, s)
    if c.t["name"] in ("night", "day"):
        fade(slide)
    if s.get("notes"):
        slide.notes_slide.notes_text_frame.text = s["notes"]


# ---------- the template part: theme colours, fonts and a 16:9 master ----------

def brand(prs, t: dict) -> None:
    """Put the theme's colours and fonts into the file, so anything the owner adds by hand matches."""
    from lxml import etree
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    master = prs.slide_master
    part = master.part.part_related_by(RT.THEME)
    root = etree.fromstring(part.blob)
    names = dict(dk1=t["ink"], lt1=t["bg"], dk2=t["dark"], lt2=t["panel"], hlink=t["accent"], folHlink=t["muted"],
                 **{f"accent{i + 1}": v for i, v in enumerate(t["cats"][:6])})
    scheme = root.find(".//" + qn("a:clrScheme"))
    scheme.set("name", t["name"])
    for el in scheme:
        key = etree.QName(el).localname
        for old in list(el):
            el.remove(old)
        etree.SubElement(el, qn("a:srgbClr")).set("val", names[key].lstrip("#"))
    for tag, role in (("a:majorFont", "head"), ("a:minorFont", "body")):
        root.find(f".//{qn(tag)}/{qn('a:latin')}").set("typeface", t["fonts"][role])
    part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    k = W / 10  # the stock template is 10 inches wide
    for holder in [master, *master.slide_layouts]:
        for sh in holder.placeholders:
            if sh._element.find(f".//{qn('a:xfrm')}") is not None:
                sh.left, sh.width = int(sh.left * k), int(sh.width * k)
    style = master._element.find(f".//{qn('p:titleStyle')}/{qn('a:lvl1pPr')}")
    style.set("algn", "l")
    style.find(qn("a:defRPr")).set("sz", "2800")
    style.find(qn("a:defRPr")).set("b", "1" if t["head_bold"] else "0")
