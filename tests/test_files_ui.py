"""Files a chat made, in a real browser: every mention is a link, and the files themselves are listed under the reply."""
from tests.test_composer import page, serve  # noqa: F401  (fixtures)
from tests.test_drafts_ui import ev, say
from tests.test_pursue import Judge, kit  # noqa: F401


def test_files_are_links(kit, serve, page, tmp_path):  # noqa: F811
    s, _ = kit([], Judge({}))
    work = tmp_path / "Application Support" / "work"
    (work / ".luma" / "render").mkdir(parents=True)
    for n in ("my page.html", "notes.md", ".luma/render/app.png"):
        (work / n).write_text("<h1>Hello</h1>")
    work = work.resolve()
    s.meta.update(dir=str(work), chat=True)
    page.goto(serve(s.d))
    page.evaluate("openSession('s1')")
    page.locator("#input:enabled").wait_for()
    ev(page, type="artifact", path=f"{work}/.luma/render/app.png", kind="png", source="my page.html")
    say(page, f"Done. File: {work}/my page.html — open it by double-click. See notes.md and gone.md, or example.com/a.html.")
    ev(page, type="files", files=[f"{work}/my page.html"])
    ev(page, type="turn_end", stopReason="end_turn", seconds=3)
    msg = page.locator(".msg.assistant")
    msg.locator(".file-link").nth(1).wait_for()
    assert msg.locator(".file-link").all_inner_texts() == ["my page.html", "notes.md"], "a file that isn't there is no link"
    assert str(work) not in msg.inner_text()
    row = page.locator(".fc-row")
    assert row.count() == 1 and "Web page" in row.inner_text()
    assert page.evaluate("pv.sel") == f"{work}/my page.html", "the page itself, not the picture taken while checking it"
    page.evaluate("setPreviewOpen(false)")
    row.locator(".file-link").click()
    page.locator("#preview").wait_for()
    row.locator(".file-link").click(button="right")
    menu = page.locator(".file-menu")
    menu.wait_for()
    assert "Reveal in Finder" in menu.inner_text() and "Preview" in menu.inner_text()
    assert page.errors == []
