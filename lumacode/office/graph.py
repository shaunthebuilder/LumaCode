"""Two figure kinds: graph (flowchart or system map, laid out automatically) and chart (column, bar, line).

Graph layout works in (u, v): u runs along the direction of flow, v across it. Import figures, not this module."""
from __future__ import annotations

import math

from lumacode.office.canvas import fit_size, text_width
from lumacode.office.figures import card, gap, need, need_dict, need_list, need_text, number, scale

NODES = ("step", "decision", "start", "end", "store")
LOOK = {"decision": ("tint_gold", "gold", 1.5), "store": ("tint_info", "info", 0.75)}
LH = 0.21    # one line of 12 pt text
LANE = 0.12  # between edges that run side by side


# ---------- graph: spec ----------
def _check_graph(s, where):
    ids = []
    for i, n in enumerate(need_list(s, "nodes", where, 2, 12)):
        at = f"{where}.nodes[{i}]"
        need_text(need_dict(n, at), "id", at)
        need_text(n, "label", at)
        need_text(n, "icon", at, True)
        need(n.get("kind") in (None, *NODES), at, f"kind must be one of {', '.join(NODES)}")
        need(n["id"] not in ids, at, f"id {n['id']!r} is used twice")
        ids.append(n["id"])
    for i, e in enumerate(need_list(s, "edges", where, 1, 20)):
        at = f"{where}.edges[{i}]"
        need_dict(e, at)
        for k in ("from", "to"):
            need_text(e, k, at)
            need(e[k] in ids, at, f"{k} must be the id of a node, not {e[k]!r}")
        need(e["from"] != e["to"], at, "to must be a different node than from")
        need_text(e, "label", at, True)
    need(s.get("dir") in (None, "right", "down"), where, "dir must be right or down")


# ---------- graph: layout ----------
def _back_edges(n: int, edges: list) -> set:
    """Edges that close a loop in a depth-first walk from the first node."""
    state, back = [0] * n, set()

    def walk(a):
        state[a] = 1
        for i, (p, q) in enumerate(edges):
            if p == a and state[q] == 1:
                back.add(i)
            elif p == a and not state[q]:
                walk(q)
        state[a] = 2
    for a in range(n):
        if not state[a]:
            walk(a)
    return back


def _layers(n: int, edges: list, back: set) -> tuple[list, dict]:
    """(layers, chains). A layer lists node numbers and, for edges passing through it, (edge, layer) slots."""
    at = [0] * n
    for _ in range(n):
        for i, (a, b) in enumerate(edges):
            if i not in back:
                at[b] = max(at[b], at[a] + 1)
    layers = [[a for a in range(n) if at[a] == k] for k in range(max(at) + 1)]
    chains, links = {}, []
    for i, (a, b) in enumerate(edges):
        if i not in back:
            through = [(i, k) for k in range(at[a] + 1, at[b])]
            for s in through:
                layers[s[1]].append(s)
            chains[i] = [a, *through, b]
            links += zip(chains[i], chains[i][1:])

    def sweep(order, near):
        for lay in order:
            pos = {s: j - (len(m) - 1) / 2 for m in layers for j, s in enumerate(m)}
            mean = {s: [pos[t] for t in near(s)] or [pos[s]] for s in lay}
            lay.sort(key=lambda s: round(sum(mean[s]) / len(mean[s]), 6))
    def before(s): return [a for a, b in links if b == s]
    def after(s): return [b for a, b in links if a == s]
    sweep(layers[1:], before)
    sweep(layers[-2::-1], after)
    sweep(layers[1:], before)
    return layers, chains


def _clash(a, b) -> int:
    """Cost of edge a turning before edge b in a gap: 1 per crossing, 100 when they would lie on each other."""
    inside = lambda v, e: min(e) < v < max(e)
    return 100 * (abs(a[1] - b[0]) < 0.04) + inside(a[1], b) + inside(b[0], a)


def _turn_order(runs: dict) -> tuple[list, int]:
    """Order of the cross positions in one gap with few crossings, and its cost."""
    def cost(o):
        return sum(_clash(runs[a], runs[b]) for i, a in enumerate(o) for b in o[i + 1:])
    best, moved = list(runs), True
    low = cost(best)
    while moved:
        moved = False
        for a in list(best):
            for j in range(len(best)):
                o = [t for t in best if t != a]
                o.insert(j, a)
                if (c := cost(o)) < low:
                    best, low, moved = o, c, True
    return best, low


