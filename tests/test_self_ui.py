"""LumaCode Self-Improvement in a real browser: the pinned row, the page, and the reload when the interface changed."""
import pytest

from tests.test_composer import page, serve  # noqa: F401  (fixtures)
from tests.test_pursue import Judge, kit  # noqa: F401  (kit is a fixture)

STUB = """() => {
  const row = (id, n, more) => ({ id, dir: "/x/Alpha", title: "Task " + id, status: "idle", created: new Date(Date.now() - n * 60000).toISOString(), ...more });
  window.rows = [row("a1", 1), row("c1", 2, { chat: true }), ...[1, 2, 3, 4, 5].map((n) => row("s" + n, 10 + n, { self: true, chat: n % 2 > 0, dir: "/x/Self" }))];
  window.part = { on: true, state: "working", line: "Working on one idea.", questions: 2, ui: "v1" };
  const idea = (n, more) => ({ id: "i" + n, title: "Idea " + n, area: "ux", why: "Because " + n, source: "model", links: [], next: false, ...more });
  const q = (n) => ({ id: "q" + n, title: "Question " + n, area: "ux", text: "Keep it?", why: "It's a matter of taste.", yes: "It stays.", no: "It goes.",
    made: true, shots: [{ name: "q-before.png", label: "Before" }, { name: "q-after.png", label: "After" }], chat: "s1", files: ["ui/app.css"], lines: 12, created: 1 });
  window.page = { on: true, state: "working", line: "Working on one idea.", now: { title: "Faster start", area: "ux", stage: "Building", step: 3, steps: 5, since: 1, chat: "s1" },
    window: { from: "23:00", to: "05:00" }, folder: "/x", questions: [q(1), q(2)],
    changes: [1, 2, 3, 4, 5, 6, 7, 8].map((n) => ({ id: "c" + n, title: "Change " + n, area: "ux", what: "", proof: "Two tests prove it.",
      measures: [{ name: "First word", before: "3.0 s", after: "2.4 s" }], state: n === 8 ? "undone" : n === 7 ? "returned" : "live", landed: 1765000000 + n * 86400, chat: "", shots: [] })),
    ideas: [idea(1, { next: true }), idea(2, { source: "web", links: ["https://www.example.com/a", "javascript:alert(1)"] }), idea(3), idea(4), idea(5), idea(6)],
    dropped: [{ id: "d1", title: "Old idea", area: "ux", why: "No gain.", ts: 1 }],
    areas: [{ id: "ux", name: "Ease of use", goal: "Fewer clicks", live: 2, tried: 5, lessons: 3 }, { id: "speed", name: "Speed", goal: "Faster", live: 0, tried: 0, lessons: 0 }],
    nights: [{ started: 1765000000, ended: 1, tried: 1, landed: 1, asked: 0, dropped: 0, line: "One change stayed." }] };
  window.calls = [];
  window.api = async (method, path, body) => {
    if (path.startsWith("/pulse")) return new Promise(() => {});
    if (method === "GET" && path === "/self") return structuredClone(page);
    if (path === "/self/lessons/ux") return { name: "Ease of use", text: "**Short** labels win." };
    if (path === "/wake") return { ok: true };
    calls.push([method, path, JSON.parse(JSON.stringify(body ?? null))]);
    if (path.startsWith("/self/questions/")) page.questions = page.questions.filter((x) => !path.endsWith(x.id));
    if (path === "/self/ideas") page.ideas.unshift(idea(9, { title: body.text, source: "you" }));
    if (path === "/self") { page.on = body.on; page.line = body.on ? "On." : "It's off."; }
    return { ok: true };
  };
  const real = window.fetch, png = Uint8Array.from(atob("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="), (c) => c.charCodeAt(0));
  window.shotTokens = [];
  window.fetch = async (u, o) => String(u).startsWith("/self/shots/") ? (shotTokens.push(o.headers["X-Luma-Token"]), new Response(png, { headers: { "Content-Type": "image/png" } })) : real(u, o);
  window.beat = (more) => show({ sessions: [], gone: [], self: { ...part, ...more } });
  show({ all: true, sessions: structuredClone(rows), gone: [] });
}"""


