"""find_pictures: real, free-to-use photographs and illustrations from Wikimedia Commons, for decks and pages.

For each thing asked for, a few candidates are fetched small, the model looks at them side by side and picks one, and only
that one is downloaded large. No key, no account; the search words are all that leaves the Mac."""
from __future__ import annotations

import asyncio
import html
import io
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "https://commons.wikimedia.org/w/api.php"
UA = "desktop-assistant/1.0 (picture search)"
HOSTS = ("en.wikipedia.org", "commons.wikimedia.org", "upload.wikimedia.org", "thumb.wikimedia.org")
MOST, EACH = 16, 5         # subjects a call, candidates a subject
SMALL, READY = 500, (1920, 1280, 960)   # widths Commons keeps ready. Others, and the originals, are refused after a few
WHOLE = 100                # seconds a whole call may take: what is found by then is kept
PAUSE = 8                  # the longest wait, in seconds, that a busy answer gets
MIN_SIDE, CAP = 640, 30 * 1024 * 1024
_TAGS = re.compile(r"<style\b.*?</style>|<[^>]+>", re.S)


def _get(url: str, tries: int = 3, whole: float = 20) -> bytes:
    host = urllib.parse.urlparse(url).hostname
    if host not in HOSTS:
        raise ValueError(f"refused: {host}")
    for k in range(tries):
        try:
            data, t0 = b"", time.monotonic()
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=6) as r:   # now and then it says nothing at all
                while more := r.read(1 << 18):
                    data += more
                    if time.monotonic() - t0 > whole:
                        raise TimeoutError("too slow")
                    if len(data) > CAP: break
            if len(data) > CAP:
                raise ValueError("picture too large")
            return data
        except urllib.error.HTTPError as e:
            wait = e.headers.get("Retry-After") or ""
            wait = int(wait) if wait.isdigit() else 2 * (k + 1)
            if "api.php" in url and e.code == 429 and wait > PAUSE:
                raise ValueError("Wikimedia's search is taking no more questions for a minute. Give the article's name instead: that needs no search")
            if e.code not in (429, 503) or k == tries - 1 or wait > PAUSE:
                raise ValueError(f"HTTP {e.code} from {host}")
            time.sleep(wait)
        except OSError as e:
            if k == tries - 1:
                raise ValueError(f"{host} can't be reached: {e}")
            time.sleep(1)
    return b""


def _plain(v, cap: int = 140) -> str:
    return " ".join(html.unescape(_TAGS.sub(" ", str(v or ""))).split())[:cap]


LINKS = set("of the and for in at on by from to after with de la le les du des del di da do dos van von der den dem und et en el los las y zu zur bei".split())


def _maker(v) -> str:
    """Who made it, short enough for a caption. Commons sometimes gives a whole biography in that field."""
    s = re.split(r"\s(?:Description|Details|Alternative names?|Date of birth|Location of|Work (?:period|location)|Authority file|creator QS|Unknown author\s)", _plain(v, 600))[0]
    s = re.sub(r"^(?:English|Deutsch|Français|Español|Italiano|Português|Nederlands)\s*:\s*", "", s)
    s = re.sub(r"\s*\((?:born |b\. |c\. |circa )?\d{3,4}\s*[–-]?\s*(?:\d{2,4})?\)", "", s).strip(" ,;")
    user, s = s[:5].lower() == "user:", re.sub(r"(?i)^user:\s*", "", s)
    if not user and len([w for w in re.findall(r"(?<![\w-])[a-zà-ÿ]{2,}(?![\w-])", s) if w not in LINKS]) > 2:
        return "Unknown"  # a description, not a name
    if len(s) > 48:
        s = s[:48].rsplit("," if "," in s[8:48] else " ", 1)[0].strip(" ,;")
    return "Unknown" if not s or re.fullmatch(r"(?i)(?:unknown(?: (?:author|artist|photographer|creator))?[\s,;]*)+", s) else s


_turn, _last = threading.Lock(), [0.0]


