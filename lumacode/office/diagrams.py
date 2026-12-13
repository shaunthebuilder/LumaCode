"""Structure figures: layers, pipeline, swimlane and donut. figures.py adds KINDS and CHECKS to its own."""
from __future__ import annotations

from lumacode.office import theme as themes
from lumacode.office.canvas import fit_size, text_width
from lumacode.office.figures import (R, _is_num, card, draw_stack, fit_stacks, gap, need, need_dict, need_list,
                                     need_text, number, row, scale, stack_h)

TONES = ("info", "accent", "positive", "negative", "gold", "neutral")
HOLE = 0.62


# ---------- checking the spec ----------
def _check_layers(s, where):
    for i, la in enumerate(need_list(s, "layers", where, 2, 6)):
        at = f"{where}.layers[{i}]"
        need_text(need_dict(la, at), "label", at)
        for j, it in enumerate(need_list(la, "items", at, 1, 6)):
            spot = f"{at}.items[{j}]"
            need_text(_item(it, "label", spot), "label", spot)
            need_text(_item(it, "label", spot), "icon", spot, True)
    need_text(s, "side", where, True)


def _check_pipeline(s, where):
    for i, st in enumerate(need_list(s, "stages", where, 2, 6)):
        at = f"{where}.stages[{i}]"
        need_text(need_dict(st, at), "label", at)
        for j, it in enumerate(need_list(st, "items", at, 1, 5)):
            spot = f"{at}.items[{j}]"
            need_text(need_dict(it, spot), "label", spot)
            for k in ("text", "icon"):
                need_text(it, k, spot, True)


def _check_swimlane(s, where):
    stages = need_list(s, "stages", where, 2, 6)
    for i, name in enumerate(stages):
        need_text({"name": name}, "name", f"{where}.stages[{i}]")
    for i, lane in enumerate(need_list(s, "lanes", where, 2, 6)):
        at = f"{where}.lanes[{i}]"
        need_text(need_dict(lane, at), "label", at)
        cells = lane.get("cells")
        need(isinstance(cells, list) and len(cells) == len(stages), at,
             f"cells must be a list of {len(stages)}, one per stage (null for an empty one)")
        for j, c in enumerate(cells):
            if c is not None:
                spot = f"{at}.cells[{j}]"
                need_text(_item(c, "text", spot), "text", spot)
                need(_item(c, "text", spot).get("tone") in (None, *TONES), spot, f"tone must be one of {', '.join(TONES)}")


def _check_donut(s, where):
    parts = need_list(s, "parts", where, 2, 6)
    for i, p in enumerate(parts):
        at = f"{where}.parts[{i}]"
        need_text(need_dict(p, at), "label", at)
        need(_is_num(p.get("value")), at, "value must be a number, 0 or more")
    need(sum(p["value"] for p in parts) > 0, where, "parts need at least one value above 0")
    for k in ("center", "center_label"):
        need_text(s, k, where, True)


# ---------- layout helpers ----------
def _item(v, key: str, where: str = "") -> dict:
    """Plain words stand for {key: words}."""
    return need_dict(v if isinstance(v, dict) else {key: v}, where)


def _on(cv, fill: str) -> str:
    """The text role that reads best on a fill."""
    return max(("on_dark", "ink"), key=lambda c: themes.contrast(cv.hex(c), cv.hex(fill)))


def _shared(texts, w, h, hi, bold=False) -> tuple[int, float, bool]:
    """(size, tallest, fits): one size for all the texts, and the height the longest needs, h at most."""
    fits = [fit_size(str(t), w, h, 12, round(hi), bold) for t in texts]
    size = min(f[0] for f in fits)
    return size, min(h, max(fit_size(str(t), w, 99, size, size, bold)[1] for t in texts)), all(f[2] for f in fits)


def _col_w(w, share, most, texts, pad) -> float:
    """share of w, or up to most of it when a long word needs that to stay whole at 12 pt."""
    longest = max(text_width(word, 12, True) for t in texts for word in str(t).split())
    return max(share * w, min(most * w, longest + pad))


