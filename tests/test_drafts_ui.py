"""Draft cards and formatted copy, in a real browser."""
import json

from tests.test_composer import page, serve  # noqa: F401  (fixtures)
from tests.test_pursue import Judge, kit  # noqa: F401

MAIL = "Hi Sam,\n\nTwo things by **Thursday 12 March**:\n\n- the file\n- the [plan](https://x.org/plan)\n\n| Item | Cost |\n|---|---|\n| Bus | 40 |\n\nThanks,\nAda"
REPLY = "Draft saved.\n\nHi Sam,\n\nTwo things by Thursday 12 March:\n\n- the file\n- the plan\n\nThanks,\nAda\n\nTell me if the date should move."


def open_chat(kit, serve, page):  # noqa: F811
    s, _ = kit([], Judge({}))
    page.goto(serve(s.d))
    page.evaluate("openSession('s1')")
    page.wait_for_function("!document.getElementById('input').disabled")


def ev(page, **data):  # noqa: F811
    page.evaluate("(e) => onEvent(e)", data)


def card(page, v=1, text=MAIL, **more):  # noqa: F811
    ev(page, type="draft", id="d1", v=v, format="email", title="", subject="Q3 file", to="Sam", cc="", text=text, words=17, notes=[], **more)


def say(page, text):  # noqa: F811
    ev(page, type="update", update={"sessionUpdate": "agent_message_chunk", "content": {"text": text}})


def copied(page, button):  # noqa: F811
    """What a click puts on the clipboard, read by a later listener on the same event."""
    page.evaluate("""() => { window.got = null; const set = DataTransfer.prototype.setData;
        DataTransfer.prototype.setData = function (t, d) { (window.got ||= {})[t] = d; return set.call(this, t, d); }; }""")
    page.locator(button).last.click()
    page.wait_for_function("window.got")
    return page.evaluate("window.got")


def test_the_card_and_what_it_copies(kit, serve, page):  # noqa: F811
    open_chat(kit, serve, page)
    card(page)
    c = page.locator(".draft-card")
    assert "Q3 file" in c.inner_text() and "Sam" in c.inner_text() and "17 words" in c.inner_text()
    assert page.locator(".dr-body p").last.inner_html().replace("\n", "") == "Thanks,<br>Ada"
    got = copied(page, ".dr-copy")
    html, text = got["text/html"], got["text/plain"]
    assert "<strong>Thursday 12 March</strong>" in html and "border:1px solid #999" in html and "Calibri" in html
    assert html.count("color:#000") >= 2, "without a colour, a Mac in dark mode pastes white text"
    assert "class=" not in html and html.count("color:") == html.count("color:#000") and "background" not in html and "Q3 file" not in html and "17 words" not in html
    assert text == ("Hi Sam,\n\nTwo things by Thursday 12 March:\n\n• the file\n• the plan (https://x.org/plan)\n\n"
                    "Item\tCost\nBus\t40\n\nThanks,\nAda")
    assert page.locator(".dr-copy").inner_text().strip() == "Copied"
    assert copied(page, ".dr-plain") == {"text/plain": text}
    assert copied(page, "[aria-label='Copy subject']") == {"text/plain": "Q3 file"}
    assert page.errors == []


def test_a_message_takes_the_font_of_where_it_is_pasted(kit, serve, page):  # noqa: F811
    open_chat(kit, serve, page)
    ev(page, type="draft", id="d1", v=1, format="message", title="", subject="", to="Lee", cc="", text="Ship it **today**.", words=3, notes=["stock phrase: 'x'"])
    assert "font-family" not in copied(page, ".dr-copy")["text/html"]
    assert "stock phrase" in page.locator(".dr-foot .chip").inner_text() and not page.locator(".dr-row").count()


def test_versions_share_one_card(kit, serve, page):  # noqa: F811
    open_chat(kit, serve, page)
    ev(page, type="user", text="write it")
    card(page)
    card(page, v=2, text="Hi Sam,\n\nShorter.")
    assert page.locator(".draft-card").count() == 1 and "Version 2" in page.locator(".draft-card").inner_text()
    ev(page, type="turn_end", stopReason="end_turn", seconds=1)
    ev(page, type="user", text="format it")
    card(page, v=3, text="Hi Sam,\n\n**Shorter.**")
    assert page.locator(".draft-card:visible").count() == 1 and "Version 3" in page.locator(".draft-card:visible").inner_text()
    assert page.locator(".draft-old > summary").inner_text() == "Earlier version: Q3 file"
    assert page.locator("#transcript > .msg").last.get_attribute("data-draft") == "d1"


def test_the_reply_does_not_say_the_draft_again(kit, serve, page):  # noqa: F811
    open_chat(kit, serve, page)
    ev(page, type="user", text="write it")
    card(page)
    say(page, REPLY)
    ev(page, type="turn_end", stopReason="end_turn", seconds=1)
    said = page.locator(".msg.assistant").inner_text()
    assert "Two things" not in said and "Thanks" not in said and "Hi Sam" not in said and "Tell me if the date should move." in said
    ev(page, type="user", text="why Thursday?")
    say(page, "Hi Sam,\n\nTwo things by Thursday 12 March:\n\nis what you wrote.")  # no draft in this turn: nothing is touched
    ev(page, type="turn_end", stopReason="end_turn", seconds=1)
    assert "Two things by Thursday" in page.locator(".msg.assistant").last.inner_text()


def test_a_reply_can_be_copied_with_its_formatting(kit, serve, page):  # noqa: F811
    open_chat(kit, serve, page)
    ev(page, type="user", text="compare them")
    say(page, "**Take the bus.**\n\n1. It's cheap\n2. It's quick")
    assert not page.locator(".msg-acts").count()
    ev(page, type="turn_end", stopReason="end_turn", seconds=1)
    got = copied(page, "[aria-label='Copy reply']")
    assert "<strong>Take the bus.</strong>" in got["text/html"] and "font-family" not in got["text/html"]
    assert got["text/plain"] == "Take the bus.\n\n1. It's cheap\n2. It's quick"


def test_an_old_email_event_still_shows(kit, serve, page):  # noqa: F811
    open_chat(kit, serve, page)
    ev(page, type="email", subject="Old one", to="Sam", body_md="Hi Sam,\n\nHello.", html="", path="/p/emails/x.md", words=3, issues=[])
    assert "Old one" in page.locator(".draft-card").inner_text()
    assert json.dumps(page.errors) == "[]"