def _search(q: dict, get=_get) -> dict:
    """One search at a time with a breath between: Commons is free, and answers 429 or "too busy" to anyone in a hurry."""
    for k in range(2):
        with _turn:
            if get is _get:
                time.sleep(max(0.0, _last[0] + 0.5 - time.monotonic()))
            d = json.loads(get(API + "?" + urllib.parse.urlencode(q)))
            _last[0] = time.monotonic()
        if "error" not in d:
            return d
        if get is _get:
            time.sleep(1 + k)
    raise ValueError("Wikimedia Commons is too busy just now; try again in a minute")


INFO = dict(prop="imageinfo", iiprop="url|size|mime|extmetadata", iiurlwidth=SMALL, iiextmetadatafilter="LicenseShortName|Artist|ImageDescription")


_FILE = re.compile(r"(?:https?:)?//(?:thumb|upload)\.wikimedia\.org/wikipedia/commons/(?:thumb/)?(\w/\w\w)/([^/?]+\.(?:jpe?g|png))(?:[/?]|$)", re.I)


def _sizes(place: str, file: str, w: int) -> dict:
    """The addresses of a file's small copy and of its largest ready-made one."""
    at = f"https://thumb.wikimedia.org/wikipedia/commons/thumb/{place}/{file}/"
    return {"small": f"{at}{SMALL}px-{file}", "url": f"{at}{next(x for x in READY if x < w or x == READY[-1])}px-{file}"}


def _usable(w: int, h: int) -> bool:
    return w > READY[-1] and h >= MIN_SIDE and .4 < w / h < 3.2


def _rows(pages: dict) -> list[dict]:
    """The usable pictures among Commons pages: photographs and paintings of a fair size, not icons, strips or animations."""
    out = []
    for p in sorted(pages.values(), key=lambda p: p.get("index", 99)):
        i = (p.get("imageinfo") or [{}])[0]
        m = {k: (v or {}).get("value") for k, v in (i.get("extmetadata") or {}).items()}
        f = _FILE.match(i.get("url") or "")
        if i.get("mime") not in ("image/jpeg", "image/png") or not f or not _usable(i.get("width", 0), i.get("height", 0)):
            continue
        out.append({"title": _plain(p["title"].removeprefix("File:").rsplit(".", 1)[0], 90), "about": _plain(m.get("ImageDescription")),
                    "by": _maker(m.get("Artist")), "license": _plain(m.get("LicenseShortName"), 30) or "see page",
                    "width": i["width"], "height": i["height"], **_sizes(f[1], f[2], i["width"]), "page": i.get("descriptionurl", "")})
    return out


def candidates(query: str, n: int = EACH, get=_get) -> list[dict]:
    """Free pictures for a query, best match first. A long query that finds nothing is tried again with fewer words."""
    words = re.sub(r"[^\w\s'-]", " ", query).split()
    while words:
        q = dict(action="query", format="json", generator="search", gsrsearch=" ".join(words) + " filetype:bitmap", gsrnamespace=6, gsrlimit=24, **INFO)
        out = _rows((_search(q, get).get("query") or {}).get("pages") or {})
        if out:
            return out[:n]
        words = words[:-1]
    return []


def _fits(words: set[str], file: str) -> float:
    """How much of what's wanted a file's name mentions."""
    have = set(re.findall(r"[a-z]{3,}|\d{4}", re.sub(r"[_-]", " ", file.lower())))
    return len(words & have) + .5 * sum(any(h.startswith(w[:5]) for h in have) for w in words - have if len(w) > 5)


_FIG = re.compile(r"<img\b[^>]*>", re.S)
_ATTR = re.compile(r'([\w-]+)="([^"]*)"')


