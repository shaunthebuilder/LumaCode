"""Photographs a trial LumaCode's main screens. A script of its own, run inside the fence (trial.pictures)."""
import json
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright


def photograph(out: Path, tag: str) -> None:
    base = f"http://127.0.0.1:{os.environ['LUMA_PORT']}/ui#token={os.environ['SHOT_TOKEN']}"
    views = [("home", "Home", "light", 1280, None), ("home-dark", "Home, dark", "dark", 1280, None),
             ("chat", "A finished task", "light", 1280, "1201-demo01"), ("chat-dark", "A finished task, dark", "dark", 1280, "1201-demo01"),
             ("draft", "A draft", "light", 1280, "1201-demo02"), ("failed", "A failed task", "light", 1280, "1201-demo03"),
             ("settings", "Settings", "light", 1280, "settings"), ("narrow", "Narrow window", "light", 420, "1201-demo01")]
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="chrome", headless=True)
        for slug, label, scheme, width, show in views:
            page = b.new_page(viewport={"width": width, "height": 800}, color_scheme=scheme, reduced_motion="reduce")
            page.goto(base)
            page.locator("#session-list .project").first.wait_for(timeout=15000)
            if show == "settings":
                page.evaluate("showPanel('settings')")
            elif show:
                page.evaluate("id => openSession(id)", show)
            page.wait_for_timeout(900)
            page.screenshot(path=str(out / f"{tag}-{slug}.png"))
            page.close()
            print(json.dumps({"name": f"{tag}-{slug}.png", "label": label, "path": str(out / f"{tag}-{slug}.png")}), flush=True)
        b.close()


if __name__ == "__main__":
    photograph(Path(sys.argv[1]), sys.argv[2])