def _roomiest(tries: list) -> tuple:
    """tries are (fits, size, ...), widest gaps first: the first that fits with text about as large as any."""
    best = max(t[:2] for t in tries)
    return next(t for t in tries if t[0] == best[0] and t[1] >= best[1] - 1)


# ---------- figures ----------
def layers(cv, spec, x, y, w, h):
    bands, s, side = spec["layers"], scale(w, h), spec.get("side")
    n, labels = len(bands), [b["label"] for b in bands]
    rows = [[_item(it, "label") for it in b["items"]] for b in bands]
    sw = _col_w(w, 0.13, 0.2, [side], 0.2) if side is not None else 0
    tp = 0.06 + 0.1 * s  # room beside a label
    lw = _col_w(w, 0.17, 0.24, labels, 2 * tp + 0.02)

    def attempt(g, icons):
        bw = w - (sw + g if sw else 0)
        bh, p = min(0.5 + 1.1 * s, (h - g * (n - 1)) / n), min(0.06 + 0.08 * s, g)
        ch, inner = bh - 2 * p, bw - lw - 2 * p
        isz = min(0.2 + 0.22 * s, 0.6 * ch)
        widths = [(inner - p * (len(r) - 1)) / len(r) for r in rows]
        fits = [_shared([it["label"]], cw - 0.1 - (isz + 0.08 if icons and it.get("icon") else 0), ch, 12 + 8 * s)
                for r, cw in zip(rows, widths) for it in r]
        return all(f[2] for f in fits), min(f[0] for f in fits), g, bw, bh, p, ch, isz, widths, icons

    gaps = [gap(s) * k for k in (0.6, 0.4)] + [0.05]
    t = _roomiest([attempt(g, True) for g in gaps])
    t = t if t[0] else _roomiest([attempt(g, False) for g in gaps])  # words matter more than icons
    _, size, g, bw, bh, p, ch, isz, widths, icons = t
    lsize = _shared(labels, lw - 2 * tp, bh - 0.04, 12 + 9 * s, True)[0]
    total = n * bh + g * (n - 1)
    top = y + (h - total) / 2
    for i, (r, cw) in enumerate(zip(rows, widths)):
        by, fill = top + i * (bh + g), f"cat:{i}"
        card(cv, x, by, bw, bh)
        cv.box(x, by, lw, bh, fill=fill, radius=R, name="figure layer")
        cv.text(x + tp, by + 0.02, lw - 2 * tp, bh - 0.04, str(labels[i]), lo=lsize, hi=lsize, color=_on(cv, fill),
                bold=True, anchor="m")
        for j, it in enumerate(r):
            cx, text = x + lw + p + j * (cw + p), str(it["label"])
            cv.box(cx, by + p, cw, ch, fill=f"cat_tint:{i}", radius=R, name="figure chip")
            lead = isz + 0.08 if icons and it.get("icon") else 0
            tw = min(cw - 0.1 - lead, text_width(text, size) + 0.04) if lead else cw - 0.1
            tx = cx + (cw - lead - tw) / 2
            if lead:
                cv.icon(it["icon"], tx, by + p + (ch - isz) / 2, isz)
            cv.text(tx + lead, by + p, tw, ch, text, lo=size, hi=size, align="l" if lead else "c", anchor="m")
    if sw:
        cv.box(x + w - sw, top, sw, total, fill="dark", radius=R, name="figure side")
        cv.text(x + w - sw + 0.08, top + 0.08, sw - 0.16, total - 0.16, str(side), hi=round(12 + 8 * s),
                color="on_dark", bold=True, align="c", anchor="m")


