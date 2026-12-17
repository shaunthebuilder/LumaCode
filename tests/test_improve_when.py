"""When it may work, what it works on next, and what it remembers."""
import datetime as dt
import json
import time

import pytest

from lumacode import crafts
from lumacode.improve import signals, store, when


@pytest.fixture
def free(monkeypatch):
    """Night, plugged in, nobody there; a test changes one of them."""
    monkeypatch.setattr(crafts, "load_settings", lambda: {})
    now = {"left": 200, "power": True, "away": 3600.0, "watching": False}
    monkeypatch.setattr(when, "watching", lambda: now["watching"])
    monkeypatch.setattr(when, "minutes_left", lambda now_=None: now["left"])
    monkeypatch.setattr(when, "plugged_in", lambda: now["power"])
    monkeypatch.setattr(when, "away", lambda: now["away"])
    return now


def test_it_works_only_at_night_on_power_and_alone(free):
    assert when.held_back(False, False) == ""
    assert "your own task" in when.held_back(False, True)
    free["power"] = False
    assert "plugged in" in when.held_back(True, False)  # also when it's already working
    free.update(power=True, left=0)
    assert when.held_back(True, False).startswith("Starts at 11 pm")


def test_ten_quiet_minutes_to_start_and_one_touch_to_stop(free):
    free["away"] = 599
    assert when.held_back(False, False) and not when.held_back(True, False)
    free["away"] = 5
    assert when.held_back(True, False)


def test_the_hours_cross_midnight_and_can_be_changed(monkeypatch):
    monkeypatch.setattr(crafts, "load_settings", lambda: {})
    at = lambda h, m=0: dt.datetime(2026, 12, 16, h, m)
    assert [when.minutes_left(at(*t)) for t in ((22, 59), (23, 0), (0, 0), (4, 59), (5, 0), (12, 0))] == [0, 360, 300, 1, 0, 0]
    assert when.soon(at(22, 5)) and not when.soon(at(21, 55)) and not when.soon(at(5, 1))
    monkeypatch.setattr(crafts, "load_settings", lambda: {"self_improvement": {"from": "01:30", "to": "nonsense"}})
    assert when.hours() == ("01:30", "05:00") and when.minutes_left(at(1, 30)) == 210 and when.spoken("01:30") == "1:30 am"


def test_any_time_needs_power_and_five_quiet_minutes_but_not_the_night(free):
    free["left"] = 0  # noon
    assert when.held_back(False, False).startswith("Starts at 11 pm") and when.held_back(False, False, "anytime") == ""
    free["power"] = False
    assert "Until then it can sleep" in when.held_back(False, False, "anytime")
    free.update(power=True, away=299)
    assert "5 minutes" in when.held_back(False, False, "anytime") and when.quiet_needed("anytime") == 300 and when.quiet_needed("nights") == 600
    free["away"] = 300
    assert when.held_back(False, False, "anytime") == "" and "your own task" in when.held_back(False, True, "anytime")
    free["away"] = 20
    assert when.held_back(True, False, "anytime") == ""  # 20 seconds is still away; a touch before that stops it
    free["away"] = 19
    assert when.held_back(True, False, "anytime")


def test_ahead_in_each_mode(monkeypatch):
    monkeypatch.setattr(crafts, "load_settings", lambda: {})
    at = lambda h, m=0, day=16: dt.datetime(2026, 12, day, h, m).timestamp()
    assert when.ahead("off", at(12)) == []
    assert when.ahead("anytime", at(12)) == [[at(12), at(12) + 86400]]
    assert when.ahead("nights", at(12)) == [[at(23), at(5, 0, 17)]]
    assert when.ahead("nights", at(2)) == [[at(2), at(5)], [at(23), at(2, 0, 17)]]  # inside the night now, and the next one starts
    assert when.ahead("nights", at(23, 30)) == [[at(23, 30), at(5, 0, 17)], [at(23, 0, 17), at(23, 30, 17)]]
    monkeypatch.setattr(crafts, "load_settings", lambda: {"self_improvement": {"from": "01:00", "to": "04:00"}})
    assert when.ahead("nights", at(12)) == [[at(1, 0, 17), at(4, 0, 17)]]


def test_a_day_begins_when_the_night_ends(monkeypatch):
    monkeypatch.setattr(crafts, "load_settings", lambda: {})
    at = lambda h, m=0, day=17: dt.datetime(2026, 12, day, h, m).timestamp()
    assert when.day(at(2)) == dt.date(2026, 12, 16) and when.day(at(4, 59)) == dt.date(2026, 12, 16)
    assert when.day(at(5)) == dt.date(2026, 12, 17) and when.day(at(23, 30)) == dt.date(2026, 12, 17)


def test_a_film_or_a_call_counts_as_being_there_by_day(free):
    free["watching"] = True
    assert "film or call" in when.held_back(False, False, "anytime")
    assert when.held_back(True, False, "anytime") == "" and when.held_back(False, False) == ""  # its own work doesn't stop itself, and a night isn't lost


