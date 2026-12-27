"""A Mac app is clicked and typed in before its pictures are taken, and its controls are listed."""
import re
import shutil
import subprocess

import pytest

from lumacode import macshot

pytestmark = pytest.mark.skipif(not shutil.which("swift") or not macshot.SRT.exists(), reason="needs Swift and the sandbox")

APP = """
import SwiftUI

struct Item: Identifiable { let id = UUID(); var name: String; var done = false }

struct Main: View {
  @State var items = [Item(name: "Water plants", done: true)]
  @State var text = ""
  @State var size = "Small"
  @State var taps = 0
  @State var sheet = false
  var body: some View {
    VStack {
      HStack { TextField("New task", text: $text).onSubmit(add); Button("Add", action: add) }
      List($items) { $i in Toggle(i.name, isOn: $i.done) }
      Button("Archive") {}.disabled(true)
      Picker("Size", selection: $size) { ForEach(["Small", "Large"], id: \\.self) { Text($0) } }
      Text("Tap here").onTapGesture { taps += 1 }
      Button("Details") { sheet = true }
      Button("Crash") { fatalError("boom") }
      Text("\\(taps) taps, \\(text.count) typed")
    }
    .padding().frame(width: 420, height: 420)
    .sheet(isPresented: $sheet) {
      VStack { Text("Sheet here"); Button("Close") { sheet = false }.keyboardShortcut(.cancelAction) }.frame(width: 240, height: 140)
    }
  }
  func add() { items.append(Item(name: text)); text = "" }
}

@main struct TodoApp: App {
  var body: some Scene { WindowGroup("Todo") { Main() } }
}
"""


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    d = tmp_path_factory.mktemp("todo")
    (d / "Sources/Todo").mkdir(parents=True)
    (d / "Sources/Todo/TodoApp.swift").write_text(APP)
    (d / "Package.swift").write_text('// swift-tools-version:5.9\nimport PackageDescription\nlet package = Package(name: "Todo", '
                                     'platforms: [.macOS(.v14)], targets: [.executableTarget(name: "Todo")])\n')
    r = subprocess.run(["swift", "build"], cwd=d, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-500:]
    return d


def _names(r):
    return [re.sub(r"^\d+ ", "", c) for c in r["controls"]]


def test_mac_without_actions_lists_the_controls(app):
    r = macshot.shoot(".", app)
    assert {"ok", "windows", "problems", "output", "screenshot"} <= set(r)
    assert r["ok"] and r["steps"] == [] and r["problems"] == [] and r["output"] == ""
    assert r["controls"] == ['1 text "New task" = ""', '2 button "Add"', '3 checkbox "Water plants" (checked)', '4 button "Archive" (disabled)',
                             '5 menu "Size" = "Small"', '6 button "Details"', '7 button "Crash"']


def test_mac_typing_and_clicking(app):
    acts = [{"fill": "New task", "text": "Buy milk"}, {"click": "add"}, {"expect_text": "Buy milk"}, {"expect_text": "0 typed"},
            {"click": 3}, {"fill": "Size", "text": "Large"}, {"click": "Tap here"}, {"expect_text": "1 taps"}]
    r = macshot.shoot(".", app, acts)
    assert r["steps"] == [{"action": a, "ok": True} for a in acts] and r["ok"], r
    assert {'checkbox "Buy milk"', 'checkbox "Water plants"', 'menu "Size" = "Large"'} <= set(_names(r))


def test_mac_keys(app):
    r = macshot.shoot(".", app, [{"fill": 1, "text": "Eggs"}, {"press": "Enter"}, {"expect_text": "0 typed"}, {"click": 1}, {"press": "a"}, {"press": "b"},
                                 {"press": "Backspace"}, {"expect_text": "1 typed"}, {"click": "Details"}, {"expect_text": "Sheet here"},
                                 {"wait_ms": 500}, {"press": "Escape"}, {"wait_ms": 500}])
    assert r["ok"], r["steps"]
    assert 'checkbox "Eggs"' in _names(r) and len(r["windows"]) == 1


def test_mac_wrong_label_names_the_others(app):
    r = macshot.shoot(".", app, [{"click": "Foo"}, {"click": "Add"}])
    assert not r["ok"] and len(r["steps"]) == 1 and r["screenshot"]
    assert r["steps"][0]["error"] == 'no control "Foo". There are: New task, Add, Water plants, Archive, Size, Details, Crash'
    assert "disabled" in macshot.shoot(".", app, [{"click": "Archive"}])["steps"][0]["error"]
    assert "There are: click, fill" in macshot.shoot(".", app, [{"hover": "Add"}])["steps"][0]["error"]


def test_mac_sheet_is_a_second_window(app):
    r = macshot.shoot(".", app, [{"click": "Details"}, {"expect_text": "Sheet here"}])
    assert r["ok"] and [w["title"] for w in r["windows"]] == ["Todo", "sheet"] and 'button "Close"' in _names(r)


def test_mac_crash_names_the_action(app):
    r = macshot.shoot(".", app, [{"click": 1}, {"click": "Crash"}, {"click": "Add"}])
    assert not r["ok"] and [s["ok"] for s in r["steps"]] == [True, False]
    assert "crashed on action 2" in r["problems"][0] and "Crash" in r["problems"][0] and "boom" in r["output"]


def test_mac_actions_are_checked_first(app):
    for bad in ({"click": "Add"}, ["Add"], [{"wait_ms": 1}] * 31, [{"wait_ms": 90_000}]):
        with pytest.raises(ValueError):
            macshot.shoot(".", app, bad)