def _solve(room: float, fixed: float, n: int, cap: float, low: float) -> tuple[float, float]:
    """(node size, factor for the fixed gaps) so that n nodes and their gaps fill room."""
    size = (room - fixed) / n
    if size < low:
        low = min(low, 0.72 * room / n)
        return low, min(1.0, (room - n * low) / fixed) if fixed else 1.0
    return min(cap, size), 1.0


def plan(spec: dict, w: float, h: float) -> dict:
    """Geometry in inches from the top left: nodes [(x, y, w, h)], edges [{points, back, label}]."""
    nodes, right = spec["nodes"], spec.get("dir") != "down"
    num = {d["id"]: i for i, d in enumerate(nodes)}
    edges = [(num[e["from"]], num[e["to"]]) for e in spec["edges"]]
    back = _back_edges(len(nodes), edges)
    layers, chains = _layers(len(nodes), edges, back)
    along, across = (w, h) if right else (h, w)
    words = [str(e.get("label") or "") for e in spec["edges"]]
    lw = [min(0.14 * w if right else 0.3 * w, text_width(t, 12) + 0.08) if t else 0 for t in words]
    depth = [lw[i] if right else LH * bool(t) for i, t in enumerate(words)]  # label size along u
    breadth = [LH * bool(t) if right else lw[i] for i, t in enumerate(words)]
    layer = {s: k for k, m in enumerate(layers) for s in m}

    # across: node size, space between slots, and lanes outside for return edges
    lanes = sorted(back, key=lambda i: abs(layer[edges[i][0]] - layer[edges[i][1]]))
    pitch = [max(0.15, breadth[i] + 0.06) for i in lanes]
    reserve = sum(pitch) + 0.12 if lanes else 0
    shrink = min(1.0, 0.4 * across / reserve) if reserve else 1.0
    reserve, pitch = reserve * shrink, [p * shrink for p in pitch]
    room, space, thin = across - reserve, gap(scale(w, h)) * 0.6 + 0.04, 0.1
    size_v, f = 9.0, 1.0
    for m in layers:
        k = sum(isinstance(s, int) for s in m)
        a, b = _solve(room, (len(m) - k) * thin + (len(m) - 1) * space, k, 1.25 if right else 2.6, 0.25 if right else 0.6)
        size_v, f = min(size_v, a), min(f, b)
    space, thin = space * f, thin * f

    def extent(m, sp):
        return sum(size_v if isinstance(s, int) else thin for s in m) + sp * (len(m) - 1)
    space = max(space, min([0.5] + [(room - extent(m, 0)) / (len(m) - 1) for m in layers if len(m) > 1]))
    deep = max(extent(m, space) for m in layers)
    top, mid = (across - deep - reserve) / 2, {}
    for m in layers:
        v = top + (deep - extent(m, space)) / 2
        for s in m:
            own = size_v if isinstance(s, int) else thin
            mid[s] = v + own / 2
            v += own + space

    # ports, then the order of the turns in each gap
    for inner in (1.0, 0.55):  # entries move inwards only if edges would otherwise lie on each other
        port = {}
        for a in range(len(nodes)):
            for end in (0, -1):
                mine = [i for i in chains if chains[i][end] == a]
                mine.sort(key=lambda i: (mid[chains[i][1 if end == 0 else -2]], i))
                for j, i in enumerate(mine):
                    port[i, end] = mid[a] + size_v * ((j + 0.5) / len(mine) - 0.5) * (inner if end else 1)
        runs, bad = [{} for _ in layers[1:]], 0
        for i, c in chains.items():
            vs = [port[i, 0], *(mid[s] for s in c[1:-1]), port[i, -1]]
            for k, pair in enumerate(zip(vs, vs[1:])):
                runs[layer[c[0]] + k][i] = pair
        turns = []
        for r in runs:
            order, cost = _turn_order({i: p for i, p in r.items() if abs(p[0] - p[1]) > 0.01})
            turns.append(order)
            bad += cost >= 100
        if not bad:
            break

    # along: gaps hold a label, the turns, side aisles for return edges, and the arrow
    aisles = [[] for _ in layers]
    for i in lanes:
        for end in (0, 1):
            a = edges[i][end]
            if layers[layer[a]][-1] != a:
                aisles[layer[a]].append((i, end))
    base = 0.7 if any(words) else 0.45
    stub = [max([0.12] + [depth[i] + 0.16 for i in r if chains[i][0] in layers[k]]) for k, r in enumerate(runs)]
    tail = [0.16 + LANE * len(a) for a in aisles]
    wide = [min(LANE * max(0, len(t) - 1), 0.1 * along) for t in turns]
    gaps = [max(base, s + c + t) for s, c, t in zip(stub, wide, tail[1:])]
    lead = tail[0] if aisles[0] else 0
    word = max(text_width(t, 12, d.get("kind") == "decision") for d in nodes for t in str(d["label"]).split() or [""])
    low = max(0.6, min(1.4, word + 0.28)) if right else 0.26  # the longest word stays whole, gaps give way
    size_u, f = _solve(along, sum(gaps) + lead, len(layers), 2.6 if right else 1.25, low)
    stub, tail, wide, gaps = ([t * f for t in r] for r in (stub, tail, wide, gaps))
    lead *= f
    if gaps:
        more = (along - lead - sum(gaps) - size_u * len(layers)) / len(gaps)
        gaps = [max(g, min(g + more, 1.5)) for g in gaps]
    start = [lead + (along - lead - sum(gaps) - size_u * len(layers)) / 2]
    for g in gaps:
        start.append(start[-1] + size_u + g)
    turn = {}
    for k, order in enumerate(turns):
        a, b = stub[k] + wide[k] / 2, gaps[k] - tail[k + 1] - wide[k] / 2
        c = start[k] + size_u + max(a, min(b, gaps[k] / 2))
        for j, i in enumerate(order):
            turn[i, k] = c + wide[k] * (j / (len(order) - 1) - 0.5 if len(order) > 1 else 0)

    round_end = [d.get("kind") in ("start", "end") for d in nodes]

    def dent(a, off, half):
        """How far a round end curves away from its box at off from the middle of a side of half length."""
        r = min(size_u, size_v) / 2
        o = min(r, max(0.0, abs(off) - (half - r)))
        return r - math.sqrt(r * r - o * o) if round_end[a] else 0.0

    def spot(u, v, du, dv):
        return (u, v, du, dv) if right else (v, u, dv, du)

    out = [None] * len(edges)
    for i, c in chains.items():
        k0, a, b = layer[c[0]], c[0], c[-1]
        pts = [(start[k0] + size_u - dent(a, port[i, 0] - mid[a], size_v / 2), port[i, 0])]
        v = port[i, 0]  # ends a hair off the port when a run is too short to turn, so no line slants
        for k in range(k0, k0 + len(c) - 1):
            if (i, k) in turn:
                pts += [(turn[i, k], v), (turn[i, k], runs[k][i][1])]
                v = runs[k][i][1]
        pts.append((start[layer[b]] + dent(b, v - mid[b], size_v / 2), v))
        label = None
        if words[i]:
            mine = sorted(port[j, 0] for j in chains if chains[j][0] == a)
            n, j, v = len(mine), mine.index(port[i, 0]), port[i, 0]
            if right:
                size = breadth[i]
                v -= size / 2
            else:  # labels of side-by-side exits move outwards, off their neighbour
                size = min(breadth[i], size_v if n == 1 else 0.7 * size_v if n == 2 else size_v / n)
                v += -size / 2 if n == 1 or 0 < j < n - 1 else 0.04 if j else -size - 0.04
                v = max(0, min(v, across - size))
            label = spot(start[k0] + size_u + 0.06 * f, v, depth[i] * f, size)
        out[i] = dict(points=pts, back=False, label=label)

    floor, v = top + deep + 0.1 * shrink, 0
    uses = {a: [(i, e) for i in lanes for e in (0, 1) if edges[i][e] == a] for a in range(len(nodes))}
    walls = []
    for i, p in zip(lanes, pitch):
        v, sides = floor + p / 2, []
        floor += p
        for end in (0, 1):
            a = edges[i][end]
            k, j, n = layer[a], uses[a].index((i, end)), len(uses[a])
            off = size_u * ((j + 0.5) / n - 0.5)
            u, low = start[k] + size_u / 2 + off, mid[a] + size_v / 2
            pts = [(u, low - dent(a, off, size_u / 2))]
            if (i, end) in aisles[k]:
                side = start[k] - (0.13 + LANE * aisles[k].index((i, end))) * f
                dip = low + space * (j + 1) / (n + 1)
                pts += [(u, dip), (side, dip)]
            pts.append((pts[-1][0], v))
            walls.append((pts[-1][0], i))
            sides.append(pts)
        out[i] = dict(points=sides[0] + sides[1][::-1], back=True, label=None, lane=(sides[0][-1][0], sides[1][-1][0], v))
    for i in lanes:
        if words[i]:  # on the lane, clear of other return edges that go down past it
            a, b, v = out[i].pop("lane")
            d = depth[i]
            tries = [a + (b - a) * t / 20 for t in (10, 8, 12, 6, 14, 4, 16)]
            u = next((t for t in tries if all(j == i or abs(x - t) > d / 2 + 0.03 for x, j in walls)), tries[0])
            u = max(0, min(u - d / 2, along - d))
            out[i]["label"] = spot(u, v - breadth[i] * shrink / 2, d, breadth[i] * shrink)
    for e in out:
        e["points"] = [p if right else p[::-1] for p in e["points"]]
    return dict(nodes=[spot(start[layer[a]], mid[a] - size_v / 2, size_u, size_v) for a in range(len(nodes))], edges=out)


