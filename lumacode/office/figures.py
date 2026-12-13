"""Infographic figures drawn from a short JSON spec. The spec holds content only; layout and colour are decided here.

draw(cv, spec, x, y, w, h) works on either canvas. To add a kind, put its function in KINDS and its check in CHECKS."""
from __future__ import annotations

from lumacode.office import theme as themes
from lumacode.office.canvas import HtmlCanvas, fit_size, text_width

R = 0.08  # card corner, inches
STATES = ("done", "active", "todo")


# ---------- checking the spec ----------
def need(cond, where: str, msg: str) -> None:
    if not cond:
        raise ValueError(f"{where}: {msg}")


def need_text(d: dict, key: str, where: str, optional: bool = False) -> None:
    """d[key] is words (or a plain number); fails by naming the field."""
    v = d.get(key)
    if v is None and optional:
        return
    need(isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip(), where,
         f"{key} must be non-empty text")


def need_list(d: dict, key: str, where: str, lo: int, hi: int) -> list:
    v = d.get(key, [] if lo == 0 else None)
    need(isinstance(v, list) and lo <= len(v) <= hi, where, f"{key} must be a list of {lo} to {hi}")
    return v


def need_dict(v, where: str) -> dict:
    need(isinstance(v, dict), where, "must be an object")
    return v


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < float("inf")


def _check_flow(s, where):
    for i, st in enumerate(need_list(s, "steps", where, 3, 6)):
        at = f"{where}.steps[{i}]"
        need_text(need_dict(st, at), "label", at)
        for k in ("text", "icon"):
            need_text(st, k, at, True)
        need(st.get("state") in (None, *STATES), at, f"state must be one of {', '.join(STATES)}")


def _check_hero(s, where):
    need_text(s, "value", where)
    need_text(s, "label", where)
    need_text(s, "text", where, True)
    for i, st in enumerate(need_list(s, "stats", where, 0, 4)):
        at = f"{where}.stats[{i}]"
        need_text(need_dict(st, at), "value", at)
        need_text(st, "label", at)
        for k in ("icon", "delta"):
            need_text(st, k, at, True)
        need(st.get("good") in (None, True, False), at, "good must be true or false")


def _check_before_after(s, where):
    for side in ("before", "after"):
        at = f"{where}.{side}"
        need_text(need_dict(s.get(side), at), "value", at)
        need_text(s[side], "label", at)
        need_text(s[side], "text", at, True)
    need_text(s, "change", where, True)


def _check_bars(s, where):
    for i, it in enumerate(need_list(s, "items", where, 2, 8)):
        at = f"{where}.items[{i}]"
        need_text(need_dict(it, at), "label", at)
        need(_is_num(it.get("value")), at, "value must be a number, 0 or more")
        need_text(it, "text", at, True)
        need(it.get("target") is None or _is_num(it["target"]), at, "target must be a number, 0 or more")
    need(s.get("max") is None or _is_num(s["max"]) and s["max"] > 0, where, "max must be a number above 0")
    need_text(s, "unit", where, True)


# ---------- layout helpers ----------
def scale(w: float, h: float) -> float:
    """1.0 for a slide-sized box (12.1 x 4.9 in), about 0.52 for a Word column."""
    return max(0.5, min(1.1, (w / 12.1 + h / 4.9) / 2))


def gap(s: float) -> float:
    return 0.3 if s >= 0.85 else 0.2 if s >= 0.65 else 0.1


def card(cv, x, y, w, h, fill="card", line="line", weight=0.75) -> None:
    cv.box(x, y, w, h, fill=fill, line=line, radius=R, weight=weight, name="figure card")


def row(text, size, color="ink", font="body", bold=False, inset=0.0):
    """One line of a stack. font "num" is kept on a single line; inset leaves room on the right, for an icon."""
    return None if text is None else dict(text=str(text), size=size, color=color, font=font, bold=bold, inset=inset)


def one_line(text: str, w: float, lo: int, hi: int, bold: bool = True) -> int:
    """Largest size in lo..hi that keeps text on one line of width w; lo when none does."""
    return next((z for z in range(hi, lo, -1) if text_width(text, z, bold) <= w), lo)


