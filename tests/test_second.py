"""The second reader: what code counts, what it reads from, and how its note reaches the agent and the chat."""
import asyncio
import json
import types
import zipfile

import pytest

from lumacode import daemon, mend, second


@pytest.mark.parametrize("ask,text,bad", [
    ("Write a LinkedIn post, 1,300 to 1,600 characters.", "x" * 1450, False),
    ("Write a LinkedIn post, 1,300 to 1,600 characters.", "x" * 1700, True),
    ("Keep it under 50 words.", "word " * 49, False),
    ("Keep it under 50 words.", "word " * 60, True),
    ("Reply in two sentences or at most 2 sentences", "One. Two. Three.", True),
    ("Between 5 and 10 words please", "one two three", True),
    ("A rental under 30,000 for 2 people", "word " * 90, False),
    ("Don't use I, we or you.", "The team ships on Friday.", False),
    ("Don't use I, we or you.", "The team ships and we celebrate.", True),
    ("Tell me about the US and me", "We think you should go", False),
])
def test_counted(ask, text, bad):
    assert bool(second.counted(ask, text)) is bad


def ev(name, text, tid):
    return {"type": "update", "update": {"sessionUpdate": "tool_call_update", "toolCallId": tid, "_meta": {"toolName": name}, "content": [{"type": "content", "content": {"type": "text", "text": text}}]}}


def test_sources_keep_the_newest_and_leave_out_its_own_work():
    s = second.sources([ev("read_file", "old " * 20_000, "a"), ev("mcp__luma__draft", "my text", "b"), ev("mcp__luma__web_search", "the page", "c")], "/")
    assert "the page" in s and "my text" not in s and len(s) < second.ALL_CAP + 100


def test_reads_a_word_file(tmp_path):
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    with zipfile.ZipFile(tmp_path / "m.docx", "w") as z:
        z.writestr("word/document.xml", f"<w:document {w}><w:body><w:p><w:r><w:t>Hello</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>A</w:t></w:r></w:p></w:tc>"
                                        f"<w:tc><w:p><w:r><w:t>4</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>")
    assert second.inside(str(tmp_path / "m.docx"), str(tmp_path)) == "Hello\nA | 4"
    assert second.inside(str(tmp_path / "gone.docx"), str(tmp_path)) == ""


def test_worth_it():
    assert not second.worth_it("hi", "Hello! What are we doing today?")
    assert not second.worth_it("make a snake game", "word " * 200, ["game"])
    assert second.worth_it("When was the first Metro line in Bengaluru opened and how long was it?", "It opened on 20 October 2011 and was 7 km long.")


# ---- in the chat ---------------------------------------------------------------------------------------------------
async def nothing(s):
    return None


class Chat:
    """A session with a scripted agent: each prompt gets the next list of updates."""
    def __init__(self, tmp_path, monkeypatch, note, *turns):
        self.s = s = daemon.Session.__new__(daemon.Session)
        self.out, self.sent, turns = [], [], list(turns)
        s.meta, s.queue, s.stop_asked, s.acp_sid, s.reply = {"id": "t", "dir": str(tmp_path), "turns": 1}, asyncio.Queue(), False, "a", ""
        s.tools, s.aside, s._events = {}, None, tmp_path / "none.jsonl"

        async def emit(kind, data):
            self.out.append({"type": kind, **data})

        async def request(method, params):
            self.sent.append(params["prompt"][0]["text"])
            for u in turns.pop(0):
                await s.on_notify("session/update", {"update": u})
            return {"stopReason": "end_turn"}

        async def look(*a, **k):
            return note, {"problems": [{"wrong": "x"}]} if note else {}
        s.emit, s.flush, s.acp = emit, lambda: None, types.SimpleNamespace(request=request)
        monkeypatch.setattr(second, "look", look)
        monkeypatch.setattr(second, "on", lambda: True)
        monkeypatch.setattr(daemon.proof, "step", nothing)

    def run(self, answer):
        self.s.reply = answer
        stop = asyncio.run(self.s._follow_up("When did it open, where was it built and how long is it in km?", "end_turn"))
        return stop, [e["state"] for e in self.out if e["type"] == "second"], "".join(
            e["update"]["content"]["text"] for e in self.out if e["type"] == "update" and e["update"]["sessionUpdate"] == "agent_message_chunk")


