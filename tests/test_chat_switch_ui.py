"""Switching chats, files that don't upload, and what LumaCode asks to remember, in a real browser."""
import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor

from lumacode import daemon, mcp_http, memory
from tests.test_composer import page, serve  # noqa: F401  (fixtures)
from tests.test_pursue import Judge, kit  # noqa: F401  (fixture)


def two(kit, tmp_path, monkeypatch, chat=False):  # noqa: F811
    """Two chats, A and B; what each is sent is written down instead of run."""
    monkeypatch.setattr(memory, "PROFILE", tmp_path / "profile.md")
    a, proj = kit([], Judge({}))
    a.meta["title"] = "Chat A"
    (tmp_path / "sessions/s2").mkdir()
    b = daemon.Session(a.d, {"id": "s2", "dir": str(proj), "title": "Chat B", "created": "2020-01-02T00:00:00"})
    a.d.sessions["s2"] = b
    sent = []
    for s in (a, b):
        memory.ensure_project(s.meta["dir"])
        s.save()

        async def submit(text, attachments=None, run=None, s=s):
            sent.append((s.id, text, [p.split("/")[-1] for p in attachments or []]))
            return 0
        s.submit = submit
        s.events.write_text(json.dumps({"ts": daemon.now(), "type": "user", "text": f"hello from {s.id}"}) + "\n"
                            + json.dumps({"ts": daemon.now(), "type": "turn_end", "stopReason": "end_turn", "seconds": 1}) + "\n")
    return a, b, sent


def opened(page, sid):  # noqa: F811
    page.evaluate("(id) => openSession(id)", sid)
    page.wait_for_function("(id) => state.current?.id === id && state.live", arg=sid)


def until(f):
    end = time.time() + 5
    while not f() and time.time() < end:
        time.sleep(.02)
    assert f()


def test_unsent_text_and_files_stay_with_their_chat(kit, serve, page, tmp_path, monkeypatch):  # noqa: F811
    a, b, sent = two(kit, tmp_path, monkeypatch)
    page.goto(serve(a.d))
    opened(page, "s1")
    page.locator("#input").fill("for chat A only")
    page.set_input_files("#file-input", [{"name": "a.txt", "mimeType": "text/plain", "buffer": b"a"}])
    page.locator("#chips .chip.ok").wait_for()
    page.locator("#c-goal").click()
    opened(page, "s2")
    assert page.locator("#input").input_value() == "" and page.locator("#chips .chip").count() == 0
    assert page.locator("#c-goal").get_attribute("aria-pressed") == "false"
    page.locator("#input").fill("for B")
    page.evaluate("goHome()")
    opened(page, "s1")
    assert page.locator("#input").input_value() == "for chat A only" and page.locator("#chips .chip-name").inner_text() == "a.txt"
    assert page.locator("#c-goal").get_attribute("aria-pressed") == "true"
    page.locator("#input").press("Enter")
    until(lambda: sent)
    assert sent == [("s1", "for chat A only", ["a.txt"])] and page.locator("#input").input_value() == ""
    opened(page, "s2")
    assert page.locator("#input").input_value() == "for B" and page.errors == []


def test_a_chat_that_loads_late_is_ignored(kit, serve, page, tmp_path, monkeypatch):  # noqa: F811
    a, b, _ = two(kit, tmp_path, monkeypatch)
    page.goto(serve(a.d))
    page.locator("#h-input").wait_for()
    for slow in ("**/sessions/s1/events*", "**/sessions/s1"):
        page.route(slow, lambda r: (time.sleep(.5), r.continue_()))
        page.evaluate("() => { openSession('s1'); setTimeout(() => openSession('s2'), 100); }")
        page.wait_for_function("(id) => state.current?.id === id && state.live", arg="s2")  # s2 must win; a fixed sleep raced on slow machines
        assert page.evaluate("state.current.id") == "s2"
        text = page.locator("#transcript").inner_text()
        assert "hello from s2" in text and "hello from s1" not in text
        page.unroute(slow)
    assert page.errors == []


def test_a_failed_file_holds_the_message(kit, serve, page, tmp_path, monkeypatch):  # noqa: F811
    a, b, sent = two(kit, tmp_path, monkeypatch)
    page.goto(serve(a.d))
    opened(page, "s1")
    monkeypatch.setattr(daemon, "ATTACH_MAX_FILE", 10)
    page.set_input_files("#file-input", [{"name": "big.pdf", "mimeType": "application/pdf", "buffer": b"x" * 100}])
    page.locator("#chips .chip.err").wait_for()
    page.locator("#input").fill("summarise it")
    page.locator("#input").press("Enter")
    assert "Not sent: big.pdf didn't upload" in page.locator("#c-note").inner_text()
    assert page.locator("#input").input_value() == "summarise it" and not sent
    monkeypatch.setattr(daemon, "ATTACH_MAX_FILE", 1000)
    page.get_by_role("button", name="Try again: big.pdf").click()
    page.locator("#chips .chip.ok").wait_for()
    assert page.locator("#c-note").is_hidden()
    page.locator("#input").press("Enter")
    until(lambda: sent)
    assert sent == [("s1", "summarise it", ["big.pdf"])] and page.errors == []