def from_article(article: str, query: str, n: int = EACH, get=_get) -> list[dict]:
    """The pictures of one Wikipedia article: the first (many editors chose it), then those whose name or caption fits the
    query. One ordinary page is read; the search API allows an anonymous caller only a few requests a minute.
    Only files that live on Commons count: Wikipedia's own uploads are often not free."""
    page = get("https://en.wikipedia.org/wiki/" + urllib.parse.quote(article.strip().replace(" ", "_"), safe="(),'")).decode("utf-8", "replace")
    words, out, seen = set(re.findall(r"[a-z]{3,}|\d{4}", query.lower())), [], set()
    for m in _FIG.finditer(page):
        a = {k: html.unescape(v) for k, v in _ATTR.findall(m[0])}
        t = _FILE.match(a.get("src", ""))
        try: w, h = int(a["data-file-width"]), int(a["data-file-height"])
        except (KeyError, ValueError): continue
        if not t or t[2] in seen or not _usable(w, h):
            continue
        seen.add(t[2])
        after = page[m.end():m.end() + 3000]
        cap = after.split("<figcaption", 1)[1].split("</figcaption>")[0].partition(">")[2] if "<figcaption" in after.split("</figure>")[0] else ""
        name = urllib.parse.unquote(t[2])
        out.append({"title": _plain(name.rsplit(".", 1)[0].replace("_", " "), 90), "about": _plain(cap or a.get("alt")), "width": w, "height": h, **_sizes(t[1], t[2], w),
                    "page": "https://commons.wikimedia.org/wiki/File:" + t[2]})
    return out[:1] + sorted(out[1:], key=lambda c: -_fits(words, c["title"] + " " + c["about"]))[:n - 1]


def credit(c: dict, get=_get) -> str:
    """Who made it and on what terms. A search result says so itself; for an article's picture its own page is read."""
    if not c.get("license"):
        try:
            t = html.unescape(get(c["page"]).decode("utf-8", "replace"))
            by, lic = re.search(r'id="fileinfotpl_aut".*?</td>\s*<td[^>]*>(.*?)</td>', t, re.S), re.search(r'class="licensetpl_short"[^>]*>(.*?)<', t, re.S)
            c["by"], c["license"] = _maker(by and by[1]), _plain(lic and lic[1], 30) or "free licence"
        except ValueError:
            c["by"], c["license"] = "Unknown", "free licence"
    by = "" if c["by"] == "Unknown" else c["by"] + ", "
    named = by or re.search(r"(?i)public domain|cc0|no restrictions", c["license"])
    return f"{by}{c['license']}{'' if named else ' (maker: see its page)'}, Wikimedia Commons"


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "picture"


def sheet(datas: list[bytes | None], cell: int = 420, names: list[str] | None = None) -> bytes:
    """Pictures side by side, numbered from 1, on mid grey so that a cut-out's own background shows."""
    from PIL import Image, ImageDraw, ImageFont
    cols = 3 if len(datas) > 4 else max(1, min(2, len(datas)))
    rows = -(-len(datas) // cols)
    im = Image.new("RGB", (cols * cell, rows * cell), "#777777")
    dr, font = ImageDraw.Draw(im), ImageFont.load_default(26)
    for k, d in enumerate(datas):
        x, y = k % cols * cell, k // cols * cell
        if d:
            with Image.open(io.BytesIO(d)) as p:
                p = p.convert("RGB"); p.thumbnail((cell - 12, cell - 12)); im.paste(p, (x + 6, y + 6))
        label = names[k] if names else str(k + 1)
        dr.rectangle((x + 6, y + 6, x + 20 + dr.textlength(label, font), y + 42), fill="#FFD400"); dr.text((x + 13, y + 8), label, fill="black", font=font)
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=85)
    return buf.getvalue()


ASK = ("These are {n} numbered pictures found for: {what}. They're for {use}. Which one is the best? It must really show that subject. "
       "Then prefer: striking and beautiful, sharp, true colours, one clear subject. Avoid pictures with words, labels, diagrams, "
       "collages, logos, watermarks, borders or people posing, unless that's what was asked for. "
       "Reply with the numbers in order, best first, separated by commas, leaving out any that are wrong. If none fits, reply 0.")


