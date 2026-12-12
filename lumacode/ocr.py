"""Local OCR for attached photos and scans, using the macOS Vision framework (no model, no network).

The Swift helper is compiled once into the LumaCode support folder, keyed by its source hash.
Column ordering is ported from the learning-material skill's ingest.py: a photographed book is often an
open spread, and Vision reads straight across both pages unless the lines are split at the gutters."""
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from .config import DATA

SRC = Path(__file__).with_name("ocr_mac.swift")
OCR_EXT = {".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff", ".bmp", ".webp"}
MIN_LINES = 3  # fewer than this is a photo, not a page of text


def binary() -> Path | None:
    """Path to the compiled helper, building it on first use; None if swiftc is missing or fails."""
    tag = hashlib.sha256(SRC.read_bytes()).hexdigest()[:12]
    out = DATA / "bin" / f"ocr_mac-{tag}"
    if out.exists():
        return out
    if not shutil.which("swiftc"):
        return None
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    r = subprocess.run(["swiftc", "-O", str(SRC), "-o", str(tmp)], capture_output=True, timeout=300)
    if r.returncode or not tmp.exists():
        return None
    tmp.replace(out)
    return out


def columns_of(lines: list[dict]) -> list[tuple[float, float]]:
    """Bands of ink between vertical gutters (a gutter under 3% of the width is a word space)."""
    bins = 200
    occupied = [False] * bins
    for ln in lines:
        a = max(0, min(bins - 1, int(ln["x"] * bins)))
        b = max(0, min(bins - 1, int((ln["x"] + ln["w"]) * bins)))
        for i in range(a, b + 1):
            occupied[i] = True
    bands, start = [], None
    for i, on in enumerate(occupied + [False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            bands.append((start / bins, i / bins))
            start = None
    merged: list[list[float]] = []
    for lo, hi in bands:
        if merged and lo - merged[-1][1] < 0.03:
            merged[-1][1] = hi
        else:
            merged.append([lo, hi])
    return [(lo, hi) for lo, hi in merged if hi - lo > 0.08]


def order_lines(lines: list[dict]) -> list[dict]:
    """Read each column top to bottom before moving to the next."""
    lines = sorted(lines, key=lambda ln: (ln["y"], ln["x"]))
    if len(lines) < 12:
        return lines
    bands = columns_of(lines)
    if len(bands) < 2:
        return lines
    buckets: list[list[dict]] = [[] for _ in bands]
    for ln in lines:
        c = ln["x"] + ln["w"] / 2
        best = min(range(len(bands)), key=lambda i: 0 if bands[i][0] <= c <= bands[i][1]
                   else min(abs(c - bands[i][0]), abs(c - bands[i][1])))
        buckets[best].append(ln)
    if any(len(b) < 4 for b in buckets):  # a near-empty band is noise, not a column
        return lines
    return [ln for b in buckets for ln in b]


def to_text(lines: list[dict]) -> str:
    return "\n".join(t for ln in order_lines(lines) if (t := ln["t"].strip()))


def ocr_images(paths: list[Path], timeout: int = 600) -> dict[Path, str]:
    """OCR each image; returns {path: text} for images with at least MIN_LINES lines. Never raises."""
    paths = [p for p in paths if p.suffix.lower() in OCR_EXT]
    if not paths:
        return {}
    try:
        exe = binary()
        if exe is None:
            return {}
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("\n".join(str(p) for p in paths))
            lst = f.name
        r = subprocess.run([str(exe), lst], capture_output=True, text=True, timeout=timeout)
        Path(lst).unlink(missing_ok=True)
    except (OSError, subprocess.SubprocessError):
        return {}
    by = {str(p): p for p in paths}
    out = {}
    for line in r.stdout.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        p = by.get(d.get("path", ""))
        if p and d.get("ok") and len(d.get("lines", [])) >= MIN_LINES:
            out[p] = to_text(d["lines"])
    return out


def add_sidecars(paths: list[Path]) -> list[Path]:
    """Write <image>.txt next to each image that has text; returns the images that got one."""
    done = []
    for p, text in ocr_images(paths).items():
        p.with_name(p.name + ".txt").write_text(text + "\n")
        done.append(p)
    return done