def say(*words):
    return [{"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": w}} for w in words]


FIRST = "It opened on 20 October 2011, was built in Bengaluru, and is 7 km long. " + "More words about it. " * 20


def test_nothing_wrong_leaves_the_answer(tmp_path, monkeypatch):
    c = Chat(tmp_path, monkeypatch, "")
    assert c.run(FIRST) == ("end_turn", ["reading", "same"], "") and c.sent == [] and c.s.reply == FIRST


def done(c):
    return [{k: v for k, v in e.items() if k not in ("type", "state")} for e in c.out if e["type"] == "mend" and e["state"] == "done"]


def fix(old, new):
    return f"<<<<\n{old}\n====\n{new}\n>>>>"


def test_the_agent_can_disagree(tmp_path, monkeypatch):
    c = Chat(tmp_path, monkeypatch, "fix it", say("The answer ", "above stands."))
    assert c.run(FIRST) == ("end_turn", ["reading", "fixing"], "") and c.s.reply == FIRST and done(c) == [{}]


def test_only_the_wrong_words_change(tmp_path, monkeypatch):
    tool = {"sessionUpdate": "tool_call", "toolCallId": "1", "title": "web_search"}
    c = Chat(tmp_path, monkeypatch, "fix it", [*say("Let me check."), tool, *say(fix("is 7 km long", "is 6.7 km long")[:9], fix("is 7 km long", "is 6.7 km long")[9:])])
    stop, states, words = c.run(FIRST)
    assert states == ["reading", "fixing"] and words == ""  # nothing is written out a second time
    assert c.s.reply == FIRST.replace("7 km", "6.7 km") and done(c) == [{"text": c.s.reply, "edits": [("is 7 km long", "is 6.7 km long")]}]
    assert "never write it again" in c.sent[0]


def test_an_answer_written_again_is_not_shown(tmp_path, monkeypatch):
    c = Chat(tmp_path, monkeypatch, "fix it", say("It opened in 2012, was built in Bengaluru, and is 6.7 km long. " * 5))
    assert c.run(FIRST)[2] == "" and c.s.reply == FIRST and done(c) == [{"left": ["x"]}]  # but you hear what was found


def test_a_change_that_fits_nowhere_is_told(tmp_path, monkeypatch):
    c = Chat(tmp_path, monkeypatch, "fix it", say(fix("is 9 km long", "is 6.7 km long")))
    c.run(FIRST)
    assert c.s.reply == FIRST and done(c) == [{"left": ["is 9 km long \u2192 is 6.7 km long"]}]


def test_a_draft_is_mended_in_its_card(tmp_path, monkeypatch):
    c = Chat(tmp_path, monkeypatch, "fix it", say(fix("Thursday 12 March", "Friday 13 March")))
    c.s.turn_since, c.s.save = 1, lambda: None
    c.s.meta["drafts"] = [{"id": "d1", "v": 1, "at": 2, "title": "", "subject": "File", "to": "", "cc": "", "format": "email", "text": "Hi Sam,\n\nSend it by Thursday 12 March.\n\nAda"}]
    c.run("It's for the board.")
    card = [e for e in c.out if e["type"] == "draft"]
    assert len(card) == 1 and card[0]["v"] == 2 and card[0]["text"] == "Hi Sam,\n\nSend it by Friday 13 March.\n\nAda" and c.s.reply == "It's for the board."


def test_what_you_say_during_a_check_is_answered_in_the_open(tmp_path, monkeypatch):
    c = Chat(tmp_path, monkeypatch, "fix it")

    async def request(method, params):
        async def heard(text, atts):
            return text
        c.s._heard = heard
        c.s.queue.put_nowait("And who built it?")
        assert "plain words" in (await c.s._take_queued())[0]
        for u in say("The metro company built it."):
            await c.s.on_notify("session/update", {"update": u})
        return {"stopReason": "end_turn"}
    c.s.acp.request = request
    assert c.run(FIRST)[2] == "The metro company built it." and c.s.reply == "The metro company built it."


