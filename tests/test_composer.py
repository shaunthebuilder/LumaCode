"""The composer, in a real browser: goal and loop from buttons and words, the time row, and messages sent mid-run."""
import asyncio
import re
import threading
from pathlib import Path

import pytest
from aiohttp import web

from lumacode import daemon, pursue
from tests.test_pursue import Judge, kit, miss, write  # noqa: F401  (kit is a fixture)

ASK = ("Keep going in a loop untill you are happy with the results. Use any framework you like, "
       "untill the /goal of a very polished game is met.")


@pytest.fixture
def page():
    sync = pytest.importorskip("playwright.sync_api")
    with sync.sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="chrome")
        except sync.Error:
            pytest.skip("needs Google Chrome")
        g = b.new_page(viewport={"width": 1200, "height": 800})
        g.errors = []
        g.on("pageerror", lambda e: g.errors.append(str(e)))
        yield g
        b.close()


@pytest.fixture
def serve(monkeypatch):
    stop = []

    def start(d):
        loop, ready, port = asyncio.new_event_loop(), threading.Event(), []

        async def up():
            run = web.AppRunner(d.app())
            await run.setup()
            site = web.TCPSite(run, "127.0.0.1", 0)
            await site.start()
            port.append(site._server.sockets[0].getsockname()[1])
            monkeypatch.setattr(daemon, "ALLOWED_HOSTS", {f"127.0.0.1:{port[0]}"})
            ready.set()
            return run
        run = []
        t = threading.Thread(target=lambda: (asyncio.set_event_loop(loop), run.append(loop.run_until_complete(up())), loop.run_forever()), daemon=True)
        t.start()
        assert ready.wait(10)
        stop.append(lambda: (asyncio.run_coroutine_threadsafe(run[0].cleanup(), loop).result(10), loop.call_soon_threadsafe(loop.stop)))
        return f"http://127.0.0.1:{port[0]}/ui#token=t"
    yield start
    for f in stop:
        f()


def on(page, name):
    return page.locator(name).get_attribute("aria-pressed") == "true"


def test_words_and_buttons_switch_goal_and_loop(kit, serve, page):  # noqa: F811
    s, _ = kit([], Judge({}))
    page.goto(serve(s.d))
    box = page.locator("#h-input")
    cases = {ASK: (True, True, 30), "Fix the game loop stutter": (False, False, None), "Write a for loop until x is 3": (False, False, None),
             "/loop 2h make it better": (False, True, 120), "Keep looping for 45 minutes": (False, True, 45), "Build it /goal": (True, False, None),
             "Work on it in a loop for an hour and 5 things": (False, True, 60), "/loop 1h 30m polish it": (False, True, 90),
             "the event loop for the server hangs": (False, False, None), "loop until it's perfect": (False, True, 30)}
    for text, (goal, loop, minutes) in cases.items():
        box.fill(text)
        assert (on(page, "#h-goal"), on(page, "#h-loop")) == (goal, loop), text
        assert page.locator("#h-loopf").is_visible() == loop, text
        if loop:
            assert page.evaluate("loopMin('h')") == minutes, text
    # one click takes it off, and it stays off while the words are still there
    box.fill(ASK)
    page.locator("#h-loop").click()
    box.type(" Please.")
    assert not on(page, "#h-loop") and on(page, "#h-goal")
    # a clicked loop starts at 30 minutes every time, and can't start without a valid time
    box.fill("Make a game")
    page.locator("#h-loop").click()
    assert page.evaluate("loopMin('h')") == 30
    page.locator("#h-loopf [data-min='240']").click()
    page.locator("#h-loop").click()
    page.locator("#h-loop").click()
    assert page.evaluate("loopMin('h')") == 30
    page.locator("#h-hh").fill("0")
    page.locator("#h-mm").fill("")
    assert page.locator("#h-start").is_disabled()
    page.locator("#h-mm").fill("10")
    assert page.locator("#h-start").is_enabled()
    assert page.evaluate("stripRun('/goal /loop 45m: build a game')") == "build a game"
    assert page.evaluate("stripRun('make the /goal clear')") == "make the /goal clear"
    assert page.errors == []


