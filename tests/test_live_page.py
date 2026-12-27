"""app_check keeps its page open: the model reads the controls by number and goes on using what it built."""
import asyncio
import json
import time

import pytest

from lumacode import mcp_http, policy, preview
from lumacode.config import SRT

HEAD = "<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'><body style='font:16px system-ui'>"
TODO = HEAD + """<h1>List</h1><input id=t placeholder="New task" style="font-size:16px;padding:8px"><button id=a style="padding:10px">Add</button><ul id=l></ul>
<select id=s aria-label=Show><option>All<option>Open</select>
<script>const l = document.getElementById('l'), t = document.getElementById('t');
document.getElementById('a').onclick = () => { if (!t.value) return; const i = document.createElement('li'); i.textContent = t.value; l.append(i); t.value = '' };
document.getElementById('s').onchange = e => { l.title = e.target.value; l.append(' showing ' + e.target.value) }</script>"""


class Sess:
    def __init__(self, d):
        self.meta, self.events_out, self.id = {"dir": str(d), "id": "t"}, [], "t"
        self.ctx = policy.Ctx(str(d), policy.load_policy())

    def save(self):
        pass

    def walls(self):
        return {"denyRead": [], "allowRead": [], "allowWrite": [self.meta["dir"]], "denyWrite": []}

    async def emit(self, kind, data):
        self.events_out.append((kind, data))


def using(d, *calls):
    """Each call's (result, isError, has a picture), in one chat."""
    s = Sess(d)

    async def go():
        out = []
        for c in calls:
            if callable(c):
                c()
                continue
            r = (await mcp_http.handle(s, {"id": 1, "method": "tools/call", "params": {"name": "app_check", "arguments": c}}))["result"]
            text = r["content"][0]["text"]
            out.append((text if r["isError"] else json.loads(text), r["isError"], any(b["type"] == "image" for b in r["content"])))
        await preview.of(s).close()
        return out
    return asyncio.run(go()), s


def test_it_goes_on_with_the_open_page(tmp_path):
    (tmp_path / "todo.html").write_text(TODO)
    (one, two, three, four), _ = using(tmp_path, {"path": "todo.html"},
                                       {"actions": [{"fill": 1, "text": "Milk"}, {"click": "Add"}, {"expect_text": "milk"}]},
                                       {"actions": {"select": "Show", "text": "Open"}},
                                       {"actions": [{"click": "Delete"}]})
    assert one[0]["ok"], one[0]
    assert one[0]["controls"][:2] == ['1 text "New task"', '2 button "Add"'] and "phone" in one[0]["checked"] and one[2]
    assert two[0]["ok"] and "+ Milk" in two[0]["changed"] and "checked" not in two[0]
    assert any("showing Open" in x for x in three[0]["changed"])  # Milk is still there: the same page went on
    assert not four[0]["ok"] and "2 button \"Add\"" in four[0]["steps"][0]["error"]


def test_a_key_called_7_is_not_the_seventh_control(tmp_path):
    keys = "".join(f"<button onclick=\"document.getElementById('o').textContent += '{k}'\" style='padding:12px'>{k}</button>" for k in "9876543210")
    (tmp_path / "calc.html").write_text(HEAD + "<p id=o>=</p>" + keys)
    (_, r), _ = using(tmp_path, {"path": "calc.html"}, {"actions": [{"click": "7"}, {"click": 1}, {"expect_text": "=79"}]})
    assert r[0]["ok"], r[0]


def test_it_says_when_the_files_moved_on_and_when_nothing_is_open(tmp_path):
    f = tmp_path / "todo.html"
    f.write_text(TODO)

    def later():
        time.sleep(0.05)
        f.write_text(TODO.replace("List", "Tasks"))
    (none, _, old, new), _ = using(tmp_path, {"actions": [{"click": 1}]}, {"path": "todo.html"}, later, {"actions": [{"wait_ms": 1}]}, {"path": "todo.html"})
    assert none[1] and "no page is open" in none[0]
    assert "files have changed" in old[0]["notes"][0] and "Tasks" not in json.dumps(old[0])
    assert not any("files have changed" in n for n in new[0].get("notes", []))


def test_a_page_that_never_comes_back_is_ended(tmp_path, monkeypatch):
    monkeypatch.setattr(preview, "CHECK_S", 12)
    (tmp_path / "loop.html").write_text(HEAD + "<h1>x</h1><script>setTimeout(() => { for (;;) {} }, 100)</script>")
    (tmp_path / "todo.html").write_text(TODO)
    t = time.time()
    (stuck, fine), _ = using(tmp_path, {"path": "loop.html"}, {"path": "todo.html"})
    assert stuck[1] and ("never ends" in stuck[0] or "Timeout" in stuck[0]) and time.time() - t < 45
    assert fine[0]["ok"]  # and the chat's next check works


@pytest.mark.skipif(not SRT.exists(), reason="no sandbox here")
def test_an_app_with_a_server(tmp_path):
    (tmp_path / "app.py").write_text('''import http.server, json, os
items = []
PAGE = """''' + HEAD + '''<h1>Notes</h1><input id=t placeholder=Note style="font-size:16px"><button id=a style="padding:10px">Save</button><ul id=l></ul>
<script>const show = async () => { l.innerHTML = (await (await fetch('/api')).json()).map(x => '<li>' + x).join('') }; show();
a.onclick = async () => { await fetch('/api', {method: 'POST', body: t.value}); show() }</script>"""
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(s):
        s.send_response(200); s.send_header("Content-Type", "text/html" if s.path == "/" else "application/json"); s.end_headers()
        s.wfile.write((PAGE if s.path == "/" else json.dumps(items)).encode())
    def do_POST(s):
        items.append(s.rfile.read(int(s.headers["Content-Length"])).decode()); print("saved", items[-1]); s.send_response(200); s.end_headers()
http.server.HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
''')
    (up, saved, denied), s = using(tmp_path, {"command": "python3 app.py", "port": 18861},
                                   {"actions": [{"fill": "Note", "text": "Call Ada"}, {"click": "Save"}, {"expect_text": "Call Ada"}]},
                                   {"command": "rm -rf ~", "port": 18862})
    assert up[0]["ok"], up[0]
    assert "buttons pressed" not in up[0]["checked"]  # an app's data is real, so nothing is pressed unasked
    assert saved[0]["ok"] and "saved Call Ada" in saved[0]["server_said"]
    assert any("take your test entries out" in n for n in saved[0]["notes"])
    assert [(r["ok"], r["cmd"]) for r in s.runs] == [(True, "python3 app.py")]  # so proof.unrun knows app.py has been run
    assert denied[1] and "not started" in denied[0]
    assert s.meta["app"]["port"] == 18861 and [d["state"] for k, d in s.events_out if k == "app"] == ["running", "stopped"]


def test_two_checks_at_once_take_turns(tmp_path):
    (tmp_path / "todo.html").write_text(TODO)
    s = Sess(tmp_path)

    async def go():
        r = await asyncio.gather(preview.of(s).check("todo.html"), preview.of(s).check("todo.html"))
        await preview.of(s).close()
        return r
    assert [x["ok"] for x in asyncio.run(go())] == [True, True]