def pipeline(cv, spec, x, y, w, h):
    stages, s = spec["stages"], scale(w, h)
    n, most, cg = len(stages), max(len(st["items"]) for st in stages), 2 * gap(s)
    cw = (w - cg * (n - 1)) / n
    labels, items = [st["label"] for st in stages], [it for st in stages for it in st["items"]]
    hsize, hh, _ = _shared(labels, cw, 0.22 * h, 12 + 10 * s, True)
    under = hh + 0.04 + 0.05  # the header and its rule
    texts, drawn = any(it.get("text") for it in items), any(it.get("icon") for it in items)
    space, isz = 0.06 * s, 0.22 + 0.28 * s

    def attempt(g, p, icons):
        lead, room = isz + 0.06 + 0.06 * s if icons else 0, h - under - g
        ch = min((0.5 if texts else 0.2) + (0.8 if texts else 0.6) * s, (room - g * (most - 1)) / most)
        cols = [[row(it["label"], 12 + 6 * s, bold=True), row(it.get("text"), 12 + 3 * s, "muted")] for it in items]
        sizes, hs, ok = fit_stacks(cols, cw - 2 * p - lead, ch - 2 * min(p, 0.1), space)
        return ok, sizes[0], g, p, lead, ch, iter(cols), sizes, hs

    pads = [(0.6 * gap(s), 0.06 + 0.1 * s), (0.4 * gap(s), 0.06 + 0.04 * s), (0.05, 0.05)]
    t = _roomiest([attempt(*q, drawn) for q in pads])
    t = t if t[0] or not drawn else _roomiest([attempt(*q, False) for q in pads])
    _, _, g, p, lead, ch, cols, sizes, hs = t
    total = under + most * (ch + g)
    top = y + ((h - total) / 2 if h - total > 0.15 * h else 0)
    for i, st in enumerate(stages):
        cx = x + i * (cw + cg)
        cv.text(cx, top, cw, hh, str(st["label"]), lo=hsize, hi=hsize, bold=True, anchor="b")
        cv.box(cx, top + hh + 0.04, cw, 0.05, fill=f"cat:{i}", name="figure rule")
        if i:
            cv.line(cx - 0.85 * cg, top + hh / 2, cx - 0.15 * cg, top + hh / 2, "accent", 1 + s, arrow=True)
        for j, it in enumerate(st["items"]):
            ky, col = top + under + g + j * (ch + g), next(cols)
            card(cv, cx, ky, cw, ch)
            own = stack_h([r if c else 0 for r, c in zip(hs, col)], space)
            on = lead if any(z.get("icon") for z in st["items"]) else 0  # one column lines up with itself
            if lead and it.get("icon"):
                cv.icon(it["icon"], cx + p, ky + (ch - isz) / 2, isz)
            inset = min(p, 0.1)
            draw_stack(cv, col, sizes, hs, cx + p + on, ky + max(inset, (ch - own) / 2), cw - 2 * p - on,
                       ky + ch - inset, space)


def swimlane(cv, spec, x, y, w, h):
    stages, lanes, s = spec["stages"], spec["lanes"], scale(w, h)
    n, m, labels = len(stages), len(lanes), [la["label"] for la in lanes]
    tp, inset = 0.06 + 0.1 * s, 0.06 + 0.06 * s if s > 0.6 else 0.08
    lw = _col_w(w, 0.17, 0.24, labels, 2 * tp + 0.02)
    cw = (w - lw) / n
    hsize, hh, _ = _shared(stages, cw - 0.1, 0.18 * h, 12 + 5 * s, True)
    hh += 0.04 + 0.06 * s
    rh = min(0.55 + 0.75 * s, (h - hh) / m)
    top = y + (h - hh - m * rh) / 2
    grid, tall = top + hh, m * rh
    cells = [[None if c is None else _item(c, "text") for c in la["cells"]] for la in lanes]
    words = [c["text"] for r in cells for c in r if c]
    size = _shared(words, cw - 2 * inset - 0.08, rh - 2 * inset, 12 + 6 * s)[0] if words else 12
    lsize = _shared(labels, lw - 2 * tp, rh - 0.06, 12 + 6 * s, True)[0]
    card(cv, x, grid, w, tall, line=None)
    cv.box(x, grid, lw, tall, fill="panel", radius=R, name="figure lanes")
    cv.box(x + R, grid, lw - R, tall, fill="panel", name="figure lanes")  # squares the inner corners
    for j, name in enumerate(stages):
        cx = x + lw + j * cw
        cv.text(cx + 0.05, top, cw - 0.1, hh, str(name), lo=hsize, hi=hsize, color="muted", bold=True, align="c",
                anchor="m")
        cv.line(cx, grid, cx, grid + tall, "line", 0.75)
    for i, r in enumerate(cells):
        ry = grid + i * rh
        if i:
            cv.line(x, ry, x + w, ry, "line", 0.75)
        cv.text(x + tp, ry + 0.03, lw - 2 * tp, rh - 0.06, str(labels[i]), lo=lsize, hi=lsize, bold=True, anchor="m")
        for j, c in enumerate(r):
            if not c:
                continue
            tone, cx = c.get("tone") or "info", x + lw + j * cw + inset
            cv.box(cx, ry + inset, cw - 2 * inset, rh - 2 * inset, fill=f"tint_{tone}", radius=R, name="figure cell")
            cv.text(cx + 0.04, ry + inset, cw - 2 * inset - 0.08, rh - 2 * inset, str(c["text"]), lo=size, hi=size,
                    color="soft" if tone == "neutral" else tone, align="c", anchor="m")
    card(cv, x, grid, w, tall, fill=None)


