"""Backgrounds for picture-led slides: one baked 1920x1080 picture per slide, with the words kept as real text on top.

A subject photographed on black (a planet, a jewel, a jellyfish) is cut out, enlarged and set on a glow of its own colour,
with stars if the deck asks for them. Any other photo fills the slide and darkens towards the words. Baking the shading in
keeps the .pptx to plain pictures and text boxes, which PowerPoint always opens."""
from __future__ import annotations

import colorsys
import io
import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from ..pictures import tone

SIZE = (1920, 1080)
FRAMES = ("whole", "close", "horizon", "full")


def _rgb(h: str) -> tuple[int, int, int]:
    return tuple(int(h.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))


def accent(path) -> str:
    """The picture's own strongest colour, lightened until it reads on a near-black slide."""
    with Image.open(path) as im:
        px = im.convert("RGB").resize((64, 64)).tobytes()
    bins: dict[int, list] = {}
    for r, g, b in zip(px[::3], px[1::3], px[2::3]):
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if v > .2 and s > .12:
            bins.setdefault(int(h * 18), []).append((s * v, h, s))
    if not bins or sum(map(len, bins.values())) < 60:
        return "#C9D6E8"
    best = max(bins.values(), key=lambda b: sum(x[0] for x in b))
    h, s = sum(x[1] for x in best) / len(best), sum(x[2] for x in best) / len(best)
    r, g, b = colorsys.hsv_to_rgb(h, min(.62, max(.38, s)), 1)
    return "#%02X%02X%02X" % tuple(round(255 * c) for c in (r, g, b))