def test_new_task_row_and_menus_fit_the_window(kit, serve, page):  # noqa: F811
    """The send button once wrapped to a row of its own (2026-12-12): seven controls shared one wrapping line."""
    s, _ = kit([], Judge({}))
    page.goto(serve(s.d))
    page.locator("#h-input").wait_for()
    page.evaluate("""() => { state.status = { model: { models: ["a-model-with-quite-a-long-name-35b-a3b"] } };
        localStorage.setItem("luma-model", '{"effort":"xhigh"}'); setDir("/x/A project folder with a long name that keeps going"); syncModelLabel("h"); }""")
    for w, h in ((1200, 800), (900, 600), (480, 700)):  # the app's default and smallest windows, and a narrow browser
        page.set_viewport_size({"width": w, "height": h})
        box = {i: page.locator("#" + i).bounding_box() for i in ("home-form", "h-attach", "h-goal", "h-loop", "h-model-btn", "h-start", "h-dir-btn", "h-kind-btn")}
        mid = {i: b["y"] + b["height"] / 2 for i, b in box.items()}
        card = box["home-form"]
        assert max(mid[i] for i in ("h-attach", "h-goal", "h-loop", "h-model-btn", "h-start")) - mid["h-attach"] < 2, (w, mid)
        assert 0 < card["x"] + card["width"] - box["h-start"]["x"] - box["h-start"]["width"] < 20, w
        assert box["h-model-btn"]["x"] + box["h-model-btn"]["width"] <= box["h-start"]["x"], w
        assert box["h-kind-btn"]["x"] + box["h-kind-btn"]["width"] <= card["x"] + card["width"], w
        for b, m in (("h-dir-btn", "h-dir-menu"), ("h-kind-btn", "h-kind-menu"), ("h-model-btn", "h-model-menu")):
            page.locator("#" + b).click()
            at = page.locator("#" + m).bounding_box()
            assert at["y"] >= 0 and at["y"] + at["height"] <= h and at["x"] >= 0 and at["x"] + at["width"] <= w, (w, m, at)
            page.keyboard.press("Escape")
    assert page.errors == []


def test_chat_composer_fits_the_window(kit, serve, page):  # noqa: F811
    """The chat's message box was 95 px wide in the app's smallest window (2026-12-12)."""
    s, _ = kit([], Judge({}))
    page.goto(serve(s.d))
    page.evaluate("openSession('s1')")
    page.wait_for_function("!document.getElementById('input').disabled")
    page.evaluate("""() => { state.status = { model: { models: ["a-model-with-quite-a-long-name-35b-a3b"] } }; state.current.effort = "xhigh"; syncModelLabel("c"); }""")
    for w, h, preview in ((1200, 800, False), (1200, 800, True), (900, 600, False), (480, 700, False)):
        page.set_viewport_size({"width": w, "height": h})
        page.evaluate(f"setPreviewOpen({str(preview).lower()})")
        box = {i: page.locator("#" + i).bounding_box() for i in ("composer", "input", "attach-btn", "c-goal", "c-loop", "c-model-btn", "send")}
        mid = [box[i]["y"] + box[i]["height"] / 2 for i in ("attach-btn", "c-goal", "c-loop", "c-model-btn", "send")]
        assert max(mid) - min(mid) < 2, (w, preview, mid)
        assert box["input"]["width"] > box["composer"]["width"] * .8, (w, preview, box)
        assert box["c-model-btn"]["x"] + box["c-model-btn"]["width"] <= box["send"]["x"], (w, preview)
        page.locator("#c-model-btn").click()
        at = page.locator("#c-model-menu").bounding_box()
        assert at["y"] >= 0 and at["x"] >= 0 and at["x"] + at["width"] <= w, (w, preview, at)
        page.keyboard.press("Escape")
        # the loop's settings open above the buttons, so Loop stays under the pointer
        y = page.locator("#c-loop").bounding_box()["y"]
        page.locator("#c-loop").click()
        assert page.locator("#c-loopf").is_visible() and abs(page.locator("#c-loop").bounding_box()["y"] - y) < 2
        page.locator("#c-loop").click()
    assert page.errors == []


