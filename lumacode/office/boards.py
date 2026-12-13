"""Planning figures: roadmap (work streams over periods) and matrix (items on two axes)."""
from __future__ import annotations

from .canvas import fit_size, text_width
from .figures import R, gap, need, need_dict, need_list, need_text, one_line, scale

TONES = {"accent": ("accent", "on_dark"), "info": ("tint_info", "info"), "positive": ("tint_positive", "positive"),
         "negative": ("tint_negative", "negative"), "gold": ("tint_gold", "gold"), "neutral": ("tint_neutral", "soft")}


# ---------- roadmap ----------

def _period(v, names: list, where: str) -> int:
    """0-based period from its name or its 1-based number."""
    low = [str(n).strip().lower() for n in names]
    if isinstance(v, str) and v.strip().lower() in low:
        return low.index(v.strip().lower())
    need(isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= len(names), where,
         f"must be one of the periods ({', '.join(map(str, names))}) or a number from 1 to {len(names)}")
    return v - 1


def _check_roadmap(s, where):
    periods = need_list(s, "periods", where, 2, 12)
    for i, lane in enumerate(need_list(s, "lanes", where, 1, 7)):
        at = f"{where} lanes[{i}]"
        need_text(need_dict(lane, at), "label", at)
        for j, b in enumerate(need_list(lane, "bars", at, 1, 8)):
            here = f"{at}.bars[{j}]"
            need_text(need_dict(b, here), "text", here)
            a = _period(b.get("from"), periods, f"{here}.from")
            z = _period(b.get("to", b.get("from")), periods, f"{here}.to")
            need(a <= z, here, "'to' comes before 'from'")
            need(b.get("tone", "info") in TONES, here, f"tone must be one of {', '.join(TONES)}")
    if s.get("now") is not None:
        _period(s["now"], periods, f"{where}.now")


def _tracks(bars: list, periods: list) -> list[tuple[dict, int, int, int]]:
    """(bar, first, last, track): bars that overlap in time go on separate tracks."""
    ends, out = [], []
    for b in sorted(bars, key=lambda b: _period(b["from"], periods, "")):
        a, z = _period(b["from"], periods, ""), _period(b.get("to", b["from"]), periods, "")
        t = next((i for i, e in enumerate(ends) if e < a), len(ends))
        ends[t:t + 1] = [z]
        out.append((b, a, z, t))
    return out


def roadmap(cv, spec, x, y, w, h):
    periods, s = [str(p) for p in spec["periods"]], scale(w, h)
    lanes = [(str(d["label"]), _tracks(d["bars"], periods)) for d in spec["lanes"]]
    counts = [1 + max(t for *_, t in bars) for _, bars in lanes]
    hi = round(12 + 5 * s)
    lw = min(0.24 * w, max(0.12 * w, max(text_width(word, hi, True) for n, _ in lanes for word in n.split()) + 0.3))
    pw, head = (w - lw) / len(periods), 0.28 + 0.22 * s
    ps = min(one_line(p, pw - 0.06, 12, hi) for p in periods)
    now = _period(spec["now"], periods, "") if spec.get("now") is not None else None
    space = gap(s) * 0.5
    most = {1: 1.5, 2: 1.3, 3: 1.1}.get(sum(counts), 0.9)  # few lanes grow, so the figure still fills its space
    track = min(most * max(s, 0.6), (h - head - space * len(lanes)) / sum(counts))
    rest = h - head - sum(counts) * track - space * len(lanes)
    space += min(0.6, max(0, rest) / len(lanes))
    if now is not None:
        cv.box(x + lw + now * pw, y, pw, head + sum(counts) * track + space * len(lanes), fill="tint_neutral", radius=R,
               name="figure now")
    for i, p in enumerate(periods):
        cv.text(x + lw + i * pw, y, pw, head, p, lo=ps, hi=ps, bold=True, align="c", anchor="m",
                color="accent" if i == now else "soft")
    bar_h, top = min(track * 0.84, (0.8 if sum(counts) < 4 else 0.62) * max(s, 0.6)), y + head
    def wide(a, z):
        return (z - a + 1) * pw - 0.08
    every = [(b, a, z) for _, bars in lanes for b, a, z, _ in bars]
    size = min(fit_size(b["text"], wide(a, z) - 0.16, bar_h, 12, hi, True)[0] for b, a, z in every)
    ls = min(fit_size(n, lw - 0.2, track * c, 12, hi, True)[0] for (n, _), c in zip(lanes, counts))
    for (name, bars), c in zip(lanes, counts):
        lane_h = track * c + space
        cv.line(x, top, x + w, top, "line", 1.0)
        cv.text(x, top + space / 2, lw - 0.15, track * c, name, lo=ls, hi=ls, bold=True, anchor="m")
        for b, a, z, t in bars:
            fill, ink = TONES[b.get("tone") or "info"]
            by = top + space / 2 + t * track + (track - bar_h) / 2
            cv.box(x + lw + a * pw + 0.04, by, wide(a, z), bar_h, fill=fill, radius=min(R, bar_h / 2),
                   name="figure bar")
            cv.text(x + lw + a * pw + 0.12, by, wide(a, z) - 0.16, bar_h, b["text"], lo=size, hi=size, color=ink,
                    bold=True, anchor="m")
        top += lane_h
    cv.line(x, top, x + w, top, "line", 1.0)