def test_the_screen_assertion_is_read(monkeypatch):
    said = {"text": "   PreventUserIdleDisplaySleep    1\n"}
    monkeypatch.setattr(when.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": said["text"]}))
    assert when.watching()
    said["text"] = "   PreventUserIdleDisplaySleep    0\n   InternalPreventDisplaySleep    1\n"
    assert not when.watching()


def test_a_dead_battery_reading_counts_as_unplugged(monkeypatch):
    def none(*a, **k):
        raise OSError("no pmset")
    monkeypatch.setattr(when.subprocess, "run", none)
    assert when.plugged_in() is False and when.away() == 0.0


@pytest.fixture
def book(tmp_path):
    b = store.Book(tmp_path / "project")
    b.set_up()
    return b


def test_a_new_project_has_its_charter_and_first_ideas_once(book):
    seeds = json.loads((store.HERE / "seeds.json").read_text())
    assert len(book.d["ideas"]) == len(seeds) and (book.root / "CHARTER.md").exists()  # none is taken for another one
    (book.root / "CHARTER.md").write_text("mine")
    book.d["ideas"].clear()
    book.save()
    again = store.Book(book.root)
    again.set_up()
    assert not again.d["ideas"] and (book.root / "CHARTER.md").read_text() == "mine"


def test_every_area_gets_its_share(book):
    book.d["studied"] = {a: time.time() for a in store.areas()}
    assert book.choose()[1]["area"] == "ux"  # the heaviest first
    book.took("ux", 90)
    second = book.choose()[1]["area"]
    assert second in ("design", "output", "fixes")
    for a in ("design", "output", "fixes", "speed", "cache", "models", "code"):
        book.took(a, 60 * store.areas()[a]["weight"])
    assert book.choose()[1]["area"] == "ux"  # 90 minutes is less than its share of three
    book.open_ideas("cache")[0]["next"] = True
    assert book.choose()[1]["area"] == "cache"  # what the owner asked for


def test_an_area_short_of_ideas_reads_first(book):
    assert book.choose() == ("idea", book.open_ideas("ux")[0])
    for x in book.open_ideas("ux")[1:]:
        x["status"] = "dropped"
    assert book.choose() == ("study", "ux")
    book.d["studied"]["ux"] = time.time()
    assert book.choose()[0] == "idea"


def test_lessons_keep_their_source_and_dont_repeat(book):
    row = {"lesson": "Body text of 16 to 18 px reads best — always", "here": "Use 17 px", "source": "https://example.com/type"}
    assert book.learn("design", [row, {"lesson": ""}]) == 1
    assert book.learn("design", [{**row, "lesson": "Body text reads best at 16 to 18 px"}]) == 0
    text = book.lessons("design")
    assert "](https://example.com/type)" in text and "—" not in text


def test_the_numbers_never_hold_what_was_said(tmp_path):
    d = tmp_path / "1216-aaaaaa"
    d.mkdir()
    (d / "meta.json").write_text(json.dumps({"id": d.name, "title": "Secret plan", "dir": "/x"}))
    (d / "events.jsonl").write_text("\n".join(json.dumps(e) for e in [
        {"type": "user", "text": "the secret words"},
        {"type": "update", "update": {"sessionUpdate": "tool_call", "toolCallId": "1", "_meta": {"toolName": "run_shell_command"}, "rawInput": {"command": "cat secret.txt"}}},
        {"type": "update", "update": {"sessionUpdate": "tool_call_update", "toolCallId": "1", "status": "failed", "_meta": {"toolName": "run_shell_command"},
                                      "content": [{"type": "content", "content": {"type": "text", "text": "ModuleNotFoundError: No module named 'secret_module'"}}]}},
        {"type": "model_call", "prompt_tokens": 100, "completion_tokens": 5, "ttft_s": 1.0},
        {"type": "turn_end", "stopReason": "end_turn", "seconds": 9}]))
    use = signals.real_use(tmp_path)
    assert use["chats"] == 1
    for area in store.areas():
        assert "secret" not in (json.dumps(use) + signals.told(area, store.HERE.parent.parent, use)).lower()


def test_an_old_record_with_a_switch_becomes_a_mode(tmp_path):
    def reopen(**kw):
        (tmp_path / ".state").mkdir(exist_ok=True)
        (tmp_path / ".state" / "state.json").write_text(json.dumps(kw))
        return store.Book(tmp_path).d
    assert reopen(on=True)["mode"] == "nights" and "on" not in reopen(on=True)
    assert reopen(on=False)["mode"] == "off" and reopen(on=False)["effort"] == "xhigh"
    assert reopen(mode="anytime", effort="default")["mode"] == "anytime" and reopen(mode="anytime", effort="default")["effort"] == "default"
    assert reopen(mode="weekends", effort="max")["mode"] == "off" and reopen(mode="weekends", effort="max")["effort"] == "xhigh"


def test_nothing_to_think_about_until_an_area_is_20_hours_old(book):
    book.d["studied"] = {a: time.time() for a in store.areas()}
    assert book.to_think() is None
    book.d["studied"]["code"] = time.time() - 21 * 3600
    assert book.to_think() == "code"