async def choose(what: str, use: str, picture: bytes, n: int, model: str | None, titles: list[str]) -> list[int]:
    """The model's order, best first; [] when none fits. If the model can't be asked, the search order stands."""
    import base64
    from . import vision
    text = ASK.format(n=n, what=what, use=use) + "\nTheir titles: " + "; ".join(f"{k + 1}. {t}" for k, t in enumerate(titles))
    try:
        said = await vision.ask(text, ["data:image/jpeg;base64," + base64.b64encode(picture).decode()], model)
    except ValueError:
        return list(range(1, n + 1))
    nums = [int(x) for x in re.findall(r"\d+", said.strip().splitlines()[-1] if said.strip() else "")]
    if nums[:1] == [0]:
        return []
    return list(dict.fromkeys(x for x in nums if 1 <= x <= n)) or list(range(1, n + 1))


def tone(im) -> str:
    """What's round the subject: "black" (a planet, a jewel on velvet), "white", or "full" when the scene fills the frame."""
    g = im.convert("L").resize((100, 100))
    e = [g.getpixel(p) for k in range(100) for p in ((k, 1), (k, 98), (1, k), (98, k))]
    e.sort()
    return "black" if e[int(len(e) * .8)] < 26 else "white" if e[int(len(e) * .2)] > 238 else "full"


def save(c: dict, dst: Path, get=_get) -> dict:
    from PIL import Image
    with Image.open(io.BytesIO(get(c["url"]))) as im:
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA"); back = Image.new("RGBA", im.size, "black"); back.alpha_composite(im); im = back
        im = im.convert("RGB"); im.thumbnail((2400, 2400))
        im.save(dst, "JPEG", quality=90)
        return {"width": im.width, "height": im.height, "around": tone(im)}


async def find(wanted, root, use: str = "a presentation or page", folder: str = "images", model: str | None = None, get=_get) -> dict:
    """wanted: [{name, query, pick?}]. Saves <folder>/<name>.jpg for each, and keeps <folder>/credits.json."""
    from .office.deck import safe
    if not isinstance(wanted, list) or not wanted or len(wanted) > MOST:
        raise ValueError(f"pictures must be a list of 1 to {MOST} {{name, query}}")
    for w in wanted:
        if not isinstance(w, dict) or not all(isinstance(w.get(k), str) and w[k].strip() for k in ("name", "query")):
            raise ValueError("each picture needs a name (for the file) and a query (what to look for)")
    out = safe(folder or "images", root); out.mkdir(parents=True, exist_ok=True)
    book = out / "credits.json"
    try: credits = json.loads(book.read_text())
    except (OSError, ValueError): credits = {}
    if not isinstance(credits, dict): credits = {}
    pool, end = ThreadPoolExecutor(6), time.monotonic() + WHOLE
    kept, lock = {}, threading.Lock()
    fetch = get
    def get(u):   # several pictures often come from one article
        with lock: turn = kept.setdefault(u, [threading.Lock(), None])
        with turn[0]:
            if turn[1] is None: turn[1] = fetch(u)
            return turn[1]
    loop = asyncio.get_running_loop()
    def gather(w):
        try:
            cs = []
            if isinstance(w.get("article"), str) and w["article"].strip():
                try: cs = from_article(w["article"], w["query"], get=get)
                except ValueError: pass   # no such article: search instead
            if len(cs) < 2:
                have = {c["page"] for c in cs}
                try: cs = cs + [c for c in candidates(w["query"], get=get) if c["page"] not in have][:EACH - len(cs)]
                except ValueError as e:
                    if not cs and w.get("article"):
                        raise ValueError(f"no usable picture in an article called {w['article']}, and the search is busy. Name a broader or better-known article that shows it, such as the town, the species or the maker")
                    if not cs: raise e
            thumbs = []
            for c in cs:
                try: thumbs.append(get(c["small"]))
                except ValueError: thumbs.append(None)
            keep = [(c, t) for c, t in zip(cs, thumbs) if t]
            return [c for c, _ in keep], [t for _, t in keep], ""
        except (ValueError, KeyError, json.JSONDecodeError) as e:
            return [], [], str(e)
    rows, used = [], set()
    try:
        for w, job in [(w, loop.run_in_executor(pool, gather, w)) for w in wanted]:
            row = {"name": w["name"]}
            rows.append(row)
            try: cs, thumbs, why = await asyncio.wait_for(job, max(0.05, end - time.monotonic()))
            except asyncio.TimeoutError:
                row["problem"] = "Wikimedia was too slow for this one. Ask again for just the ones that are missing"
                continue
            if not cs:
                row["problem"] = why or "nothing found; try fewer, plainer words, or the English name"
                continue
            pick = w.get("pick")
            order = [pick] if isinstance(pick, int) and 1 <= pick <= len(cs) else \
                list(range(1, len(cs) + 1)) if time.monotonic() > end else await choose(w["query"], use, await asyncio.to_thread(sheet, thumbs), len(cs), model, [c["title"] for c in cs])
            order = [k for k in order if cs[k - 1]["page"] not in used] or order
            if not order:
                row.update(problem="none of these shows it well; try other words", seen=[c["title"] for c in cs])
                continue
            for k in order:
                c, dst = cs[k - 1], out / f"{slug(w['name'])}.jpg"
                try: got = await loop.run_in_executor(pool, save, c, dst, get)
                except (ValueError, OSError) as e: row["problem"] = str(e); continue
                row.pop("problem", None); used.add(c["page"])
                who = await loop.run_in_executor(pool, credit, c, get)
                credits[dst.name] = {"title": c["title"], "credit": who, "page": c["page"]}
                row.update(path=str(dst.relative_to(Path(root).resolve())), shows=c["about"] or c["title"], credit=who, **got,
                           others=[f"{j + 1}. {x['title']}" for j, x in enumerate(cs) if j + 1 != k])
                break
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    book.write_text(json.dumps(credits, indent=1, ensure_ascii=False))
    good = [r for r in rows if r.get("path")]
    look = None
    if good:
        look = Path(root).resolve() / ".luma" / "render" / "pictures.jpg"; look.parent.mkdir(parents=True, exist_ok=True)
        look.write_bytes(await asyncio.to_thread(lambda: sheet([(Path(root) / r["path"]).read_bytes() for r in good], 360, [r["name"][:22] for r in good])))
    return {"pictures": rows, "look": str(look) if look else None}


