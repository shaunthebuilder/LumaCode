"""The guard against an agent going round in circles (gateway.Repeats). Replayed over the 83 chats of 2026-12-13 it
fires in the two that looped and nowhere else."""
import asyncio
import json
from types import SimpleNamespace

from lumacode.gateway import REPEAT_NUDGE, REPEAT_STOP, Gateway, Repeats, place_cards


def _run(calls, r=None, msgs=None):
    """calls: (name, args, result). Returns the count after each, as one request per call."""
    r, msgs, out = r or Repeats(), msgs if msgs is not None else [{"role": "user", "content": "go"}], []
    for name, args, result in calls:
        i = f"c{len(msgs)}"
        msgs += [{"role": "assistant", "tool_calls": [{"id": i, "function": {"name": name, "arguments": json.dumps(args)}}]},
                 {"role": "tool", "tool_call_id": i, "content": result}]
        out.append(r.note(msgs))
    return out


def test_the_same_few_searches_over_and_over_are_counted():
    three = [("web_search", {"query": q}, f"results for {q}") for q in ("tiger", "mosque", "delimitation")]
    assert _run(three * 4) == [0, 0, 0] + list(range(1, 10))
    assert _run(three * 2 + [("web_search", {"query": "new"}, "r")] + three) == [0, 0, 0, 1, 2, 3, 0, 1, 2, 3]


def test_work_that_moves_on_is_never_counted():
    test = ("shell", {"command": "pytest -q"}, "1 failed in 0.31s")
    edits = [c for n in range(12) for c in (("edit", {"new": n}, "ok"), test)]
    assert max(_run(edits)) == 1  # the same failing test after each edit
    assert max(_run([("read_file", {"p": "log"}, f"line {n}") for n in range(12)])) == 0  # a log that moves
    assert max(_run([("shell", {"command": "sleep 30; cat status"}, "running")] * 12)) == 0  # waiting on purpose
    assert _run([("shell", {"command": "pytest -q"}, f"1 failed in 0.{n}s") for n in range(4)])[-1] == 3  # only the time differs


def test_a_resent_request_counts_once_and_a_summary_starts_again():
    r, msgs = Repeats(), [{"role": "user", "content": "go"}]
    _run([("t", {}, "same")] * 6, r, msgs)
    assert r.note(msgs) == r.note(msgs) == 5
    assert r.note([{"role": "user", "content": "summary"}]) == 0


def _session():
    said, stopped = [], []

    async def emit(kind, ev):
        said.append((kind, ev))

    async def stop():
        stopped.append(True)
    return SimpleNamespace(emit=emit, stop=stop, meta={}), said, stopped


def test_the_model_is_told_once_per_streak_and_then_the_turn_ends():
    s, said, stopped = _session()
    gw, gone = Gateway.__new__(Gateway), SimpleNamespace(transport=None)
    msgs, seen = [{"role": "user", "content": "go"}], []

    async def go():
        for n in range(REPEAT_STOP + 1):
            msgs.extend([{"role": "assistant", "tool_calls": [{"id": f"c{n}", "function": {"name": "t", "arguments": "{}"}}]},
                         {"role": "tool", "tool_call_id": f"c{n}", "content": "same"}])
            seen.append(await gw._repeating(gone, s, {"messages": msgs, "tools": [{}]}))
    asyncio.run(go())
    assert [bool(m) for m, _ in seen] == [False] * REPEAT_NUDGE + [True] * (REPEAT_STOP - REPEAT_NUDGE) + [False]
    assert len({m for m, _ in seen if m}) == 1 and "this call: t {}" in seen[REPEAT_NUDGE][0]  # the same words, so it's placed once
    assert seen[-1][1].status == 400 and stopped == [True]
    assert [e["action"] for k, e in said if k == "repeat_guard"] == ["nudge", "stop"]


def test_without_a_card_only_earlier_ones_are_put_back():
    msgs, cards = [{"role": "user", "content": "go"}], []
    assert place_cards(msgs, cards, None) == msgs and not cards
    told = place_cards(msgs, cards, "stop repeating")
    more = msgs + [{"role": "assistant", "content": "ok"}]
    assert place_cards(more, cards, None) == told + more[1:]
