"""Under the reply: what LumaCode checked, what is still wrong, and the running app with its buttons."""
from tests.test_composer import page, serve  # noqa: F401
from tests.test_pursue import Judge, kit  # noqa: F401
from tests.test_turn_ui import chat  # noqa: F401


def test_the_receipt(chat):  # noqa: F811
    for e in ({"type": "user", "text": "Make a page"}, {"type": "proof", "state": "looking", "files": ["a.html"]}):
        chat.evaluate("e => onEvent(e)", e)
    assert chat.locator(".checking").inner_text() == "Checking a.html"
    chat.evaluate("e => onEvent(e)", {"type": "proof", "state": "done", "pages": [
        {"name": "a.html", "path": "/p/a.html", "checked": "desktop, phone and 3 buttons pressed", "problems": []},
        {"name": "b.html", "path": "/p/b.html", "checked": "desktop, phone", "problems": ["<b>x</b> is cut off", "y"]},
        {"name": "sum.py", "note": "Not run since the last change: sum.py."}]})
    assert chat.locator(".checking").count() == 0
    assert chat.locator(".proof.ok").inner_text() == "Checked a.html (desktop, phone and 3 buttons pressed): nothing wrong found."
    assert chat.locator(".proof.bad summary").inner_text() == "b.html still has 2 problems (desktop, phone)"
    assert chat.locator("div.proof.bad").inner_text() == "Not run since the last change: sum.py."
    chat.locator(".proof.bad summary").click()
    assert chat.locator(".proof.bad li").first.inner_text() == "<b>x</b> is cut off"  # words, never markup


def test_the_app_card(chat):  # noqa: F811
    chat.evaluate("() => { window.asked = []; api = async (m, p, b) => { asked.push([p, b.do]); return {} } }")
    for e in ({"type": "app", "state": "running", "url": "http://localhost:5173/", "command": "npm run dev"}, {"type": "turn_end", "stopReason": "end_turn", "seconds": 3}):
        chat.evaluate("e => onEvent(e)", e)
    card = chat.locator(".app-card")
    assert "Your app is running" in card.inner_text() and "localhost:5173" in card.inner_text()
    card.get_by_role("button", name="Stop").click()
    chat.evaluate("e => onEvent(e)", {"type": "app", "state": "stopped", "command": "npm run dev"})
    assert "stopped" in card.inner_text() and card.get_by_role("button", name="Stop").count() == 0
    card.get_by_role("button", name="Start and open").click()
    assert chat.evaluate("asked") == [["/sessions/x/app", "stop"], ["/sessions/x/app", "open"]] and card.count() == 1


def test_the_pane_says_what_it_cant_show(chat):  # noqa: F811
    chat.evaluate("""() => { window.asked = []; api = async (m, p, b) => { asked.push([p, b.do]); return {} };
        pv.items = [{ path: '/p/index.html', kind: 'html', ts: '1' }]; pvSelect('/p/index.html') }""")
    assert chat.locator(".pv-app").count() == 0  # a page that needs no server needs no words
    chat.evaluate("e => onEvent(e)", {"type": "app", "state": "stopped", "command": "npm run dev"})
    chat.evaluate("() => { $('pv-body').closest('[hidden]')?.removeAttribute('hidden'); setPreviewOpen(true); pvSelect('/p/index.html') }")
    chat.get_by_role("button", name="Open the app").click()
    assert chat.evaluate("asked") == [["/sessions/x/app", "open"]] and chat.locator("#pv-body iframe").count() == 1