def test_mend():
    t = "Costs are **\u20b95,500** for\ntwo people. The \u201cplan\u201d is fine. It is late. Ada said so. End."
    assert mend.apply(t, mend.blocks("words\n" + fix("for two people", "for three")))[0] == t.replace("for\ntwo people", "for three")
    assert '"scheme"' in mend.apply(t, [('The "plan"', 'The "scheme"')])[0]
    assert mend.apply(t, [("It is late. ... said so. ", "")])[0].endswith("is fine. End.")
    assert mend.apply("a b a", [("a", "c")]) == ("a b a", [], [("a", "c")])  # twice: no guessing
    assert mend.apply("One.", mend.blocks("<<<<\n====\nTwo.\n>>>>")) == ("One.\n\nTwo.", [("", "Two.")], [])
    assert mend.blocks("<<<<\nold\n====\n>>>>") == [("old", "")]
    assert mend.blocks("<<\nold\n====\nnew\n>>>>\n\n<<<<\na\n===\nb\n>>") == [("old", "new"), ("a", "b")]  # Qwen4 miscounts the signs


def test_it_reads_the_files_the_turn_made(tmp_path, monkeypatch):
    (tmp_path / "plan.md").write_text("Total 7")
    seen = []

    async def ask(prompt, **k):
        seen.append(prompt)
        return '{"problems": [], "lookup": []}'
    monkeypatch.setattr(second.checks, "ask", ask)
    note, r = asyncio.run(second.look("Make the plan", [], str(tmp_path), "Done.", files=[str(tmp_path / "plan.md")]))
    assert note == "" and "[The file it made: plan.md]\nTotal 7" in seen[0]


def test_a_failed_check_keeps_the_answer(tmp_path, monkeypatch):
    c = Chat(tmp_path, monkeypatch, "")

    async def broken(*a, **k):
        raise RuntimeError("no")
    monkeypatch.setattr(second, "look", broken)
    assert c.run(FIRST) == ("end_turn", ["reading", "same"], "") and c.s.reply == FIRST


def test_searching_one_point_over_and_over_gets_a_word():
    from lumacode.mcp_http import _circling
    s = types.SimpleNamespace(turn_since=1)
    qs = ["Nordline sale Hamburg Sud MSC price", "Nordline sells Hamburg Sud to MSC 2020", "MSC acquires Hamburg Sud from Nordline", "Hamburg Sud MSC Nordline deal closed"]
    assert [bool(_circling(s, q)) for q in qs] == [False, False, False, True]
    assert not _circling(s, "second women's world chess champion")
    s.turn_since = 2
    assert not _circling(s, qs[0])


def test_links():
    evs = [ev("mcp__luma__web_search", '[{"url":"https://www.rbi.org.in/a","snippet":"x"}]', "a")]
    assert second.links("q", "It is 6% ([RBI](https://rbi.org.in/a)).", evs) == []
    assert "may not exist" in second.links("q", "See https://made.up/page.", evs)[0]
    assert "links none" in second.links("q", "It is 6%, says the RBI.", evs)[0]
    assert second.links("q", "It is 6%.", [ev("read_file", "6%", "b")]) == []


def test_a_single_digit_day_is_found_in_the_source():
    from lumacode import ground
    assert ground.ungrounded("Due 4 December.", "promised for 4 December") == []
    assert ground.ungrounded("Due 4 December.", "promised for 5 December") == ["4 December"]


def test_an_everyday_question_gets_a_word_when_it_has_read_enough():
    from lumacode.mcp_http import _enough
    s = types.SimpleNamespace(turn_since=1, last_request="Which router should I buy?")
    assert [bool(_enough(s)) for _ in range(12)] == [False] * 7 + [True] + [False] * 3 + [True]
    s.turn_since = 2
    assert not _enough(s)
    d = types.SimpleNamespace(turn_since=1, last_request="Write a research report on routers")
    assert not any(_enough(d) for _ in range(12))


