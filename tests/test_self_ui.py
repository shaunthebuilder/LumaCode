"""LumaCode Self-Improvement in a real browser: the pinned row, the page, and the reload when the interface changed."""
import pytest

from tests.test_composer import page, serve  # noqa: F401  (fixtures)
from tests.test_pursue import Judge, kit  # noqa: F401  (kit is a fixture)

STUB = """() => {
  const row = (id, n, more) => ({ id, dir: "/x/Alpha", title: "Task " + id, status: "idle", created: new Date(Date.now() - n * 60000).toISOString(), ...more });
  window.rows = [row("a1", 1), row("c1", 2, { chat: true }), ...[1, 2, 3, 4, 5].map((n) => row("s" + n, 10 + n, { self: true, chat: n % 2 > 0, dir: "/x/Self" }))];
  window.part = { on: true, mode: "nights", awake: false, state: "working", line: "Working on one idea.", questions: 2, ui: "v1" };
  const idea = (n, more) => ({ id: "i" + n, title: "Idea " + n, area: "ux", why: "Because " + n, source: "model", links: [], next: false, ...more });
  const q = (n) => ({ id: "q" + n, title: "Question " + n, area: "ux", text: "Keep it?", why: "It's a matter of taste.", yes: "It stays.", no: "It goes.",
    made: true, shots: [{ name: "q-before.png", label: "Before" }, { name: "q-after.png", label: "After" }], chat: "s1", files: ["ui/app.css"], lines: 12, created: 1,
    ...(n === 1 && { advice: { answer: "yes", sure: "fairly sure", why: "Only explanations were added.", risk: "Nothing you'd notice.", facts: ["It's built and passed every check."] } }) });
  const now = Date.now() / 1000;
  window.page = { on: true, mode: "nights", effort: "xhigh", effort_default: "high", gates: { power: true, awake: false, busy: false, away_min: 10 }, run: null,
    plan: [[now + 3600, now + 7 * 3600]], worked: [[now - 9 * 3600, now - 3 * 3600]],
    log: [["live", 8], ["live", 7], ["asked", 6], ["dropped", 5], ["dropped", 4], ["dropped", 3.5]].map(([kind, h]) => ({ t: now - h * 3600, kind, title: kind })),
    state: "working", line: "Working on one idea.", now: { title: "Faster start", area: "ux", stage: "Building", step: 3, steps: 5, since: 1, chat: "s1" },
    window: { from: "23:00", to: "05:00" }, folder: "/x", questions: [q(1), q(2)],
    changes: [1, 2, 3, 4, 5, 6, 7, 8].map((n) => ({ id: "c" + n, title: "Change " + n, area: "ux", what: "", about: "About " + n, proof: "Two tests prove it.",
      measures: [{ name: "First word", before: "3.0 s", after: "2.4 s" }], state: n === 8 ? "undone" : n === 7 ? "returned" : "live", landed: 1765000000 + n * 86400, chat: "", shots: [] })),
    ideas: [idea(1, { next: true }), idea(2, { source: "web", links: ["https://www.example.com/a", "javascript:alert(1)"] }), idea(3), idea(4), idea(5), idea(6)],
    dropped: [{ id: "d1", title: "Old idea", area: "ux", why: "No gain.", ts: 1 }],
    areas: [{ id: "ux", name: "Ease of use", goal: "Fewer clicks", live: 2, tried: 5, lessons: 3, minutes: 80 }, { id: "speed", name: "Speed", goal: "Faster", live: 0, tried: 0, lessons: 0, minutes: 5 }],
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
    if (path === "/self" && body.mode) { page.mode = body.mode; page.line = "Mode " + body.mode; page.plan = { off: [], nights: [[now + 3600, now + 7 * 3600]], anytime: [[now, now + 86400]] }[body.mode]; }
    if (path === "/self" && body.effort) page.effort = body.effort;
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
    assert "It stays." in cards.first.locator(".self-answers").inner_text()
    cards.first.get_by_role("button", name="Add a note").click()
    cards.first.get_by_label("Add a note (optional)").fill("Only on the home screen")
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
    assert rows.count() == 6 and "About 6" in rows.nth(2).inner_text() and "First word" not in rows.nth(2).inner_text()
    details = rows.nth(2).get_by_role("button", name="Details")
    details.click()
    assert "First word: 3.0 s to 2.4 s" in rows.nth(2).inner_text() and "Ease of use" in rows.nth(2).inner_text()
    assert details.get_attribute("aria-expanded") == "true" and details.evaluate("e => e === document.activeElement")
    assert section(opened, "What changed").locator(".self-day").count() == 6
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
    assert "Ease of use, from the web: example.com" in box.inner_text()
    rows = opened.locator(".self-areas tbody tr")
    assert "1 h 20 min" in rows.first.inner_text() and "2 of 5 kept" in rows.first.inner_text() and "kept" not in rows.nth(1).inner_text()
    opened.get_by_role("button", name="3 lessons").click()
    assert opened.locator(".self-lesson strong").inner_text() == "Short"


def test_a_redraw_keeps_text_focus_scroll_and_what_is_open(opened):
    opened.wait_for_function("() => Object.keys(si.sizes).length === 2")  # the pictures have their size, so nothing moves under the click
    opened.locator(".self-fold summary", has_text="Tried and not kept (1)").click()
    opened.wait_for_function("() => si.open.has('dropped')")
    note = opened.locator(".self-q").nth(1).get_by_label("Add a note (optional)")
    assert note.is_hidden() and opened.locator(".self-q").first.get_by_text("matter of taste").count() == 0
    opened.locator(".self-q").nth(1).get_by_role("button", name="Add a note").click()
    assert note.evaluate("e => e === document.activeElement")
    note.fill("half a tho")
    box = opened.get_by_label("What should it improve?")
    box.fill("half an idea")
    opened.evaluate("""() => { document.activeElement.setSelectionRange(4, 4); $("panel").scrollTop = 300;
      window.old = document.activeElement; page.now = null; page.line = "Now testing."; beat({ line: "Now testing." }); }""")
    opened.get_by_text("Now testing.").wait_for()
    assert not opened.evaluate("old.isConnected")
    assert box.input_value() == "half an idea" and note.is_visible() and note.input_value() == "half a tho"
    assert box.evaluate("e => [e === document.activeElement, e.selectionStart]") == [True, 4]
    assert opened.evaluate("$('panel').scrollTop") == 300
    assert opened.locator(".self-fold").evaluate("e => e.open")


def test_the_mode_is_chosen_by_click_and_by_arrow_key(opened):
    assert opened.locator(".self-line").inner_text() == "Working. It steps aside as soon as you touch the Mac."  # the title is right below
    opened.evaluate("page.now = null")
    group = opened.get_by_role("radiogroup", name="When it works")
    on = lambda: group.locator('[aria-checked="true"]')  # noqa: E731
    assert on().inner_text() == "Nights" and group.locator('[tabindex="0"]').count() == 1
    for name, mode in (("Off", "off"), ("Nights", "nights"), ("Any time", "anytime")):
        group.get_by_role("radio", name=name).click()
        opened.get_by_text("Mode " + mode, exact=True).wait_for()
    opened.keyboard.press("ArrowLeft")
    opened.get_by_text("Mode nights", exact=True).wait_for()
    assert on().inner_text() == "Nights" and on().evaluate("e => e === document.activeElement")
    opened.keyboard.press("ArrowLeft")
    opened.get_by_text("Mode off", exact=True).wait_for()
    opened.keyboard.press("ArrowLeft")  # round to the other end
    opened.get_by_text("Mode anytime", exact=True).wait_for()
    assert calls(opened) == [["POST", "/self", {"mode": m}] for m in ("off", "nights", "anytime", "nights", "off", "anytime")]


def test_effort_is_chosen_in_every_mode(opened):
    opened.evaluate("page.mode = 'off'; selfLoad()")
    opened.locator(".self-gates").wait_for(state="detached")
    group = opened.get_by_role("radiogroup", name="Effort")
    group.get_by_role("radio", name="Default (High)").click()
    opened.wait_for_function("() => document.activeElement.dataset.k === 'effort:default' && document.activeElement.ariaChecked === 'true'")
    assert calls(opened) == [["POST", "/self", {"effort": "default"}]]


def test_the_conditions_say_why_it_waits(opened):
    gates = opened.locator(".self-gates li")
    assert gates.all_inner_texts() == ["Plugged in", "Mac can sleep"] and gates.first.get_attribute("class") == "met"
    opened.evaluate("page.gates = { power: false, awake: true, busy: true, away_min: 5 }; selfLoad()")
    opened.get_by_text("Not plugged in").wait_for()
    assert gates.all_inner_texts() == ["Not plugged in", "Mac kept awake while the lid is open", "Your own task is running"]
    assert gates.evaluate_all("els => els.map(e => e.className)") == ["wait", "met", "wait"]
    opened.evaluate("delete page.gates; delete page.log; delete page.plan; delete page.worked; selfLoad()")  # a server from before these
    gates.first.wait_for(state="detached")
    assert opened.locator(".self-strip").count() == 0 and opened.locator(".self-lead").count() == 1


def test_the_strip_shows_the_record_and_the_plan(opened):
    strip = opened.locator(".self-strip")
    where = """e => { const s = e.getBoundingClientRect(), line = s.top + 58, now = e.querySelector(".self-nowline").getBoundingClientRect().left;
      return [...e.querySelectorAll(".self-tick")].map(t => { const r = t.getBoundingClientRect(); return [t.className.split(" ")[1], r.bottom <= line ? "above" : r.top >= line ? "below" : "on", r.left < now]; }); }"""
    assert strip.evaluate(where) == [["live", "above", True]] * 2 + [["asked", "above", True]] + [["dropped", "below", True]] * 3
    assert opened.locator(".self-key li").all_inner_texts() == ["2 went live", "1 needs your answer", "3 not kept", "May work"]
    assert "2 went live, 1 needs your answer, 3 not kept. It may work from" in strip.get_attribute("aria-label")
    plan = opened.locator(".self-plan")
    width = plan.evaluate("e => e.getBoundingClientRect().width")
    night = opened.evaluate("""() => { const n = Date.now() / 1000, to = selfNext("05:00", n), from = selfNext("23:00", n); return [from < to ? from : n, to]; }""")
    opened.evaluate("n => { page.plan = [n]; page.gates.power = false; return selfLoad(); }", night)
    opened.get_by_text("May work once plugged in", exact=True).wait_for()
    assert "once plugged in" in strip.get_attribute("aria-label") and plan.evaluate("e => getComputedStyle(e).borderStyle") == "dashed"
    opened.wait_for_timeout(450)  # the band has its new shape
    assert 0 < plan.evaluate("e => parseFloat(e.style.width)") and plan.evaluate("e => parseFloat(e.style.left) + parseFloat(e.style.width)") < 100
    at = opened.locator(".self-nowline").evaluate("e => parseFloat(e.style.left)")
    opened.evaluate("page.gates.power = true")
    opened.get_by_role("radio", name="Any time").click()
    opened.wait_for_function("w => document.querySelector('.self-plan').getBoundingClientRect().width > w", arg=width)
    assert abs(opened.locator(".self-nowline").evaluate("e => parseFloat(e.style.left)") - at) < .5  # the scale stays put
    opened.get_by_role("radio", name="Off", exact=True).click()
    opened.wait_for_function("() => !document.querySelector('.self-plan')")
    assert opened.locator(".self-tick").count() == 6 and opened.locator(".self-key li").count() == 3


def test_the_report_says_what_came_of_it(opened):
    lead = opened.locator(".self-lead")
    assert lead.inner_text().endswith("2 questions are waiting for you.")
    assert "Building, step 3 of 5" in opened.locator(".self-now").inner_text()
    opened.evaluate("page.run = { started: Date.now() / 1000 - 60, tried: 1, landed: 1, asked: 0, dropped: 0 }; page.questions.pop(); page.now.steps = 1; selfLoad()")
    opened.wait_for_function("() => /^Since .* [ap]m, 1 change went live\\. 1 question is waiting for you\\.$/.test(document.querySelector('.self-lead').textContent)")
    assert opened.locator(".self-steps").count() == 0 and "Building" in opened.locator(".self-now").inner_text()
    opened.evaluate("page.run = null; page.nights = []; page.questions = []; selfLoad()")
    opened.get_by_text("It hasn't worked yet.").wait_for()
    when = opened.evaluate("""() => { const at = (day, h) => { const d = new Date(); d.setHours(h, 0, 0, 0); d.setDate(d.getDate() - day); return d / 1000; };
      const real = Date, noon = new Date().setHours(12, 0, 0, 0);
      window.Date = class extends real { constructor(...a) { super(...(a.length ? a : [noon])); } };
      try { return [selfWhen(at(1, 23)), selfWhen(at(0, 2)), selfWhen(at(0, 9)), selfWhen(at(1, 14)), selfWhen(at(3, 14)).slice(0, 3)]; } finally { window.Date = real; } }""")
    assert when == ["last night", "last night", "this morning", "yesterday", "on "]


def test_any_time_shows_in_the_sidebar_and_the_palette_changes_it(ui):
    ui.evaluate("beat({ mode: 'anytime', awake: true, state: 'waiting' })")
    link = ui.locator(".self-link")
    assert "Any time" in link.inner_text() and link.get_attribute("aria-label") == "Self-Improvement, any time, 2 questions for you"
    assert link.evaluate("e => [e.scrollWidth <= e.clientWidth, e.clientHeight < 40]") == [True, True]  # on one line, with the badge inside
    ui.evaluate("beat({ mode: 'anytime', awake: true })")
    assert "Any time" not in link.inner_text() and link.get_attribute("aria-label") == "Self-Improvement, any time, working, 2 questions for you"
    assert ui.evaluate("selfPalette().map(x => x.label)") == ["Open Self-Improvement", "Set Self-Improvement to nights only", "Set Self-Improvement to off"]
    ui.evaluate("beat()")
    assert "Any time" not in link.inner_text()
    ui.keyboard.press("Meta+k")
    ui.locator("#pal-input").fill("improvement to any")
    ui.keyboard.press("Enter")
    ui.get_by_text("Self-Improvement works any time").wait_for()
    assert [c for c in calls(ui) if c[0] == "POST"] == [["POST", "/self", {"mode": "anytime"}]]


def test_it_fits_a_narrow_window_and_the_palette_opens_it(ui):
    ui.evaluate("beat()")
    ui.set_viewport_size({"width": 420, "height": 800})
    ui.keyboard.press("Meta+k")
    for word in ("self", "improve", "self-improvement", "self-impr"):
        ui.locator("#pal-input").fill(word)
        first = ui.locator("#pal-list li").first
        assert first.locator(".pal-label").inner_text() == "Open Self-Improvement" and first.get_attribute("aria-selected") == "true"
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


def test_a_question_shows_its_recommendation_next_to_the_answer(opened):
    cards = opened.locator(".self-q")
    advice = cards.nth(0).locator(".self-advice")
    assert advice.locator("b").inner_text() == "Recommended: Yes, fairly sure."
    text = advice.inner_text()
    assert "Only explanations were added." in text and "If you say yes, the worst case: Nothing you'd notice." in text and "It's built and passed every check." in text
    rows = cards.nth(0).locator(".self-answers p")
    assert rows.nth(0).inner_text().startswith("Recommended") and rows.nth(1).inner_text() == "It goes."
    assert cards.nth(1).locator(".self-advice, .self-rec").count() == 0
    assert cards.nth(1).locator(".self-noadvice").count() == 1 and cards.nth(0).locator(".self-noadvice").count() == 0
