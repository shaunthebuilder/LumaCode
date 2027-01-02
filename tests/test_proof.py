"""LumaCode checks a turn's work itself: broken work goes back with a picture, and what stays wrong is told to the user."""
import asyncio
import os
import time
import types

import pytest

from lumacode import daemon, outputs, policy, preview, proof, second

GOOD = """<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width"><title>Tally</title>
<body style="font:16px system-ui;margin:24px"><h1>Tally</h1><p id=n>0</p><button id=add style="padding:10px">Add one</button>
<script>let n = 0; document.getElementById('add').onclick = () => { document.getElementById('n').textContent = ++n }</script>"""
DEAD = GOOD.replace("getElementById('add').onclick = ", "getElementById('n').title = '' + ").replace("() => { document.getElementById('n').textContent = ++n }", "n")
THROWS = GOOD.replace("textContent = ++n", "textContent = total.sum")


class Chat:
    """A real Session whose model is a list of steps: each prompt runs the next one."""

    def __init__(self, tmp_path, *steps, meta=None):
        self.s = s = daemon.Session.__new__(daemon.Session)
        self.out, self.sent, self.steps = [], [], list(steps)
        s.meta = {"id": "t", "dir": str(tmp_path), "turns": 1, **(meta or {})}
        s.queue, s.stop_asked, s.acp_sid, s.reply, s.tools, s.aside = asyncio.Queue(), False, "a", "Done.", {}, None
        s._events, s.turn_since, s.ctx = tmp_path / "none.jsonl", time.time() - 1, policy.Ctx(str(tmp_path), policy.load_policy())
        s.save, s.flush = lambda: None, lambda: None
        s.walls = lambda: {"denyRead": [], "allowRead": [], "allowWrite": [str(tmp_path)], "denyWrite": []}

        async def emit(kind, data):
            self.out.append({"type": kind, **data})

        async def request(method, params):
            self.sent.append(params["prompt"])
            if self.steps and (r := self.steps.pop(0)()) is not None:
                await r
            return {"stopReason": "end_turn"}
        s.emit, s.acp = emit, types.SimpleNamespace(request=request)

    def turn(self, ask="Make a tally page"):
        async def go():
            try:
                await self.s._follow_up(ask, "end_turn")
                return proof.receipt(self.s)
            finally:
                await preview.of(self.s).close()
        return asyncio.run(go())

    def notes(self):
        return [p[0]["text"] for p in self.sent]


@pytest.fixture(autouse=True)
def alone(monkeypatch):
    monkeypatch.setattr(second, "on", lambda: False)


def test_a_dead_button_goes_back_until_it_works(tmp_path):
    f = tmp_path / "tally.html"
    f.write_text(DEAD)
    c = Chat(tmp_path, lambda: f.write_text(GOOD) and None)
    left = c.turn()
    assert len(c.sent) == 1, c.notes()
    assert "Add one" in c.notes()[0] and "tally.html" in c.notes()[0] and "app_check" in c.notes()[0]
    assert c.sent[0][1]["type"] == "image" and len(c.sent[0][1]["data"]) > 1000  # it sees the page without having to ask
    assert left == [{"name": "tally.html", "path": os.path.realpath(f), "checked": left[0]["checked"], "problems": []}]
    assert "phone" in left[0]["checked"] and "1 button" in left[0]["checked"]


def test_what_stays_broken_is_told_to_the_user_and_the_turn_ends(tmp_path):
    f = tmp_path / "tally.html"
    f.write_text(THROWS)
    c = Chat(tmp_path, lambda: f.write_text(THROWS + "<!-- 1 -->") and None, lambda: f.write_text(THROWS + "<!-- 2 -->") and None)
    left = c.turn()
    assert len(c.sent) == 2 and all("total" in n for n in c.notes())
    assert "total" in left[0]["problems"][0]


def test_same_version_is_not_sent_twice(tmp_path):
    (tmp_path / "tally.html").write_text(DEAD)
    c = Chat(tmp_path, lambda: None)
    assert c.turn()[0]["problems"] and len(c.sent) == 1