def test_a_picture_decks_and_a_pages_own_words_are_read_and_mended(tmp_path, monkeypatch):
    from pptx import Presentation
    p = Presentation(); p.slides.add_slide(p.slide_layouts[5]).shapes.title.text = "Saturn has 274 moons"; p.save(tmp_path / "d.pptx")
    (tmp_path / "p.html").write_text("<head><title>x</title></head><style>a{}</style><p>Open 6 &amp; 7</p><script>let hidden = 1</script>")
    assert second.inside(str(tmp_path / "d.pptx"), str(tmp_path)) == "[slide 1] Saturn has 274 moons"
    assert second.inside(str(tmp_path / "p.html"), str(tmp_path)) == "Open 6 & 7"
    assert second.worth_it("deck please", "Done.", ["showcase"], ["d.pptx"]) and not second.worth_it("game please", "Done.", ["game"], ["p.html"])
    seen = {}
    async def read(ask, src, answer, *a):
        seen["answer"] = answer
        return {"problems": [{"quote": "274", "wrong": "it is 293"}], "lookup": []}
    monkeypatch.setattr(second, "read", read)
    said = asyncio.run(second.look("a deck", [ev("mcp__luma__web_search", "293 moons", "a")], str(tmp_path), "Done.", files=[str(tmp_path / "d.pptx")], crafts=["showcase"]))[0]
    assert "274 moons" in seen["answer"] and "mend the file itself" in said and "links none" not in said


def test_an_essay_for_an_everyday_question_goes_back():
    ask = "Is honey better than jaggery in my evening tea?"
    assert second.wordy(ask, "word " * 260) and not second.wordy(ask, "word " * 200)
    assert not second.wordy("Compare honey and jaggery in detail", "word " * 900) and not second.wordy(ask + " In at most 400 words.", "word " * 380)


def test_a_sellers_page_cant_carry_a_claim():
    ask, ev = "Is honey better than jaggery?", [{"update": {"content": [{"text": "https://zanducare.com/blogs/a https://www.nhs.uk/b https://cowberry.com/blogs/c"}]}}]
    two = "Honey ([a](https://zanducare.com/blogs/a)), jaggery ([c](https://cowberry.com/blogs/c))."
    assert "sells" in second.links(ask, two, ev)[0] and second.links(ask, "Honey ([b](https://www.nhs.uk/b)).", ev) == []
    assert second.links("Where can I buy honey cheap?", two, ev) == []


def test_a_chart_of_numbers_nobody_read_is_named(tmp_path):
    from lumacode.office import deck
    spec = {"title": "Sleep", "theme": "night", "slides": [{"layout": "chart", "type": "column", "title": "Dreaming grows as the night goes on", "categories": ["1", "2", "3", "4"],
                                                             "series": [{"name": "Minutes", "values": [1270, 60.5, 47, 35]}], "source": "NINDS"}]}
    (tmp_path / "d.json").write_text(json.dumps(spec)); path = deck.build("d.json", "d.pptx", tmp_path)["path"]
    def ev(tool, text): return {"update": {"sessionUpdate": "tool_call_update", "toolCallId": tool, "_meta": {"toolName": tool}, "content": [{"content": {"text": text}}]}}
    own = [ev("read_file", json.dumps(spec)), ev("mcp__luma__deck_build", json.dumps(spec)), ev("mcp__luma__fetch_page", "REM comes after 90 minutes.")]
    said = second.unread(path, own, "Make a deck on why we sleep")
    assert len(said) == 1 and "Slide 1's chart shows 1270, 60.5, 47, 35" in said[0]
    assert second.unread(path, [ev("mcp__luma__fetch_page", "Cycles: 1,270 then 60.5, 47 and 35 minutes")], "") == []
    assert second.unread(path, [], "Chart these: 1270, 60.5, 47, 35") == []
    assert "chart data: 1270, 60.5, 47, 35" in second.inside(path, str(tmp_path))