def fit_stacks(cols: list, w: float, h: float, space: float) -> tuple[list, list, bool]:
    """(sizes, heights, fits) per row, shared by every column so that neighbouring cards line up."""
    depth = range(len(cols[0]))
    for c in [c for col in cols for c in col if c and c["font"] == "num"]:  # a wide number must not shrink the words
        c["size"] = one_line(c["text"], w - c["inset"], 12, round(c["size"]), c["bold"])
    for j in depth:
        small = min([c[j]["size"] for c in cols if c[j]], default=0)
        for c in [c[j] for c in cols if c[j]]:
            c["size"] = small
    for k in range(100, 9, -3):  # numbers shrink more slowly than words
        sizes, heights, ok = [], [], True
        for j in depth:
            cells = [c[j] for c in cols if c[j]]
            pt = max([12] + [round(c["size"] * (k / 100) ** (0.5 if c["font"] == "num" else 1)) for c in cells])
            fits = [fit_size(c["text"], w - c["inset"], 99, pt, pt, c["bold"]) for c in cells]
            ok &= all(f[2] and (c["font"] != "num" or f[1] < pt * 1.9 / 72) for f, c in zip(fits, cells))
            sizes.append(pt)
            heights.append(max((f[1] for f in fits), default=0))
        if ok := ok and stack_h(heights, space) <= h:
            break
    return sizes, heights, ok


def stack_h(heights: list, space: float) -> float:
    used = [v for v in heights if v]
    return sum(used) + space * max(0, len(used) - 1)


def draw_stack(cv, col: list, sizes: list, heights: list, x, y, w, bottom, space, align="l") -> None:
    """Draw one column from y down. Rows that would pass bottom are squeezed, which makes the canvas warn."""
    for cell, size, rh in zip(col, sizes, heights):
        if not rh:
            continue
        rh = max(0.02, min(rh, bottom - y))
        if cell:
            cv.text(x, min(y, bottom - rh), w - cell["inset"], rh, cell["text"], lo=size, hi=size, color=cell["color"],
                    font=cell["font"], bold=cell["bold"], align=align)
        y += rh + space


# ---------- figures ----------
def flow(cv, spec, x, y, w, h):
    steps, s = spec["steps"], scale(w, h)
    n, g, pad = len(steps), gap(s), 0.08 + 0.12 * s
    look = {None: ("accent", "on_dark"), "done": ("tint_accent", "accent"), "active": ("accent", "on_dark"),
            "todo": ("tint_neutral", "soft")}
    if any(st.get("state") for st in steps):
        look[None] = look["todo"]
    icons, texts = any(st.get("icon") for st in steps), any(st.get("text") for st in steps)

    def chevrons(ch):
        tip = 0.3 * ch
        pitch = (w - tip + 0.06) / n
        return tip, pitch, pitch + tip - 0.06

    def label_size(ch):
        tip, _, cw = chevrons(ch)
        fits = [fit_size(str(st["label"]), cw - 2 * tip, ch - 0.08, 12, round(12 + 12 * s), True) for st in steps]
        return min(f[0] for f in fits), all(f[2] for f in fits)

    ch = max(0.6, min(1.05, 0.22 * h))
    size, inside = label_size(ch)  # labels sit in the chevrons, or move to the cards when space is tight
    cards = icons and inside or texts or not inside
    cw2 = (w - g * (n - 1)) / n
    isz = 0.25 + 0.5 * s if icons and inside else 0
    col = [[None if inside else row(st["label"], 14 + 8 * s, bold=True), row(st.get("text"), 12 + 11 * s, "soft")]
           for st in steps]
    space = 0.1 * s + 0.03
    room = h - ch - g
    sizes, hs, ok = fit_stacks(col, cw2 - 2 * pad, room - 2 * pad - (isz + g if isz else 0), space)
    if cards and not ok and _flow_rows(cv, steps, look, x, y, w, h, s):
        return
    inner = stack_h(hs, space)
    body = inner + (isz + (g if inner else 0) if isz else 0)
    card_h = max(min(room, body + 2 * pad), 0.5 * room) if cards else 0
    most = min(1.3, h - g - card_h) if cards else min(1.7, 0.5 * h)
    while ch + 0.05 <= most and (not inside or label_size(ch + 0.05)[1]):  # spare height goes to the chevrons
        ch += 0.05
    size, (tip, pitch, cw) = label_size(ch)[0], chevrons(ch)
    top = y + max(0, h - ch - (g + card_h if cards else 0)) / 2
    for i, st in enumerate(steps):
        fill, ink = look[st.get("state")]
        cx, lead = x + i * pitch, tip if i else 0.06
        cv.box(cx, top, cw, ch, fill=fill, shape="chevron" if i else "pentagon", name="figure step")
        tx, tw = cx + lead, cw - lead - tip
        if inside:
            cv.text(tx, top + 0.04, tw, ch - 0.08, str(st["label"]), lo=size, hi=size, color=ink, bold=True, align="c",
                    anchor="m")
        elif st.get("icon"):
            z = 0.5 * ch
            cv.icon(st["icon"], tx + (tw - z) / 2, top + (ch - z) / 2, z, ink)
        else:
            cv.text(tx, top, tw, ch, str(i + 1), hi=round(14 + 12 * s), color=ink, font="num", bold=True, align="c",
                    anchor="m")
        if not cards:
            continue
        kx, ky, active = x + i * (cw2 + g), top + ch + g, st.get("state") == "active"
        card(cv, kx, ky, cw2, card_h, line="accent" if active else "line", weight=1.5 if active else 0.75)
        ty = ky + pad if texts else ky + (card_h - body) / 2
        if isz and st.get("icon"):
            cv.icon(st["icon"], kx + pad, ty, isz, "muted" if st.get("state") == "todo" else "accent")
        ty += isz + g if isz else 0
        draw_stack(cv, col[i], sizes, hs, kx + pad, ty, cw2 - 2 * pad, ky + card_h - pad, space)