def test_good_work_the_model_has_seen_costs_nothing(tmp_path):
    f = tmp_path / "tally.html"
    f.write_text(GOOD)
    c = Chat(tmp_path)

    async def go():
        from lumacode import mcp_http
        r = await mcp_http.handle(c.s, {"id": 1, "method": "tools/call", "params": {"name": "app_check", "arguments": {"path": "tally.html"}}})
        assert not r["result"]["isError"], r
        await c.s._follow_up("Make a tally page", "end_turn")
        await preview.of(c.s).close()
    asyncio.run(go())
    assert c.sent == [] and proof.receipt(c.s)[0]["problems"] == []


def test_good_work_it_never_looked_at_is_shown_once(tmp_path):
    (tmp_path / "tally.html").write_text(GOOD)
    c = Chat(tmp_path, lambda: None)
    c.turn()
    assert len(c.sent) == 1 and "measured nothing wrong" in c.notes()[0] and c.sent[0][1]["type"] == "image"
    assert "side by side may stack" in c.notes()[0]  # told nothing, Haiku called a stacked phone page a fault


PLAIN = """<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width"><title>Bakery</title>
<body style="font:16px Inter,system-ui;margin:0;text-align:center"><header style="padding:60px;color:#fff;background:linear-gradient(135deg,#667eea,#764ba2)">
<h1 style="font-size:30px">Welcome to our bakery</h1><p>We bake sourdough bread every single day of the week for you.</p></header>
<p>Our loaves take two days to rise and one hour to bake, and they keep for a week in a paper bag on the shelf.</p>
<p>Come by from seven in the morning, when the first loaves leave the oven and the whole street can smell them.</p></body>"""


def test_a_page_nobody_designed_goes_back_once(tmp_path):
    f = tmp_path / "bakery.html"
    f.write_text(PLAIN)
    c = Chat(tmp_path, lambda: f.write_text(PLAIN + "<!-- 1 -->") and None)
    c.turn("Make a page for my bakery")
    assert len(c.sent) == 1 and "nobody designed" in c.notes()[0] and "gradient" in c.notes()[0] and "design guide" in c.notes()[0]
    assert "measured nothing wrong" not in c.notes()[0]


def test_a_new_page_has_to_open_as_a_file(tmp_path):
    (tmp_path / "tally.js").write_text(GOOD.split("<script>")[1].split("</script>")[0])
    page = tmp_path / "tally.html"
    page.write_text(GOOD.split("<script>")[0] + "<script type=module src=tally.js></script>")
    c = Chat(tmp_path, lambda: page.write_text(page.read_text().replace("type=module ", "")) and None)
    assert c.turn()[0]["problems"] == [] and len(c.sent) == 1 and "tally.js (a module)" in c.notes()[0]


def test_an_old_page_keeps_its_old_faults(tmp_path):
    f = tmp_path / "old.html"
    f.write_text(DEAD)
    c = Chat(tmp_path, lambda: None)
    c.s.turn_since = time.time() + 0.5
    time.sleep(0.6)
    f.write_text(DEAD.replace("<h1>Tally", "<h1>Count"))
    assert c.turn("Call it Count")[0]["problems"]
    assert "Leave alone what was like that before" in c.notes()[0]
    f.write_text(DEAD.replace("<h1>Tally", "<h1>Score"))  # the next turn: said already, to the model and to the user
    c.s.turn_since = time.time() - 0.3
    c.s.__dict__.pop("proof")
    c.s.looks[os.path.realpath(f)] = time.time() + 5
    c.sent.clear()
    c.turn("Call it Score")
    assert c.sent == []


def test_an_app_is_checked_through_its_server(tmp_path):
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "i.html").write_text(GOOD.replace("0</p>", "{{ n }}</p>"))
    (tmp_path / "app.py").write_text(
        "import http.server, os\nclass H(http.server.BaseHTTPRequestHandler):\n    def do_GET(s):\n        s.send_response(200); s.send_header('Content-Type', 'text/html'); s.end_headers()\n"
        "        s.wfile.write(open('templates/i.html').read().replace('{{ n }}', '7').encode())\nhttp.server.HTTPServer(('127.0.0.1', 18851), H).serve_forever()\n")
    c = Chat(tmp_path, lambda: None, meta={"app": {"command": "python3 app.py", "port": 18851}})
    left = c.turn()
    assert left[0]["name"] == "the app" and left[0]["problems"] == [], left
    assert [e["state"] for e in c.out if e["type"] == "app"] == ["running", "stopped"]