def donut(cv, spec, x, y, w, h):
    parts, s = spec["parts"], scale(w, h)
    n, d, g = len(parts), min(h, 0.42 * w), 0.25 + 0.45 * s
    total = sum(p["value"] for p in parts)
    labels, vals = [str(p["label"]) for p in parts], [number(p["value"]) for p in parts]
    shares = [] if abs(total - 100) < 0.01 else [f"{100 * p['value'] / total:.0f}%" for p in parts]
    rh, most = min(h / n, 0.3 + 0.5 * s), min(5.0, w - d - g)

    def widths(z):
        vw = max(text_width(v, z, True) for v in vals) + 0.06
        return z / 72, vw, max(text_width(v, z) for v in shares) + 0.2 if shares else 0  # square, value, share

    def legend(z):
        sq, vw, pw = widths(z)
        return sq + 0.12 + max(text_width(t, z) for t in labels) + 0.25 + vw + pw
    size = next((z for z in range(round(12 + 10 * s), 12, -1) if legend(z) <= most and z * 1.5 / 72 <= rh), 12)
    sq, vw, pw = widths(size)
    lw = min(most, max(legend(size), 0.36 * w))
    rx = x + (w - d - g - lw) / 2
    cv.ring(rx, y + (h - d) / 2, d, [(p["value"], f"cat:{i}") for i, p in enumerate(parts)], hole=HOLE)
    col = [row(spec.get("center"), 16 + 34 * s, font="num", bold=True), row(spec.get("center_label"), 12 + 5 * s, "muted")]
    if any(col):
        iw, ih = 0.76 * HOLE * d, 0.6 * HOLE * d  # the box whose corners still touch the hole
        sizes, hs, _ = fit_stacks([col], iw, ih, 0.02)
        ty = y + h / 2 - min(ih, stack_h(hs, 0.02)) / 2
        draw_stack(cv, col, sizes, hs, rx + (d - iw) / 2, ty, iw, y + (h + ih) / 2, 0.02, align="c")
    lx, top = rx + d + g, y + (h - n * rh) / 2
    for i, (label, v) in enumerate(zip(labels, vals)):
        ry, right = top + i * rh, lx + lw - pw
        if i:
            cv.line(lx, ry, lx + lw, ry, "line", 0.75)
        cv.box(lx, ry + (rh - sq) / 2, sq, sq, fill=f"cat:{i}", radius=0.03, name="figure key")
        cv.text(lx + sq + 0.12, ry, right - vw - 0.08 - lx - sq - 0.12, rh, label, lo=size, hi=size, anchor="m")
        cv.text(right - vw, ry, vw, rh, v, lo=size, hi=size, bold=True, align="r", anchor="m")
        if shares:
            cv.text(right + 0.1, ry, pw - 0.1, rh, shares[i], lo=size, hi=size, color="muted", align="r", anchor="m")


KINDS = {"layers": layers, "pipeline": pipeline, "swimlane": swimlane, "donut": donut}
CHECKS = {"layers": _check_layers, "pipeline": _check_pipeline, "swimlane": _check_swimlane, "donut": _check_donut}