def _flow_rows(cv, steps, look, x, y, w, h, s) -> bool:
    """Steps stacked as rows, for words too long for cards. False, with nothing drawn, if they don't fit."""
    n, g = len(steps), 0.06 + 0.06 * s
    rh, labels = (h - g * (n - 1)) / n, [f"{i + 1}  {st['label']}" for i, st in enumerate(steps)]
    tip, texts = 0.3 * rh, [str(st.get("text") or "") for st in steps]
    lw = min(0.4 * w, max(text_width(t, 12 + 8 * s, True) for t in labels) + tip + 0.3)
    fits = [fit_size(t, lw - tip - 0.2, rh - 0.06, 12, round(12 + 8 * s), True) for t in labels]
    isz = min(0.6 * rh, 0.6) if any(st.get("icon") for st in steps) else 0
    tx = x + lw + 0.15 + (isz + 0.15 if isz else 0)
    notes = [fit_size(t, x + w - tx - 0.1, rh - 0.06, 12, round(12 + 8 * s)) for t in texts]
    if not all(f[2] for f in fits + notes):
        return False
    size, small = min(f[0] for f in fits), min(f[0] for f in notes)
    for i, (st, label, text) in enumerate(zip(steps, labels, texts)):
        ry, (fill, ink) = y + i * (rh + g), look[st.get("state")]
        card(cv, x, ry, w, rh, line="accent" if st.get("state") == "active" else "line")
        cv.box(x, ry, lw, rh, fill=fill, shape="pentagon", name="figure step")
        cv.text(x + 0.12, ry, lw - tip - 0.12, rh, label, lo=size, hi=size, color=ink, bold=True, anchor="m")
        if st.get("icon"):
            cv.icon(st["icon"], x + lw + 0.15, ry + (rh - isz) / 2, isz)
        if text:
            cv.text(tx, ry, x + w - tx - 0.1, rh, text, lo=small, hi=small, color="soft", anchor="m")
    return True


def hero(cv, spec, x, y, w, h):
    s, stats = scale(w, h), spec.get("stats") or []
    g, pad, space = gap(s), 0.15 + 0.3 * s, 0.08 * s + 0.02
    bh = (h - g) * min(0.54, 0.34 + 0.22 * s) if stats else h
    cv.box(x, y, w, bh, fill="dark", radius=R, name="figure banner")
    value, tall = str(spec["value"]), bh - 0.24 * s - 0.1
    vsize = one_line(value, w * 0.46 - 0.05, 20, min(140, int(tall * 72 / 1.25)))
    vw = min(w * 0.46, text_width(value, vsize, True) + 0.12)
    cv.text(x + pad, y + (bh - tall) / 2, vw, tall, value, lo=vsize, hi=vsize, color="on_dark", font="num", bold=True,
            anchor="m")
    lx = x + pad + vw + pad * 0.8
    cv.box(lx, y + bh * 0.24, 0.04, bh * 0.52, fill="dark_accent", name="figure rule")
    lx += pad * 0.8
    col = [row(spec["label"], 14 + 18 * s, "dark_accent", bold=True),
           row(spec.get("text"), 12 + 12 * s, "on_dark_muted")]
    sizes, hs, _ = fit_stacks([col], x + w - pad - lx, max(bh * 0.74, bh - 0.8), space)
    top = y + max(0.12, (bh - stack_h(hs, space)) / 2)
    draw_stack(cv, col, sizes, hs, lx, top, x + w - pad - lx, y + bh - 0.12, space)
    if not stats:
        return
    n, cy, ch, p = len(stats), y + bh + g, h - bh - g, 0.08 + 0.14 * s
    cw, isz = (w - g * (n - 1)) / n, 0.22 + 0.26 * s
    tone = {True: "positive", False: "negative"}
    cols = [[row(t["value"], 20 + 28 * s, font="num", bold=True, inset=isz + 0.08 if t.get("icon") else 0),
             row(t["label"], 12 + 6 * s, "muted"),
             row(t.get("delta"), 12 + 5 * s, tone.get(t.get("good"), "soft"), bold=True)]
            for t in stats]
    sizes, hs, _ = fit_stacks(cols, cw - 2 * p, ch - 2 * min(p, 0.12), space)
    top = cy + max(min(p, 0.12), (ch - stack_h(hs, space)) / 2)
    for i, t in enumerate(stats):
        cx = x + i * (cw + g)
        card(cv, cx, cy, cw, ch)
        draw_stack(cv, cols[i], sizes, hs, cx + p, top, cw - 2 * p, cy + ch - min(p, 0.12), space)
        if t.get("icon"):
            cv.icon(t["icon"], cx + cw - p - isz, top + max(0, (hs[0] - isz) / 2), isz)