def test_a_page_that_needs_a_server_is_not_opened_as_a_file(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "package.json").write_text('{"scripts": {"dev": "vite"}}')
    (tmp_path / "index.html").write_text('<div id=root></div><script type="module" src="/src/main.jsx"></script>')
    (tmp_path / "src" / "main.jsx").write_text("render()")
    c = Chat(tmp_path, lambda: None)
    assert c.turn() == [] and len(c.sent) == 1 and "npm run dev" in c.notes()[0]


def test_code_nobody_ran(tmp_path):
    f = tmp_path / "sum.py"
    f.write_text("print(1)")
    c = Chat(tmp_path, lambda: None)
    c.turn()
    assert len(c.sent) == 1 and "haven't run it since" in c.notes()[0]
    c = Chat(tmp_path, lambda: None)
    c.s.runs = [{"at": time.time() + 1, "ok": False, "cmd": "python3 sum.py"}]
    assert c.turn() == [{"name": "sum.py", "note": "Every run since the last change to sum.py failed. The latest was: python3 sum.py"}]
    assert len(c.sent) == 1 and "failed: `python3 sum.py`" in c.notes()[0]
    c = Chat(tmp_path, lambda: setattr(c.s, "runs", [{"at": time.time() + 1, "ok": False, "cmd": "python3 sum.py"}]), lambda: None)
    c.turn()  # asked to run it, it did, and then called a crash "working"
    assert ["haven't run it since" in n for n in c.notes()] == [True, False] and "failed: `python3 sum.py`" in c.notes()[1]
    c = Chat(tmp_path)
    c.s.runs = [{"at": time.time() + 1, "ok": True, "cmd": "python3 sum.py"}]
    c.turn()
    assert c.sent == []


def test_what_counts_as_running_something():
    assert all(proof.ran_something(x) for x in ("python3 a.py", "cd x && npm test", "./run.sh", "swift build --disable-sandbox | tail -5"))
    assert not any(proof.ran_something(x) for x in ("ls -la", "cat a.py | head", "cd x && grep -n foo a.py", "mkdir -p out"))


def test_someone_else_holds_it_against_the_request(tmp_path, monkeypatch):
    from lumacode import vision
    f = tmp_path / "tally.html"
    f.write_text(GOOD)
    replies = ["Asked: a tally that adds -> yes\nAsked: a reset button -> no: there is none -> add one next to Add\n1 / top: dull -> colour [low]\nOverall: 3/5",
               "Asked: a reset button -> yes\nOverall: 4/5"]

    async def review(path, root, focus=None, **k):
        assert "reset" in k["asks"] or True
        return {"review": replies.pop(0), "score": "3"}
    monkeypatch.setattr(vision, "review", review)
    monkeypatch.setattr(second, "on", lambda: True)
    c = Chat(tmp_path, lambda: None, lambda: c.s.on_notify("session/update", {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "The answer above stands."}}}))
    c.turn("Make a tally page with a reset button")
    assert len(c.sent) == 2 and "a reset button: there is none" in c.notes()[1] and "dull" not in c.notes()[1]
    assert [e["state"] for e in c.out if e["type"] == "second"] == ["reading", "fixing"]
    assert c.s.reply == "Done."


def test_the_message_is_not_written_again_after_a_check(tmp_path):
    f = tmp_path / "tally.html"
    f.write_text(DEAD)
    say = lambda t: c.s.on_notify("session/update", {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": t}}})  # noqa: E731

    async def again():
        f.write_text(GOOD)
        await say("The tally page is done. Open tally.html.")
    c = Chat(tmp_path, again)
    c.turn()
    assert len(c.sent) == 1 and "never write it again" in c.notes()[0] and c.s.reply == "Done."
    assert not [e for e in c.out if e["type"] == "update"] and [e["state"] for e in c.out if e["type"] == "mend"] == ["start", "done"]
    f.write_text(DEAD)
    c = Chat(tmp_path, again)
    c.s.reply = ""  # it never got round to a message, so this one is the first
    c.turn()
    assert "never write it again" not in c.notes()[0] and c.s.reply.startswith("The tally page is done")


def test_look_note_still_names_the_tool():
    assert "deck_render on" in proof.note([], [], {"/p/a.pptx": "deck_render"}, []) and outputs.look_note({"/p/a.pptx": "deck_render"})
