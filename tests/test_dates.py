"""The calendar: the dates a request means, and weekdays that don't belong to their date."""
import asyncio
import datetime as dt
import json

import pytest

from lumacode import dates, mcp_http
from tests.test_crafts import _session, home  # noqa: F401  (home is a fixture)
from tests.test_eyes import chrome

MONDAY = dt.date(2026, 12, 28)


def test_the_next_two_weeks_come_with_a_request_that_names_a_day():
    said = dates.hint("Make a poster for our school science fair on Saturday.", MONDAY)
    assert "today is Monday 28 December 2026" in said and "Sat 2 Jan" in said and "Mon 11 Jan" in said
    assert all(dates.hint(q, MONDAY) for q in ("Plan the weekend", "Remind them next week", "No meetings on Fridays", "due in 10 days", "by tomorrow"))
    assert not any(dates.hint(q, MONDAY) for q in ("One slide on the sun", "The cat sat down", "May I have a deck on March of the Penguins?", "Explain tides"))


@pytest.mark.parametrize("text, bad", [
    ("Saturday 3 January", "the nearest Saturday is 2 January"), ("Sat, 2 Jan", ""), ("Saturday, January 2nd", ""), ("Saturday the 3rd of January", "is a Sunday"), ("Thurs 31 Dec", ""),
    ("Saturday 2 January 2027", ""), ("Saturday, January 3, 2026", ""), ("Monday 1 September 1939", "is a Friday"), ("Wednesday 25 October 1917", ""), ("Wednesday 30 February", "not a date"), ("Friday 13 October 1307", "")])
def test_a_weekday_that_is_not_the_dates_own_is_named(text, bad):
    found = dates.wrong(f"Come on {text}, at ten.", "The fair is on Saturday", MONDAY)
    assert (bad in found[0]) if bad else not found


def test_a_date_without_a_year_is_left_alone_unless_the_request_names_a_day():
    assert dates.wrong("On Monday 4 August the war began.", "Tell me about 1914", MONDAY) == []


def test_the_model_gets_the_calendar_with_the_request(home):  # noqa: F811
    s = _session(home)
    asyncio.run(s._run_prompt("Tell Sam I'm away on Friday"))
    asyncio.run(s._run_prompt("Thanks"))
    assert "[Calendar, from LumaCode: today is" in s.acp.sent[0] and "[Calendar" not in s.acp.sent[1]


@chrome
def test_a_poster_with_a_wrong_day_and_no_room_to_write_hears_about_both(tmp_path):
    today = dt.date.today()
    day = next(today + dt.timedelta(i) for i in range(1, 9) if (today + dt.timedelta(i)).weekday() == 6)  # a Sunday, called Saturday
    (tmp_path / "p.html").write_text(f"<!doctype html><style>@page{{size:A4;margin:0}} body{{font:30pt Arial}} .f{{display:flex;gap:6mm}} .f span{{border-bottom:2pt solid;flex:1}} .ok{{display:inline-block;min-width:60mm;border-bottom:2pt solid}}"
                                     f"</style><h1>Science fair</h1><p>Saturday {day.day} {dates.MONTHS[day.month - 1]}</p><div class=f><div>Doors: <span>&nbsp;</span></div></div><p>Where: <span class=ok>&nbsp;</span></p>")

    class Chat:
        meta = {"dir": str(tmp_path), "last_request": "Make a poster for our school science fair on Saturday."}
        id = "x"
        async def emit(self, *a): pass
    r = asyncio.run(mcp_http._make(Chat(), "pdf_build", {"path": "p.html", "out_path": "p.pdf"}))
    said = json.dumps(r, default=str)
    assert "is a Sunday" in said and "write on after 'Doors:' is only" in said and "after 'Where:'" not in said
