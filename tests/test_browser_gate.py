"""Sending, paying and publishing from the browser wait for the user: the daemon's half of the stop."""
import pytest

from test_reviewer import FakeS, _gateway, _setup


class Br:
    def __init__(self, verdict):
        self.verdict, self.granted = verdict, []

    async def check(self, s, name, args):
        if self.verdict == "broken":
            raise RuntimeError("boom")
        if self.verdict == "cannot":
            raise ValueError("no such control")
        return self.verdict, 'Click "Send" on mail.example.com', ("u", "Send", "click") if self.verdict == "stop" else None

    async def picture(self, s):
        return "browser-1.jpg"

    def grant(self, s, key):
        self.granted.append(key)


def ask(monkeypatch, verdict, answer="deny", decision="approve"):
    """The reviewer here approves everything, so a stop that reached it would go through."""
    me, params, calls = _setup(monkeypatch, "allow", decision)
    me.browser = Br(verdict)
    params["toolCall"] = {"kind": "search", "rawInput": {"action": "click", "ref": 3}, "_meta": {"toolName": "mcp__web__browser_act"}}
    s = FakeS()
    option, asked = _gateway(me, s, params, answer)
    return option, asked, me.browser.granted, calls, s


def test_a_stop_goes_to_the_user_and_never_to_the_reviewer(monkeypatch):
    option, asked, granted, calls, s = ask(monkeypatch, "stop")
    assert (option, asked, granted, calls) == ("n", True, [], [])
    card = next(d for k, d in s.events if k == "parked")
    assert card["action"] == 'Click "Send" on mail.example.com' and "always wait" in card["reason"]
    assert card["shot"] == "browser-1.jpg"  # what would go out, and to whom


def test_an_approval_lets_that_one_click_through(monkeypatch):
    option, asked, granted, _, _ = ask(monkeypatch, "stop", "approve")
    assert (option, asked, granted) == ("y", True, [("u", "Send", "click")])


@pytest.mark.parametrize("verdict", ["ok", "cannot"])
def test_browsing_goes_ahead_without_asking(monkeypatch, verdict):
    option, asked, granted, _, _ = ask(monkeypatch, verdict)
    assert (option, asked, granted) == ("y", False, [])


def test_a_check_that_breaks_grants_nothing(monkeypatch):
    assert ask(monkeypatch, "broken", "approve")[2] == []
