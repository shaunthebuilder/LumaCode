"""The sidebar in a real browser: chats apart from projects, and a project's + button, menu, delete and undo."""
import re

import pytest

from lumacode import daemon
from tests.test_composer import page, serve  # noqa: F401  (fixtures)
from tests.test_pursue import Judge, kit  # noqa: F401  (kit is a fixture)

HIDDEN = "/x/.hidden/chats/c1"
STUB = """(hidden) => {
  const row = (id, dir, n, more) => ({ id, dir, title: "Task " + id, status: "idle", created: new Date(Date.now() - n * 60000).toISOString(), ...more });
  window.rows = [row("a1", "/x/Alpha", 1), row("a2", "/x/Alpha", 2), row("b1", "/x/Beta", 3),
    ...[1, 2, 3, 4, 5, 6].map((n) => row("c" + n, hidden.replace("c1", "c" + n), 10 + n, { chat: true }))];
  window.calls = [];
  const real = window.api;
  window.api = async (method, path, body) => {
    if (path === "/pulse?since=0") return { v: 1, boot: "x", all: true, sessions: structuredClone(rows), gone: [], news: [] };
    if (path.startsWith("/pulse")) return new Promise(() => {});
    if (method === "GET" && !path.startsWith("/sessions/")) return real(method, path, body);
    if (path === "/wake") return { ok: true };
    calls.push([method, path, JSON.parse(JSON.stringify(body ?? null))]);
    if (method === "DELETE") { rows = rows.filter((r) => !path.endsWith("/" + r.id)); return { ok: true }; }
    if (path.endsWith("/open")) return { ok: true };
    throw new Error("stubbed");
  };
  state.sessions = structuredClone(rows); renderSidebar();
}"""


@pytest.fixture
def side(kit, serve, page):  # noqa: F811
    s, _ = kit([], Judge({}))
    page.clock.install()
    page.goto(serve(s.d))
    page.locator("#session-list .project").first.wait_for()
    page.evaluate(STUB, HIDDEN)
    yield page
    assert page.errors == []


def project(p, name):
    return p.locator(".project", has=p.locator(".pn", has_text=re.compile(f"^{name}$")))


def deletes(p):
    return sorted(c[1] for c in p.evaluate("calls") if c[0] == "DELETE")


def test_plus_and_menu_work_by_mouse_and_keyboard(side):
    head = project(side, "Alpha").locator(".project-head")
    plus = side.get_by_role("button", name="New task in Alpha", exact=True)
    side.mouse.move(700, 10)
    assert plus.evaluate("e => getComputedStyle(e).opacity") == "0"
    head.hover()
    side.wait_for_function("e => getComputedStyle(e).opacity === '1'", arg=plus.element_handle())
    menu = side.get_by_role("menu", name="Actions for Alpha")
    head.click(button="right")
    assert menu.get_by_role("menuitem").all_inner_texts() == ["New task here", "Show in Finder", "Delete project"]
    side.keyboard.press("Escape")
    assert menu.count() == 0
    dots = side.get_by_role("button", name="Actions for Alpha")
    dots.click()
    assert menu.is_visible()
    side.evaluate("renderSidebar()")  # the list redraws every few seconds; focus still goes back to the button
    side.keyboard.press("Escape")
    assert dots.evaluate("e => e === document.activeElement")
    project(side, "Alpha").locator(".project-toggle").focus()
    side.keyboard.press("Shift+F10")
    side.keyboard.press("ArrowDown")
    side.keyboard.press("Enter")
    assert side.evaluate("calls") == [["POST", "/sessions/a1/open", {"path": "/x/Alpha", "reveal": True}]]
    plus.click()
    assert side.locator("#h-dir-label").inner_text() == "Alpha"
    side.locator("#new-btn").click()
    assert side.locator("#h-dir-label").inner_text() == "No folder"


def test_delete_project_then_undo_or_send(side):
    def delete(name):
        project(side, name).locator(".project-head").click(button="right")
        side.get_by_role("menuitem", name="Delete project").click()
    delete("Alpha")
    assert project(side, "Alpha").count() == 0 and project(side, "Beta").count() == 1
    assert 'Deleted "Alpha" and its 2 chats. The folder is still on your disk.' in side.locator("#toasts").inner_text()
    side.get_by_role("button", name="Undo").click()
    project(side, "Alpha").wait_for()
    side.clock.run_for(9000)
    assert deletes(side) == []
    delete("Alpha")
    side.clock.run_for(7000)
    assert deletes(side) == [] and project(side, "Alpha").count() == 0
    side.clock.run_for(1500)
    assert deletes(side) == ["/sessions/a1", "/sessions/a2"]
    delete("Beta")
    assert 'Deleted "Beta" and its chat.' in side.locator("#toasts").inner_text()
    assert side.locator(".side-h").count() == 0  # no projects left, no heading


def test_running_project_is_not_deleted(side):
    side.evaluate("() => { rows[1].status = 'busy'; state.sessions = structuredClone(rows); renderSidebar(); }")
    side.get_by_role("button", name="Actions for Alpha").click()
    side.get_by_role("menuitem", name="Delete project").click()
    assert "Stop the task running in Alpha first" in side.locator("#toasts").inner_text()
    side.clock.run_for(9000)
    assert project(side, "Alpha").count() == 1 and deletes(side) == []


def test_start_without_a_folder_sends_no_dir(side):
    side.locator("#h-dir-btn").click()
    first = side.locator("#h-dir-menu .pop-item").first
    assert "No folder" in first.inner_text() and first.get_attribute("aria-current") == "true"
    assert "chats" not in side.locator("#h-dir-menu .pop-item .pi-sub").last.inner_text()
    first.click()
    side.locator("#h-input").fill("What is a monad?")
    side.locator("#h-start").click()
    side.wait_for_function("calls.length > 0")
    method, path, body = side.evaluate("calls[0]")
    assert (method, path) == ("POST", "/sessions") and body["title"] == "What is a monad?"
    assert not {"dir", "kind", "request"} & set(body)


def test_chats_are_listed_under_chats_only(side):
    assert side.locator(".project .pn").all_inner_texts() == ["Chats", "Alpha", "Beta"]
    chats = project(side, "Chats")
    assert chats.locator(".session-row .t").all_inner_texts() == [f"Task c{n}" for n in range(1, 6)]
    chats.locator(".more-link").click()
    assert chats.locator(".session-row").count() == 6
    assert side.locator(".session-row").count() == 9
    assert side.locator("#session-list > *").nth(1).inner_text() == "Projects"
    assert chats.get_by_role("button", name="New chat", exact=True).count() == 1
    side.evaluate("() => { state.current = state.sessions.find((s) => s.chat); renderHeader(); renderSidebar(); }")
    assert side.locator("#s-dir").text_content() == "No folder"
    assert ".hidden" not in side.content()


def test_a_change_elsewhere_keeps_the_keyboard_where_it_was(kit, serve, page):  # noqa: F811
    s, _ = kit([], Judge({}))
    s.meta["title"], s.meta["created"] = "First chat", daemon.now()
    page.goto(serve(s.d))
    page.evaluate("isTestDir = () => false; refresh()")
    row = page.locator("button.session-row", has_text="First chat")
    row.wait_for()
    row.focus()
    s.meta["title"] = "Renamed chat"
    page.locator("button.session-row", has_text="Renamed chat").wait_for(timeout=3000)
    assert page.evaluate("document.activeElement.textContent").startswith("Renamed chat") and not page.errors