# ---------- matrix ----------

def _check_matrix(s, where):
    need_text(s, "x", where)
    need_text(s, "y", where)
    if s.get("quadrants") is not None:
        q = need_list(s, "quadrants", where, 4, 4)
        need(all(isinstance(t, str) for t in q), where, "quadrants must be four texts: top left, top right, "
             "bottom left, bottom right")
    for i, it in enumerate(need_list(s, "items", where, 2, 12)):
        at = f"{where} items[{i}]"
        need_text(need_dict(it, at), "label", at)
        for k in ("x", "y"):
            v = it.get(k)
            need(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 100, at,
                 f"'{k}' must be a number from 0 (low) to 100 (high)")


def matrix(cv, spec, x, y, w, h):
    s, items = scale(w, h), spec["items"]
    axis = 0.22 + 0.1 * s
    gx, gy, gw, gh = x, y + axis, w, h - 2 * axis
    qw, qh, g = (gw - 0.08) / 2, (gh - 0.08) / 2, 0.08
    quads = [str(q) for q in spec.get("quadrants") or ["", "", "", ""]]
    qs = round(12 + 3 * s)
    hot = next((i for i in items if i.get("highlight")), {"x": 100, "y": 100})
    star = (0 if hot["y"] >= 50 else 2) + (hot["x"] >= 50)  # the quadrant to look at
    for i, q in enumerate(quads):
        qx, qy = gx + (i % 2) * (qw + g), gy + (i // 2) * (qh + g)
        best = i == star
        cv.box(qx, qy, qw, qh, fill="tint_accent" if best else "card", line=None if best else "line", radius=R,
               name="figure card")
        if q:  # in the outer corner, where fewest points sit
            cv.text(qx + 0.15, qy + 0.1 if i < 2 else qy + qh - 0.1 - qs * 1.3 / 72, qw - 0.3, qs * 1.3 / 72, q, lo=12,
                    hi=qs, bold=True, color="accent" if best else "muted", align="r" if i % 2 else "l")
    cv.text(x, y, w, axis, f"{spec['y']} ↑", lo=12, hi=qs, color="soft", bold=True, anchor="t")
    cv.text(x, y + h - axis, w, axis, f"{spec['x']} →", lo=12, hi=qs, color="soft", bold=True, align="r", anchor="b")
    d, size = 0.13 + 0.11 * s, round(12 + 2 * s)
    th, taken = size * 1.25 / 72, []
    lane = qs * 1.3 / 72 + 0.14 if any(quads) else 0.04
    spots = []
    for it in sorted(items, key=lambda it: -it["y"]):
        cx = gx + d + (gw - 2 * d) * it["x"] / 100
        cy = gy + lane + d / 2 + (gh - 2 * lane - d) * (1 - it["y"] / 100)
        spots.append((it, cx, cy))
        taken.append((cx - d / 2, cy - d / 2, d, d))
    for it, cx, cy in spots:
        strong = bool(it.get("highlight"))
        tw = min(0.42 * gw, text_width(it["label"], size, strong) + 0.06)
        right, left = cx + d / 2 + 0.06, cx - d / 2 - 0.06 - tw
        tries = [(a, cy - th / 2 + dy) for dy in (0, -th * 0.7, th * 0.7, -th * 1.3, th * 1.3) for a in (right, left)]
        tries = [(a, b) for a, b in tries if a >= gx and a + tw <= gx + gw and b >= gy and b + th <= gy + gh]
        def clash(p):
            return sum(p[0] < a + c and a < p[0] + tw and p[1] < b + e and b < p[1] + th for a, b, c, e in taken)
        lx, ly = min(tries, key=clash) if tries else (max(gx, left), cy - th / 2)
        taken.append((lx, ly, tw, th))
        cv.box(cx - d / 2, cy - d / 2, d, d, fill="accent" if strong else "accent2", shape="ellipse", name="figure point")
        cv.text(lx, ly, tw, th, it["label"], lo=12, hi=size, bold=strong, anchor="m", align="l" if lx > cx else "r")


KINDS = {"roadmap": roadmap, "matrix": matrix}
CHECKS = {"roadmap": _check_roadmap, "matrix": _check_matrix}