# ---------- graph: drawing ----------
def graph(cv, spec, x, y, w, h):
    nodes, p, s = spec["nodes"], plan(spec, w, h), scale(w, h)
    for e in p["edges"]:
        pts = [(x + a, y + b) for a, b in e["points"]]
        for k, (a, b) in enumerate(zip(pts, pts[1:])):
            cv.line(*a, *b, "muted", 1.25, dash=e["back"], arrow=k == len(pts) - 2)
    for d, e in zip(spec["edges"], p["edges"]):
        if e["label"]:
            a, b, lw, lh = e["label"]
            cv.box(x + a, y + b, lw, lh, fill="bg", name="figure label")
            cv.text(x + a, y + b, lw, lh, str(d["label"]), lo=12, hi=12, color="soft", align="c", anchor="m")
    nw, nh = p["nodes"][0][2:]
    pad, ic = 0.05 + 0.05 * s, min(0.36, 0.5 * nh, 0.2 * nw)
    for icons in (True, False):  # in nodes too narrow for both, the words win
        def room(d):
            return nw - 2 * pad - (0.03 if d.get("kind", "step") == "step" else 0) - (
                ic + 0.08 if icons and d.get("icon") else 0)
        fits = [fit_size(str(d["label"]), room(d), nh - 0.06, 12, round(12 + 6 * s), d.get("kind") == "decision")
                for d in nodes]
        if all(f[2] for f in fits):
            break
    size = min(f[0] for f in fits)
    for d, (a, b, _, _) in zip(nodes, p["nodes"]):
        a, b, kind = x + a, y + b, d.get("kind") or "step"
        ink, tone = "ink", "accent"
        if kind == "step":
            card(cv, a, b, nw, nh)
            inset = min(0.08, nh / 4)
            cv.box(a, b + inset, 0.05, nh - 2 * inset, fill="accent", name="figure accent")
        elif kind in LOOK:
            fill, tone, weight = LOOK[kind]
            cv.box(a, b, nw, nh, fill=fill, line=tone, radius=min(0.08, nh / 2), weight=weight, name=f"figure {kind}")
        else:
            cv.box(a, b, nw, nh, fill="dark", radius=min(nw, nh) / 2, name=f"figure {kind}")
            ink = tone = "on_dark"
        bold, tw, text = kind == "decision", room(d), str(d["label"])
        left = a + nw - pad - tw
        if icons and d.get("icon"):
            used = tw if fit_size(text, tw, 9, size, size, bold)[1] > size * 1.9 / 72 else min(
                tw, text_width(text, size, bold) + 0.04)
            left += (tw - used) / 2
            cv.icon(d["icon"], left - ic - 0.08, b + (nh - ic) / 2, ic, tone)
            cv.text(left, b + 0.03, used, nh - 0.06, text, lo=size, hi=size, color=ink, bold=bold, anchor="m")
        else:
            cv.text(left, b + 0.03, tw, nh - 0.06, text, lo=size, hi=size, color=ink, bold=bold, align="c", anchor="m")


