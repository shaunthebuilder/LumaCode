"""OCR sidecars: column order (pure) and the Vision helper end to end (macOS only)."""
import shutil
from pathlib import Path

import pytest

from lumacode import daemon as dm, ocr


def L(t, x, y, w=0.35):
    return {"t": t, "x": x, "y": y, "w": w, "h": 0.02, "c": 1.0}


def test_two_page_spread_reads_left_column_first():
    left = [L(f"left {i}", 0.05, 0.1 + i * 0.05) for i in range(8)]
    right = [L(f"right {i}", 0.55, 0.1 + i * 0.05) for i in range(8)]
    text = ocr.to_text(right + left)  # Vision hands them back interleaved
    assert text.splitlines() == [f"left {i}" for i in range(8)] + [f"right {i}" for i in range(8)]


def test_single_column_is_top_to_bottom():
    assert ocr.to_text([L("b", 0.1, 0.5), L("a", 0.1, 0.2)]).splitlines() == ["a", "b"]


@pytest.mark.skipif(not shutil.which("swiftc"), reason="macOS swiftc needed")
def test_ocr_sidecar_and_prompt_line(tmp_path, monkeypatch):
    from PIL import Image, ImageDraw, ImageFont
    monkeypatch.setattr(ocr, "DATA", tmp_path / "data")
    img = Image.new("RGB", (1400, 700), "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 48)
    except OSError:
        pytest.skip("no system font")
    for i, s in enumerate(["Expressions and formulae", "Collect like terms", "Solve the equation 3x + 2 = 11"]):
        d.text((60, 80 + i * 150), s, fill="black", font=font)
    root = tmp_path / "proj"
    (root / "attachments").mkdir(parents=True)
    page = root / "attachments/page.png"
    img.save(page)
    out = dm.prepare_upload(page, root.resolve())
    assert out["sidecar"] == "attachments/page.png.txt"
    text = (root / "attachments/page.png.txt").read_text()
    assert "like terms" in text and "3x + 2 = 11" in text.replace("×", "x")
    assert "its text, read by OCR, is in attachments/page.png.txt" in dm.describe_attachment("attachments/page.png", root)