def sky(base: str, glow: str, at: tuple[float, float], stars: bool, seed: int, words: str = "") -> Image.Image:
    """The dark ground, a soft light of the glow colour behind the subject, and stars of uneven size and warmth."""
    w, h = SIZE
    im = Image.new("RGB", SIZE, _rgb(base))
    rnd = random.Random(seed)
    haze = Image.new("RGB", (w // 8, h // 8))
    d = ImageDraw.Draw(haze)
    def blob(cx, cy, r, col, k):
        d.ellipse((cx * w / 8 - r, cy * h / 8 - r, cx * w / 8 + r, cy * h / 8 + r), fill=tuple(int(c * k) for c in col))
    blob(*at, 70, _rgb(glow), .17)
    blob(at[0] + (.5 if at[0] < .5 else -.5), rnd.uniform(.1, .9), 42, (60, 80, 160), .28)
    im = ImageChops.add(im, haze.filter(ImageFilter.GaussianBlur(30)).resize(SIZE, Image.BICUBIC))
    if stars:
        layer = Image.new("RGB", SIZE)
        d = ImageDraw.Draw(layer)
        for _ in range(620):
            x, y, m = rnd.uniform(0, w), rnd.uniform(0, h), rnd.random() ** 5
            r, v = .5 + 1.4 * m, int(70 + 185 * m)
            c = rnd.choice(((v, v, v), (v, int(v * .93), int(v * .82)), (int(v * .84), int(v * .92), v)))
            d.ellipse((x - r, y - r, x + r, y + r), fill=c)
        if words:  # a star between two letters reads as a full stop
            layer = Image.composite(Image.blend(Image.new("RGB", SIZE), layer, .22), layer, _ramp(words, .8))
        im = ImageChops.add(im, layer)
        im = ImageChops.add(im, layer.filter(ImageFilter.GaussianBlur(3)))
    return im.filter(ImageFilter.GaussianBlur(.4))


def cutout(im: Image.Image) -> Image.Image:
    """The subject without the black round it: only black joined to the edge goes, so dark parts inside stay."""
    im = im.convert("RGB")
    k = max(1, max(im.size) // 700)
    small = im.resize((im.width // k, im.height // k), Image.BILINEAR)
    g = small.convert("L").filter(ImageFilter.MedianFilter(3)).point(lambda v: 255 if v > 12 else 0)
    pad = Image.new("L", (g.width + 2, g.height + 2), 0)
    pad.paste(g, (1, 1))
    ImageDraw.floodfill(pad, (0, 0), 128)
    mask = pad.crop((1, 1, g.width + 1, g.height + 1)).point(lambda v: 0 if v == 128 else 255)
    # near the rim, dark parts fade out instead of ending in a ragged line (a planet's night side)
    core = mask.filter(ImageFilter.BoxBlur(max(mask.size) // 40)).point(lambda v: 255 if v > 250 else 0).filter(ImageFilter.GaussianBlur(max(mask.size) / 90))
    soft = small.convert("L").filter(ImageFilter.GaussianBlur(2)).point(lambda v: max(0, min(255, (v - 8) * 6)))
    mask = ImageChops.darker(mask.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.2)), ImageChops.lighter(core, soft)).resize(im.size, Image.BICUBIC)
    out = im.convert("RGBA")
    out.putalpha(mask)
    box = mask.point(lambda v: 255 if v > 100 else 0).getbbox()
    return out.crop(box) if box else out


def cover(im: Image.Image, size=SIZE, focus=(.5, .5)) -> Image.Image:
    k = max(size[0] / im.width, size[1] / im.height)
    im = im.resize((max(size[0], round(im.width * k)), max(size[1], round(im.height * k))), Image.LANCZOS)
    x, y = round((im.width - size[0]) * focus[0]), round((im.height - size[1]) * focus[1])
    return im.crop((x, y, x + size[0], y + size[1]))


def _ramp(side: str, reach: float) -> Image.Image:
    """How dark each part gets: full under the words, nothing past `reach` of the way across."""
    w, h = 192, 108
    m = Image.new("L", (w, h))
    n = h if side == "bottom" else w
    for i in range(n):
        t = i / n if side == "left" else 1 - i / n
        v = 1 if t < reach * .45 else max(0.0, 1 - (t - reach * .45) / (reach * .55))
        v = int(255 * (v * v * (3 - 2 * v)))
        ImageDraw.Draw(m).line(((0, i), (w, i)) if side == "bottom" else ((i, 0), (i, h)), fill=v)
    return m.resize(SIZE, Image.BICUBIC)


def bake(path, words: str = "left", frame: str | None = None, base: str = "#05070F", stars: bool = False, seed: int = 1, day: bool = False) -> tuple[bytes, str, str]:
    """(jpeg, accent colour, how it was framed). words is the side the text sits on: left, right or bottom.
    day: the picture runs off three edges of a light page, beside the words and never under them."""
    if day:
        w, h = SIZE
        back, wide = Image.new("RGB", SIZE, _rgb(base)), round(w * (.54 if frame == "horizon" else .47))
        with Image.open(path) as im:
            back.paste(cover(im.convert("RGB"), (wide, h), (.5, .42)), (0 if words == "right" else w - wide, 0))
        buf = io.BytesIO()
        back.save(buf, "JPEG", quality=91)
        return buf.getvalue(), "", "beside"
    col = accent(path)
    with Image.open(path) as im:
        im = im.convert("RGB")
        alone = tone(im) == "black" and frame != "full"
        w, h = SIZE
        if alone:
            sub = cutout(im)
            wide = sub.width / sub.height
            if frame == "horizon" and .8 < wide < 1.25 and sub.width >= 700:   # a world rising over the bottom edge
                k = w * .86 / sub.width
                at, how = (w * (.84 if words == "left" else .16), h * .40 + sub.height * k * .5), "horizon"
            elif frame == "close" and sub.width >= 800 and wide < 1.6:
                k = h * 1.45 / sub.height
                at, how = (w * (.95 if words == "left" else .05), h * .52), "close"
            else:
                k, how = min(h * .84 / sub.height, w * (.6 if wide > 1.7 else .45) / sub.width), "whole"
                half = sub.width * k / 2   # a wide one (rings, wings) runs off the outer edge, never under the words
                at = (max(w * .745, w * .53 + half) if words == "left" else min(w * .255, w * .47 - half), h * .5)
                if words == "bottom":
                    k, at = min(h * .56 / sub.height, w * .7 / sub.width), (w * .5, h * .33)
            sub = sub.resize((round(sub.width * k), round(sub.height * k)), Image.LANCZOS)
            back = sky(base, col, (at[0] / w, min(1, at[1] / h)), stars, seed, words)
            halo = Image.new("L", (w // 4, h // 4))
            halo.paste(sub.getchannel("A").resize((max(1, sub.width // 4), max(1, sub.height // 4))), (round((at[0] - sub.width / 2) / 4), round((at[1] - sub.height / 2) / 4)))
            halo = halo.filter(ImageFilter.GaussianBlur(16)).resize(SIZE, Image.BICUBIC).point(lambda v: int(v * .42))
            back = Image.composite(ImageChops.add(back, Image.new("RGB", SIZE, tuple(int(c * .55) for c in _rgb(col)))), back, halo)
            back.paste(sub, (round(at[0] - sub.width / 2), round(at[1] - sub.height / 2)), sub)
            if how != "whole":
                back = Image.composite(Image.new("RGB", SIZE, _rgb(base)), back, _ramp(words, .62).point(lambda v: int(v * .8)))
        else:
            how = "full"
            back = cover(im, focus=({"left": .7, "right": .3}.get(words, .5), .4))
            dark = Image.new("RGB", SIZE, _rgb(base))
            back = Image.blend(back, dark, .12)
            back = Image.composite(dark, back, _ramp(words, .74).point(lambda v: int(v * .93)))
    foot = Image.new("L", (1, 108))
    for y in range(90, 108):
        foot.putpixel((0, y), int(170 * ((y - 90) / 18) ** .8))
    back = Image.composite(Image.new("RGB", SIZE, _rgb(base)), back, foot.resize(SIZE, Image.BICUBIC))  # for the credit line
    buf = io.BytesIO()
    back.save(buf, "JPEG", quality=90)
    return buf.getvalue(), col, how


def inset(path, size: int = 520, wide: float = 1.5) -> bytes:
    with Image.open(path) as im:
        im = cover(im.convert("RGB"), (round(size * wide), size), (.5, .4))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return buf.getvalue()