def before_after(cv, spec, x, y, w, h):
    s = scale(w, h)
    g, pad, space, change = gap(s), 0.12 + 0.25 * s, 0.12 * s + 0.02, spec.get("change")
    mid, psize = 0.4 + 0.5 * s, 12
    if change is not None:
        change = str(change)
        widest = 0.2 * w
        psize = one_line(change, widest - 0.34, 12, round(12 + 12 * s))
        mid = max(mid, min(widest, text_width(change, psize, True) + 0.34))
    bw = (w - mid - 2 * g) / 2
    sides = [(spec["before"], "tint_neutral", "soft", "soft", x),
             (spec["after"], "tint_accent", "accent", "accent", x + w - bw)]
    cols = [[row(d["label"], 12 + 12 * s, lab, bold=True), row(d["value"], 26 + 60 * s, val, "num", True),
             row(d.get("text"), 12 + 10 * s, "soft")] for d, _, lab, val, _ in sides]
    sizes, hs, _ = fit_stacks(cols, bw - 2 * pad, h - 0.24, space)
    top = y + max(0.12, (h - stack_h(hs, space)) / 2)
    for (d, fill, _, _, bx), col in zip(sides, cols):
        card(cv, bx, y, bw, h, fill=fill, line=None)
        draw_stack(cv, col, sizes, hs, bx + pad, top, bw - 2 * pad, y + h - 0.12, space)
    mx, cy = x + bw + g, y + h / 2
    if change is not None:
        ph = min(h * 0.42, fit_size(change, mid - 0.3, 99, psize, psize, True)[1] + 0.14)
        cy += ph / 2
        cv.box(mx, cy - ph - 0.16 * s - 0.08, mid, ph, fill="accent", radius=min(0.2, ph / 2), name="figure change")
        cv.text(mx + 0.14, cy - ph - 0.16 * s - 0.08, mid - 0.28, ph, change, lo=psize, hi=psize, color="on_dark",
                bold=True, align="c", anchor="m")
    cv.line(mx, cy, mx + mid, cy, "accent", 2 + 2 * s, arrow=True)


def number(v, unit="") -> str:
    """1234.5 as text with its unit: currency signs go in front, % hugs the number, words get a space."""
    t, unit = f"{v:,.2f}".rstrip("0").rstrip("."), str(unit or "").strip()
    return unit + t if unit in tuple("$€£₹¥") and unit else t + (f" {unit}" if unit[:1].isalpha() else unit)