# ---------- chart ----------
def _check_chart(s, where):
    need(s.get("type") in ("column", "bar", "line"), where, "type must be column, bar or line")
    cats = need_list(s, "categories", where, 2, 12)
    for i, c in enumerate(cats):
        need_text({"name": c}, "name", f"{where}.categories[{i}]")
    for i, r in enumerate(need_list(s, "series", where, 1, 4)):
        at = f"{where}.series[{i}]"
        need_text(need_dict(r, at), "name", at)
        vals = need_list(r, "values", at, len(cats), len(cats))
        need(all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in vals), at,
             "values must all be numbers")
    need_text(s, "unit", where, True)
    need(s.get("highlight") is None or s["highlight"] in cats, where, "highlight must be one of the categories")


def _num(v, unit) -> str:
    return ("-" if v < 0 else "") + number(abs(v), unit)


def _ticks(lo: float, hi: float) -> list:
    """Round steps that cover lo..hi in at most four intervals, zero among them."""
    raw = (hi - lo) / 4
    ten = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10, 20):
        step = m * ten
        a, b = math.floor(lo / step + 1e-9), math.ceil(hi / step - 1e-9)
        if b - a <= 4:
            break
    return [round(i * step, 10) for i in range(a, b + 1)]


def chart(cv, spec, x, y, w, h):
    kind, cats, series, unit = spec["type"], [str(c) for c in spec["categories"]], spec["series"], spec.get("unit")
    if unit and len(unit) > 8:   # a phrase is said once, above the chart, not beside every number
        cv.text(x, y, w, 0.32, unit[:1].upper() + unit[1:], lo=13, hi=13, color="soft", anchor="m")
        y, h, unit = y + 0.4, h - 0.4, None
    s, n, m = scale(w, h), len(cats), len(series)
    hi_pt, flat = round(12 + 3 * s), kind == "bar"
    vals = [v for r in series for v in r["values"]]
    lo, hi = min(0, *vals), max(0, *vals)
    if lo == hi:
        hi = 1
    if m > 1:  # legend
        lh, each = 0.22 + 0.08 * s, (w - 0.2 * (m - 1)) / m
        names = [str(r["name"]) for r in series]
        size = min(fit_size(t, each - 0.22, lh, 12, hi_pt)[0] for t in names)
        at = x
        for i, t in enumerate(names):
            tw = min(each - 0.22, text_width(t, size) + 0.06)
            cv.box(at, y + lh / 2 - 0.07, 0.14, 0.14, fill=f"cat:{i}", name="figure legend")
            cv.text(at + 0.22, y, tw, lh, t, lo=size, hi=size, color="soft", anchor="m")
            at += tw + 0.42
        y, h = y + lh + 0.08, h - lh - 0.08

    def tone(i, j):
        if m > 1:
            return f"cat:{i}"
        return "accent" if spec.get("highlight") in (None, spec["categories"][j]) else "cat_tint:0"

    ends = [_num(v, unit) for v in vals]
    line_h = (h - 0.3) / n * 0.8 / m
    show = kind != "line" and n * m <= 8 and (not flat or line_h >= LH - 0.02)
    vsize = min(fit_size(t, (0.2 * w if flat else w / n * 0.9 / m), line_h if flat else 0.4, 12,
                         hi_pt, True)[0] for t in ends)
    if kind == "column" and show and max(text_width(t, vsize, True) for t in ends) > w / n * 0.98 / m:
        show = False  # values too wide for their bars: read them off the gridlines
    vw, vh = max(text_width(t, vsize, True) for t in ends) + 0.06, vsize * 1.3 / 72
    ticks = [] if show else _ticks(lo, hi)
    if ticks:
        lo, hi = ticks[0], ticks[-1]
    marks = [_num(t, unit) for t in ticks]
    mw = max((text_width(t, 12) + 0.1 for t in marks), default=0)

    if flat:
        lw = max(0.1 * w, min(0.32 * w, max(text_width(c, hi_pt) for c in cats) + 0.06))
        px, py, ph = x + lw + 0.12, y, h - (LH + 0.06 if ticks else 0)
        room = [vw + 0.06 if show and lo < 0 else 0, vw + 0.06 if show and hi > 0 else mw / 2]
        px, pw = px + room[0], x + w - px - sum(room)
        csize = min(fit_size(c, lw, ph / n, 12, hi_pt)[0] for c in cats)
    else:
        left = mw + 0.08 if ticks else 0
        right = vw + 0.1 if kind == "line" else 0
        px, pw = x + left, w - left - right
        cw = pw / n
        fits = [fit_size(c, cw - 0.06, 0.45, 12, hi_pt) for c in cats]
        csize = min(f[0] for f in fits)
        ch = min(0.3 * h, max(fit_size(c, cw - 0.06, 9, csize, csize)[1] for c in cats) + 0.02)
        above = vh + 0.04 if show and hi > 0 else LH / 2
        below = vh + 0.04 if show and lo < 0 else 0
        py, ph = y + above, h - above - below - ch - 0.08

    def place(v):
        share = (v - lo) / (hi - lo)
        return px + pw * share if flat else py + ph * (1 - share)
    for t, label in zip(ticks, marks):
        p = place(t)
        if flat:
            cv.line(p, py, p, py + ph, "line", 0.75)
            cv.text(p - mw / 2, py + ph + 0.05, mw, LH, label, lo=12, hi=12, color="muted", align="c")
        else:
            cv.line(px, p, px + pw, p, "line", 0.75)
            cv.text(x, p - LH / 2, mw, LH, label, lo=12, hi=12, color="muted", align="r", anchor="m")
    cell = (ph if flat else pw) / n
    thick = min(cell * (0.62 if m == 1 else 0.78) / m, 0.5 if flat else 1.1)
    zero = place(0)
    for j, c in enumerate(cats):
        if flat:
            cv.text(x, py + j * cell, lw, cell, c, lo=csize, hi=csize, color="soft", align="r", anchor="m")
        else:
            cv.text(px + j * cell + 0.03, y + h - ch, cell - 0.06, ch, c, lo=csize, hi=csize, color="soft", align="c")
        for i, r in enumerate(series if kind != "line" else []):
            v = r["values"][j]
            at = (py if flat else px) + (j + 0.5) * cell + (i - m / 2) * thick
            a, b, bar = min(zero, place(v)), abs(place(v) - zero), thick * (0.92 if m > 1 else 1)
            if b > 0.005:
                cv.box(*((a, at, b, bar) if flat else (at, a, bar, b)), fill=tone(i, j), name="figure bar")
            if show and flat:
                cv.text(a + b + 0.06 if v >= 0 else a - 0.06 - vw, at + (bar - vh) / 2, vw, vh, _num(v, unit), lo=vsize,
                        hi=vsize, bold=True, align="l" if v >= 0 else "r", anchor="m")
            elif show:
                tw = cell / m if m > 1 else cell
                tw = min(tw, max(thick, vw))
                cv.text(at + (bar - tw) / 2, a - vh - 0.03 if v >= 0 else a + b + 0.03, tw, vh, _num(v, unit), lo=vsize,
                        hi=vsize, bold=True, align="c", anchor="m")
    cv.line(*((zero, py, zero, py + ph) if flat else (px, zero, px + pw, zero)), "muted", 1.0)
    if kind != "line":
        return
    for i, r in enumerate(series):
        pts = [(px + (j + 0.5) * cell, place(v)) for j, v in enumerate(r["values"])]
        ink = f"cat:{i}" if m > 1 else "accent"
        for a, b in zip(pts, pts[1:]):
            cv.line(*a, *b, ink, 2.5)
        for j, (a, b) in enumerate(pts):
            d = 0.16 if m == 1 and spec.get("highlight") == spec["categories"][j] else 0.09
            cv.box(a - d / 2, b - d / 2, d, d, fill=ink, shape="ellipse", name="figure marker")
    # last values, pushed apart where series end close together
    order = sorted(range(m), key=lambda i: place(series[i]["values"][-1]))
    tops = []
    for i in order:
        tops.append(max(place(series[i]["values"][-1]) - vh / 2, tops[-1] + vh if tops else y))
    limit = y + h - ch
    for k in reversed(range(m)):
        tops[k] = min(tops[k], limit - vh)
        limit = tops[k]
    for i, t in zip(order, tops):
        cv.text(px + pw - cell / 2 + 0.1, t, vw, vh, _num(series[i]["values"][-1], unit), lo=vsize, hi=vsize, bold=True,
                anchor="m")


KINDS = {"graph": graph, "chart": chart}
CHECKS = {"graph": _check_graph, "chart": _check_chart}
