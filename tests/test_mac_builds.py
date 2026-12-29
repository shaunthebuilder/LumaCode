"""A Mac app builds inside a chat's sandbox, a failed build is short to read, and a checked app can save and be typed in."""
import json
import os
import shutil
import subprocess
import time

import pytest

from lumacode import macshot
from lumacode.config import SHIMS, SRT

pytestmark = pytest.mark.skipif(not shutil.which("swift") or not SRT.exists(), reason="needs Swift and the sandbox")

APP = """import SwiftUI
import Observation

@Observable final class Store {
  static let file = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("notes.txt")
  var text = (try? String(contentsOf: Store.file, encoding: .utf8)) ?? "nothing"
  func save(_ s: String) { do { try s.write(to: Store.file, atomically: true, encoding: .utf8); text = s } catch { text = "failed" } }
}
struct Main: View {
  @State var store = Store()
  @State var typed = ""
  let back = Color(nsColor: NSColor(name: nil, dynamicProvider: { $0.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? .blue : .red }))
  var body: some View {
    VStack { TextField("Note", text: $typed); Button("Save") { store.save(typed) }; Text("kept: \\(store.text)"); back.frame(height: 150) }
      .padding().frame(width: 300, height: 260)
  }
}
@main struct Keeps: App { var body: some Scene { WindowGroup("Keeps") { Main() } } }
"""


def _build(d):
    """swift build the way a chat runs it: in the sandbox, with our swift first on PATH."""
    s = d / "srt.json"
    s.write_text(json.dumps({"network": {"allowedDomains": [], "deniedDomains": []},
                             "filesystem": {"denyRead": [], "allowWrite": [str(d), "/private/tmp", os.path.realpath(os.environ.get("TMPDIR", "/tmp"))], "denyWrite": []}}))
    r = subprocess.run([str(SRT), "--settings", str(s), "-c", "swift build --disable-sandbox"], cwd=d, capture_output=True, text=True,
                       env={**os.environ, "PATH": f"{SHIMS}:{os.environ['PATH']}"}, timeout=300)
    return r.returncode, r.stdout + r.stderr


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    d = tmp_path_factory.mktemp("keeps").resolve()
    (d / "Sources/Keeps").mkdir(parents=True)
    (d / "Sources/Keeps/Keeps.swift").write_text(APP)
    (d / "Package.swift").write_text('// swift-tools-version:5.9\nimport PackageDescription\nlet package = Package(name: "Keeps", '
                                     'platforms: [.macOS(.v14)], targets: [.executableTarget(name: "Keeps")])\n')
    code, out = _build(d)
    assert code == 0, out[-800:]  # @State and @Observable are macros
    return d


def test_what_an_app_saves_is_there_next_time_and_typing_does_not_freeze_it(app):
    t = time.time()
    r = macshot.shoot(".", app, [{"fill": "Note", "text": "Buy milk"}, {"click": "Save"}, {"expect_text": "kept: Buy milk"}])
    assert r["ok"] and time.time() - t < 25, r
    assert macshot.shoot(".", app, [{"expect_text": "kept: Buy milk"}])["ok"]
    assert (app / ".luma/render/Keeps/home/Library/Application Support/notes.txt").read_text() == "Buy milk"


def test_a_comment_does_not_make_the_app_out_of_date(app):
    f = app / "Sources/Keeps/Keeps.swift"
    time.sleep(1.2)
    f.write_text("// a comment\n" + APP)
    with pytest.raises(ValueError, match="changed after the last build"):
        macshot.shoot(".", app)
    assert _build(app)[0] == 0
    assert macshot.shoot(".", app)["ok"]


def test_a_failed_build_is_short_and_still_fails(app):
    f = app / "Sources/Keeps/Keeps.swift"
    f.write_text(APP + 'let bad: Int = "x"\n')
    code, out = _build(app)
    f.write_text(APP)
    assert code != 0 and "cannot convert value of type 'String'" in out and len(out) < 3000, (code, len(out))