@pytest.fixture
def ui(kit, serve, page):  # noqa: F811
    s, _ = kit([], Judge({}))
    page.goto(serve(s.d))
    page.locator("#session-list .project").first.wait_for()
    # Whatever the real server's pulse already said about this feature is forgotten, so each test starts the same.
    page.evaluate("() => { si.pulse = null; si.ui = null; }")
    page.evaluate(STUB)
    yield page
    assert page.errors == []


@pytest.fixture
def opened(ui):
    ui.evaluate("beat()")
    ui.locator(".self-link").click()
    ui.locator(".self-q").first.wait_for()
    return ui


def section(p, title):
    return p.locator(".self-section", has=p.get_by_role("heading", name=title, exact=True))


def calls(p):
    return p.evaluate("calls")


def test_the_row_is_pinned_and_counts_questions(ui):
    link = ui.locator(".self-link")
    assert link.count() == 0  # a server without the feature
    ui.evaluate("beat()")
    assert ui.evaluate("$('session-list').firstElementChild.classList.contains('self-link')")
    assert link.locator(".badge").inner_text() == "2" and link.locator(".self-dot").count() == 1
    ui.evaluate("beat({ state: 'waiting', questions: 0 })")
    assert link.locator(".badge").count() == 0 and link.locator(".self-dot").count() == 0
    ui.evaluate("""() => { for (let i = 0; i < 60; i++) rows.push({ ...rows[1], id: "x" + i });
      sideState.more.chats = true; show({ all: true, sessions: rows, gone: [] }); $("sidebar").scrollTop = 600; }""")
    assert ui.evaluate("$('sidebar').scrollTop") == 600
    assert ui.evaluate("document.querySelector('.self-link').getBoundingClientRect().top - $('sidebar').getBoundingClientRect().top") == 0


def test_its_chats_are_listed_only_under_the_row(ui):
    ui.evaluate("beat()")
    mine = ui.locator('#session-list [data-sid^="s"]')
    assert mine.count() == 0 and ui.locator("#session-list .pn").all_inner_texts() == ["Chats", "Alpha"]
    ui.evaluate("folderMenu(true)")
    assert "Self" not in ui.locator("#h-dir-menu").inner_text()
    ui.evaluate("folderMenu(false)")
    ui.locator(".self-link").click()
    assert mine.evaluate_all("els => els.map(e => e.dataset.sid)") == ["s1", "s2", "s3"]
    ui.locator("#session-list").get_by_role("button", name="Show 2 more").click()
    assert mine.count() == 5
    ui.evaluate("goHome()")
    assert mine.count() == 0


def test_an_answer_is_sent_and_the_card_leaves(opened):
    cards = opened.locator(".self-q")
    assert cards.count() == 2
    opened.wait_for_function("() => document.querySelectorAll('.self-q img[src^=\"blob:\"]').length === 4")
    assert set(opened.evaluate("shotTokens")) == {"t"}
    opened.get_by_role("button", name="Enlarge: Before").first.click()
    opened.get_by_role("dialog", name="Before").get_by_role("button", name="Close").click()
    cards.first.get_by_label("Add a note").fill("Only on the home screen")
    cards.first.get_by_role("button", name="Yes", exact=True).click()
    opened.wait_for_function("() => document.querySelectorAll('.self-q').length === 1")
    cards.first.get_by_role("button", name="No", exact=True).click()
    opened.wait_for_function("() => document.querySelectorAll('.self-q').length === 0")
    assert calls(opened) == [["POST", "/self/questions/q1", {"answer": "yes", "note": "Only on the home screen"}],
                             ["POST", "/self/questions/q2", {"answer": "no", "note": ""}]]
    assert "Answered yes: Question 1" in opened.locator("#toasts").inner_text()
    assert section(opened, "Questions for you").count() == 0


def test_undo_needs_two_clicks(opened):
    rows = section(opened, "What changed").locator(".self-item")
    assert rows.count() == 6 and "First word 3.0 s → 2.4 s" in rows.nth(2).inner_text()
    assert "Undone" in rows.nth(0).inner_text() and "Taken back: it didn't start" in rows.nth(1).inner_text()
    rows.nth(2).get_by_role("button", name="Undo", exact=True).click()
    assert calls(opened) == []
    rows.nth(2).get_by_role("button", name="Really undo?").click()
    opened.wait_for_function("() => calls.length === 1")
    assert calls(opened) == [["POST", "/self/changes/c6/undo", None]]