_SRC = re.compile(r"""(?P<a>(?:src|href|poster)\s*=\s*["']|url\(\s*["']?)(?P<p>(?!data:|https?:|//|#)[^"')\s?#]+\.(?:jpe?g|png|webp|gif|svg))(?=["')\s?#])""", re.I)


def one_file(page: Path, root, cap: int = 14 * 1024 * 1024) -> Path | None:
    """A copy of a page with its local pictures inside, so that it can be sent to a phone on its own. None when it has none."""
    import base64
    from PIL import Image
    root, page, seen, total = Path(root).resolve(), Path(page), {}, 0
    if page.stem.endswith("-one-file") or page.stat().st_size > 3_000_000:
        return None
    def put(m):
        nonlocal total
        f = (page.parent / urllib.parse.unquote(m["p"])).resolve()
        if f not in seen:
            seen[f] = None
            if f.is_file() and f.is_relative_to(root) and f.suffix.lower() == ".svg":
                seen[f] = "data:image/svg+xml;base64," + base64.b64encode(f.read_bytes()).decode()
            elif f.is_file() and f.is_relative_to(root):
                with Image.open(f) as im:
                    clear, buf = im.mode in ("RGBA", "LA", "P"), io.BytesIO()
                    im = im.convert("RGBA" if clear else "RGB"); im.thumbnail((1400, 1400))
                    im.save(buf, "WEBP", quality=80)
                seen[f] = "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode()
            total += len(seen[f] or "")
        return m["a"] + seen[f] if seen[f] else m[0]
    try: text = _SRC.sub(put, page.read_text())
    except (OSError, ValueError): return None
    if not any(seen.values()) or total > cap:
        return None
    out = page.with_name(page.stem + "-one-file.html"); out.write_text(text)
    return out