def test_enter_starts_a_new_task(kit, serve, page):  # noqa: F811
    s, _ = kit([], Judge({}))
    page.goto(serve(s.d))
    page.evaluate("window.started = 0; startFromHome = async () => { started++; }; null")
    box = page.locator("#h-input")
    box.type("one")
    box.press("Shift+Enter")
    box.type("two")
    assert box.input_value() == "one\ntwo" and page.evaluate("started") == 0
    # Enter that only finishes a word in an input method doesn't start anything
    page.evaluate("""document.getElementById("h-input").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", isComposing: true, bubbles: true }))""")
    assert page.evaluate("started") == 0
    box.press("Enter")
    box.press("Meta+Enter")
    assert page.evaluate("started") == 2 and box.input_value() == "one\ntwo"
    assert page.errors == []


def test_slash_menu_offers_goal_and_loop(kit, serve, page):  # noqa: F811
    s, _ = kit([], Judge({}))
    page.goto(serve(s.d))
    page.locator("#h-input").type("Build a game /lo")
    page.locator(".skill-item", has_text="/loop").first.wait_for()
    page.keyboard.press("Enter")
    assert page.locator("#h-input").input_value() == "Build a game /loop " and on(page, "#h-loop")


def test_a_run_in_the_chat_and_a_message_sent_meanwhile(kit, serve, page):  # noqa: F811
    s, proj = kit([], Judge({**miss(1, 2)}, {**miss(2)}, {}))
    gate, posted = asyncio.Event(), []

    async def first():
        await gate.wait()
        posted.extend(await s._take_queued())
        return write(proj, "1")()
    s.acp.steps = [first, write(proj, "2"), write(proj, "3")]
    page.goto(serve(s.d))
    page.evaluate("openSession('s1')")
    box, send = page.locator("#input"), page.locator("#send")
    page.wait_for_function("!document.getElementById('input').disabled")
    box.fill("/goal /loop 45m build a game")
    send.click()
    page.locator(".run-tags").wait_for()
    assert page.locator(".msg.user").inner_text().split("\n")[0] == "build a game"
    assert page.locator(".run-tags").inner_text().split() == ["Goal", "Loop,", "45", "min"]
    page.locator("#run-bar", has_text="pass 1").wait_for()
    assert "45 min left" in page.locator("#run-bar").inner_text() and send.inner_text() == "Stop"
    # typing turns Stop into Send; sending doesn't stop the run
    box.fill("make it blue")
    assert send.inner_text() == "Send"
    box.press("Enter")
    page.locator("#queued", has_text="make it blue").wait_for()
    assert send.inner_text() == "Stop"
    s.worker.get_loop().call_soon_threadsafe(gate.set)
    page.locator(".run-end").wait_for(timeout=15000)
    assert "make it blue" in posted[0] and page.locator("#queued").is_hidden()
    assert [t[:7] for t in page.locator(".pass-line summary").all_inner_texts()] == ["Pass 1.", "Pass 2.", "Pass 3."]
    assert "1 of 3 checks met" in page.locator(".pass-line").first.inner_text()
    assert "Everything on the checklist is there." in page.locator(".run-end").inner_text()
    assert page.locator("#run-bar").is_hidden() and send.inner_text() == "Send"
    # the same after a reload
    page.reload()
    page.evaluate("openSession('s1')")
    page.locator(".run-end").wait_for()
    assert page.locator("#run-bar").is_hidden() and page.errors == []


def test_stopped_run_offers_to_keep_going(kit, serve, page):  # noqa: F811
    s, proj = kit([], Judge(miss(1), {}))

    async def wait():
        await s.acp.cancelled.wait()
        return ""
    s.acp.steps = [wait, write(proj, "2")]
    page.goto(serve(s.d))
    page.evaluate("openSession('s1')")
    page.wait_for_function("!document.getElementById('input').disabled")
    page.locator("#c-loop").click()
    page.locator("#input").fill("build a game")
    page.locator("#send").click()
    page.locator("#run-bar button", has_text="Stop").click()
    page.locator("#run-bar", has_text="Loop stopped with").wait_for()
    page.locator("#run-bar button", has_text="Keep going").click()
    page.locator("#run-bar", has_text=re.compile("pass [12]")).wait_for()
    assert Path(s.meta["dir"]).exists() and pursue.live(s) or s.meta["run"]["status"] == "done"
    assert page.errors == []