def bars(cv, spec, x, y, w, h):
    items, s, unit = spec["items"], scale(w, h), spec.get("unit")
    n, g, targets = len(items), gap(s), any(i.get("target") is not None for i in items)
    peak = max([i["value"] for i in items] + [i.get("target") or 0 for i in items])
    top = spec.get("max") or (100 if unit == "%" and peak <= 100 else peak) or 1
    foot = 0.2 + 0.12 * s if targets else 0
    rh = (h - foot) / n
    vals = [number(i["value"], unit) for i in items]
    vsize = min(fit_size(v, w * 0.22, 0.75 * rh, 12, round(14 + 14 * s), True)[0] for v in vals)
    vw = min(w * 0.22, max(text_width(v, vsize, True) for v in vals) + 0.06)
    cols = [[row(i["label"], 12 + 8 * s, bold=True), row(i.get("text"), 12 + 6 * s, "muted")] for i in items]
    longest = max(text_width(c["text"], c["size"], c["bold"]) for col in cols for c in col if c)
    lw, space = max(0.16 * w, min(0.36 * w, longest + 0.08)), 0.02
    sizes, hs, _ = fit_stacks(cols, lw, 0.82 * rh, space)
    bx, bh = x + lw + g, max(0.12, min(0.46, 0.36 * rh))
    bw = x + w - vw - g - bx
    for i, (it, col, v) in enumerate(zip(items, cols, vals)):
        ry = y + i * rh
        if i:
            cv.line(x, ry, x + w, ry, "line", 0.75)
        own = stack_h([r if c else 0 for r, c in zip(hs, col)], space)
        draw_stack(cv, col, sizes, hs, x, ry + max(0.02, (rh - own) / 2), lw, ry + rh - 0.02, space)
        by, share = ry + (rh - bh) / 2, min(1, it["value"] / top)
        cv.box(bx, by, bw, bh, fill="tint_neutral", radius=min(R, bh / 2), name="figure track")
        if share > 0:
            fw = max(0.04, bw * share)
            cv.box(bx, by, fw, bh, fill="accent", radius=min(R, bh / 2, fw / 2), name="figure bar")
        if it.get("target") is not None:
            tx = bx + (bw - 0.03) * min(1, it["target"] / top)
            cv.box(tx, by - 0.05, 0.03, bh + 0.1, fill="ink", name="figure target")
        cv.text(x + w - vw, ry, vw, rh, v, lo=vsize, hi=vsize, font="num", bold=True, align="r", anchor="m")
    if targets:
        cv.box(bx, y + h - foot + 0.06, 0.03, foot - 0.08, fill="ink", name="figure target")
        cv.text(bx + 0.1, y + h - foot + 0.02, bw - 0.1, foot - 0.02, "Target", hi=round(12 + 3 * s), color="muted",
                anchor="m")


KINDS = {"flow": flow, "hero": hero, "before_after": before_after, "bars": bars}
CHECKS = {"flow": _check_flow, "hero": _check_hero, "before_after": _check_before_after, "bars": _check_bars}


# ---------- entry points ----------
def validate(spec, where: str = "figure") -> None:
    """ValueError naming the field when the spec cannot be drawn."""
    need_dict(spec, where)
    kind = spec.get("kind")
    need(isinstance(kind, str) and kind in KINDS, where, f"kind must be one of {', '.join(KINDS)}")
    if kind in CHECKS:
        CHECKS[kind](spec, where)


def _icons(v) -> set:
    """Every icon name anywhere in a spec."""
    if isinstance(v, dict):
        return {i for k, c in v.items() for i in ({c} if k == "icon" and isinstance(c, str) else _icons(c))}
    return {i for c in v for i in _icons(c)} if isinstance(v, list) else set()


def draw(cv, spec: dict, x: float, y: float, w: float, h: float) -> None:
    validate(spec, cv.where)
    if names := _icons(spec):
        cv.prefetch(sorted(names))
    KINDS[spec["kind"]](cv, spec, x, y, w, h)


def png(spec: dict, theme_name: str | None, path, w: float, h: float | None = None) -> list[str]:
    """Draw to a PNG and return the warnings. The background is filled, because Word shows a page dark in dark mode and
    dark labels would vanish on it. Without h, the height suits the width and row count, less any space left over."""
    validate(spec)
    if auto := h is None:
        each = 0.56 if any(i.get("text") for i in spec.get("items", [])) else 0.36
        rows = {"bars": ("items", each, 0.3), "layers": ("layers", 0.62, 0), "swimlane": ("lanes", 0.5, 0.5),
                "roadmap": ("lanes", 0.55, 0.5)}
        key, each, extra = rows.get(spec["kind"], ("", 0, 0))
        h = max(0.41 * w, each * len(spec.get(key, [])) + extra)
        if spec["kind"] == "chart" and spec.get("type") == "bar":
            h = max(h, 0.3 * len(spec["categories"]) * max(1, 0.6 * len(spec["series"])) + 0.5)
    cv = HtmlCanvas(themes.get(theme_name), w, h, bg=True)
    draw(cv, spec, 0, 0.06, w, h - 0.12)  # a sliver of background above and below
    if auto:
        cv.h = min(h, max(top + tall for _, top, _, tall in cv.marks) + 0.06)
    cv.png(path)
    return cv.warnings


from . import boards as _b, diagrams as _d, graph as _g  # noqa: E402 - they use the helpers above

for _m in (_d, _g, _b):
    KINDS.update(_m.KINDS)
    CHECKS.update(_m.CHECKS)