def test_ideas_lessons_and_dropped(opened):
    box = section(opened, "Next up")
    assert box.locator(".self-item").count() == 5 and box.locator(".self-next").count() == 1
    assert box.locator("a").evaluate_all("els => els.map(e => e.href)") == ["https://www.example.com/a"]
    box.get_by_label("What should it improve?").fill("Open faster")
    opened.keyboard.press("Enter")
    box.get_by_text("Open faster").wait_for()
    assert box.get_by_label("What should it improve?").input_value() == ""
    box.locator('[data-id="i3"]').get_by_role("button", name="Do next").click()
    opened.wait_for_function("() => calls.length === 2")
    assert calls(opened) == [["POST", "/self/ideas", {"text": "Open faster"}], ["POST", "/self/ideas/i3", {"do": "next"}]]
    assert opened.get_by_role("button", name="What it learned").count() == 1
    opened.get_by_role("button", name="What it learned").click()
    assert opened.locator(".self-lesson strong").inner_text() == "Short"


def test_a_redraw_keeps_text_focus_scroll_and_what_is_open(opened):
    opened.wait_for_function("() => Object.keys(si.sizes).length === 2")  # the pictures have their size, so nothing moves under the click
    opened.locator(".self-dropped summary").click()
    opened.wait_for_function("() => si.open.has('dropped')")
    opened.locator(".self-q").nth(1).get_by_label("Add a note").fill("half a tho")
    box = opened.get_by_label("What should it improve?")
    box.fill("half an idea")
    opened.evaluate("""() => { document.activeElement.setSelectionRange(4, 4); $("panel").scrollTop = 300;
      window.old = document.activeElement; page.line = "Now testing."; beat({ line: "Now testing." }); }""")
    opened.get_by_text("Now testing.").wait_for()
    assert not opened.evaluate("old.isConnected")
    assert box.input_value() == "half an idea" and opened.locator(".self-q").nth(1).get_by_label("Add a note").input_value() == "half a tho"
    assert box.evaluate("e => [e === document.activeElement, e.selectionStart]") == [True, 4]
    assert opened.evaluate("$('panel').scrollTop") == 300
    assert opened.locator(".self-dropped").evaluate("e => e.open")


def test_on_and_off_and_before_the_first_night(opened):
    sw = opened.get_by_role("switch", name="Self-Improvement")
    assert sw.get_attribute("aria-checked") == "true" and "step 3 of 5" in opened.locator(".self-now").inner_text()
    opened.evaluate("page.nights = []")
    sw.click()
    opened.get_by_text("It's off.").wait_for()
    assert calls(opened) == [["POST", "/self", {"on": False}]] and sw.get_attribute("aria-checked") == "false"
    sw.click()
    opened.get_by_text("It starts at 11 pm, if the Mac is plugged in with the lid open. Until then, tell it what bothers you most.").wait_for()


def test_it_fits_a_narrow_window_and_the_palette_opens_it(ui):
    ui.evaluate("beat()")
    ui.set_viewport_size({"width": 420, "height": 800})
    ui.keyboard.press("Meta+k")
    ui.locator("#pal-input").fill("self-impr")
    ui.keyboard.press("Enter")
    ui.locator(".self-q").first.wait_for()
    assert ui.evaluate("$('panel').scrollWidth - $('panel').clientWidth") <= 0


def test_a_new_interface_reloads_the_page_only_when_it_is_safe(opened):
    def beat(js=""):
        opened.evaluate(f"() => {{ {js}; beat({{ ui: 'v2' }}); }}")
        opened.wait_for_timeout(250)
        return opened.evaluate("!window.calls")  # the stub is gone once the page has reloaded
    opened.evaluate("beat()")
    box = opened.get_by_label("What should it improve?")
    box.fill("unsent")
    assert not beat()
    box.fill("")
    assert not beat("$('input').value = 'unsent'")
    assert not beat("$('input').value = ''; $('h-input').value = 'unsent'")
    assert not beat("$('h-input').value = ''; $('palette').showModal()")
    assert not beat("$('palette').close(); state.running = true")
    with opened.expect_navigation():
        opened.evaluate("() => { state.running = false; show({ sessions: [], gone: [] }); }")  # a pulse with no news of its own
    opened.locator("#session-list .project").first.wait_for()
    assert opened.locator("#notoken").is_hidden() and opened.evaluate("TOKEN") == "t"