def test_enter_during_an_upload_sends_when_it_is_in(kit, serve, page, tmp_path, monkeypatch):  # noqa: F811
    a, b, sent = two(kit, tmp_path, monkeypatch)
    page.goto(serve(a.d))
    opened(page, "s1")
    held = []
    page.route("**/attachments", lambda r: held.append(r))
    page.set_input_files("#file-input", [{"name": "a.txt", "mimeType": "text/plain", "buffer": b"a"}])
    page.locator("#chips .chip.up").wait_for()
    page.locator("#input").fill("read it")
    page.locator("#input").press("Enter")
    assert "Sends as soon as the files have uploaded" in page.locator("#c-note").inner_text()
    page.get_by_role("button", name="Don't send yet").click()
    assert page.locator("#c-note").is_hidden()
    page.locator("#input").press("Enter")
    opened(page, "s2")  # it still goes to the chat it was written in
    page.locator("#input").fill("something else")
    assert held and not sent
    held[0].continue_()
    until(lambda: sent)
    assert sent == [("s1", "read it", ["a.txt"])] and page.locator("#input").input_value() == "something else" and page.errors == []


def test_a_message_that_could_not_be_sent_comes_back(kit, serve, page, tmp_path, monkeypatch):  # noqa: F811
    a, b, sent = two(kit, tmp_path, monkeypatch)
    page.goto(serve(a.d))
    opened(page, "s1")
    page.set_input_files("#file-input", [{"name": "a.txt", "mimeType": "text/plain", "buffer": b"a"}])
    page.locator("#chips .chip.ok").wait_for()
    page.route("**/prompt", lambda r: r.abort())
    page.locator("#input").fill("try me")
    page.locator("#input").press("Enter")
    page.locator(".notice.error").wait_for()
    assert page.locator("#input").input_value() == "try me" and page.locator("#chips .chip.ok").count() == 1 and page.errors == []


def remember(s, section, line):
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "remember", "arguments": {"section": section, "line": line}}}
    with ThreadPoolExecutor() as t:  # Playwright's own loop holds this thread
        return json.dumps(t.submit(lambda: asyncio.run(mcp_http.handle(s, call))).result())


def test_remember_card_and_settings(kit, serve, page, tmp_path, monkeypatch):  # noqa: F811
    a, b, _ = two(kit, tmp_path, monkeypatch)
    a.meta["chat"] = True
    url = serve(a.d)
    assert "not saved yet" in remember(a, "Facts", "The launch is called Blue Heron.") and "not saved yet" in remember(a, "profile", "Prefers tables.")
    page.goto(url)
    opened(page, "s1")
    cards = page.locator(".memory-card")
    assert cards.count() == 2 and "The launch is called Blue Heron." in cards.nth(0).inner_text()
    assert not memory.PROFILE.exists()
    cards.nth(0).get_by_role("button", name="Remember").click()
    cards.nth(0).get_by_text("Remembered", exact=True).wait_for()
    assert "Blue Heron" in memory.PROFILE.read_text() and "tables" not in memory.PROFILE.read_text()
    page.locator("#settings-btn").click()
    box = page.locator(".set-section", has=page.get_by_role("heading", name="Memory"))
    box.get_by_text("Waiting for your yes").wait_for()
    assert "The launch is called Blue Heron." in box.inner_text()
    box.get_by_role("button", name="Don't").click()
    box.get_by_text("Waiting for your yes").wait_for(state="detached")
    box.get_by_role("textbox").fill("I like short answers")
    box.get_by_role("button", name="Add").click()
    box.get_by_text("I like short answers").wait_for()
    forget = box.get_by_role("button", name="Forget: The launch is called Blue Heron.")
    forget.click()
    forget.click()
    box.get_by_text("The launch is called Blue Heron.").wait_for(state="detached")
    assert [x["line"] for x in memory.about()] == ["I like short answers"]
    opened(page, "s1")  # the cards show what was answered, here or in Settings
    page.locator(".memory-card").get_by_text("Not remembered").wait_for()
    assert cards.get_by_role("button").count() == 0 and page.errors == []
