"""Cloud models against pretend services: both formats, what goes back with the history, and what must never leave."""
import asyncio
import json
import logging
import time
from collections import OrderedDict
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from lumacode import checks, cloud, crafts, judge, keys, kinds, models, reviewer, vision
from lumacode.gateway import Gateway

KEY = "sk-test-very-secret-42"
OPUS = {"id": "opus", "name": "Opus", "adaptive": True, "efforts": ["low", "high"], "effort": "high", "vision": True, "max_output": 128000}


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(crafts.config, "DATA", tmp_path)
    monkeypatch.setattr(keys, "get", lambda name: KEY)
    monkeypatch.setattr(cloud, "_REFUSED", {})

    def write(local=(), services=()):
        (tmp_path / "settings.json").write_text(json.dumps({"models": list(local), "cloud": list(services)}))
    write()
    return write


class Service:
    """Answers from a list of replies: a dict (JSON), a list of events (a stream), or (status, body, headers)."""

    def __init__(self, *replies, cut=None):
        self.replies, self.seen, self.heads, self.cut = list(replies), [], [], cut

    async def start(self):
        async def answer(req):
            self.seen.append(await req.json())
            self.heads.append(dict(req.headers))
            x = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
            if isinstance(x, tuple):
                return web.json_response(x[1], status=x[0], headers=x[2] if len(x) > 2 else None)
            if isinstance(x, dict):
                return web.json_response(x)
            raw = b"".join(b"event: x\ndata: " + json.dumps(e).encode() + b"\n\n" for e in x)
            r = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await r.prepare(req)
            step = self.cut or len(raw)
            for i in range(0, len(raw), step):
                await r.write(raw[i:i + step])
                if self.cut:
                    await asyncio.sleep(0)
            return r
        app = web.Application()
        app.router.add_post("/v1/messages", answer)
        app.router.add_post("/v1/chat/completions", answer)
        app.router.add_post("/v1/judgments", answer)
        app.router.add_get("/v1/models", lambda r: web.json_response({"data": [{"id": "m"}]}))
        self.server = TestServer(app)
        await self.server.start_server()
        self.url = str(self.server.make_url("/v1"))
        return self

    def entry(self, fmt="claude", sid="svc", *ms):
        return {"id": sid, "name": "Svc", "url": self.url, "format": fmt, "models": list(ms or [OPUS])}


def sess(**meta):
    ev = []

    async def emit(t, d):
        ev.append((t, d))
    return SimpleNamespace(meta=meta, emit=emit, events=ev, busy=True)


def gate(**sessions):
    g = Gateway(SimpleNamespace(sessions=sessions))
    g.naps = []

    async def nap(d):
        g.naps.append(d)
    g.sleep = nap
    return g


async def stream(c, body, sid="one"):
    """Send a streamed call; returns (status, raw text, the message rebuilt as Qwen Code would)."""
    r = await c.post(f"/s/{sid}/v1/chat/completions", json={"model": "x", "stream": True, **body})
    raw = (await r.read()).decode()
    msg, calls = {"role": "assistant", "content": "", "reasoning_content": ""}, {}
    for ln in raw.splitlines():
        if ln.startswith("data:") and ln[5:].strip() != "[DONE]":
            for ch in json.loads(ln[5:]).get("choices") or []:
                d = ch["delta"]
                for k in ("content", "reasoning_content"):
                    msg[k] += d.get(k) or ""
                for t in d.get("tool_calls") or []:
                    x = calls.setdefault(t["index"], {"id": t.get("id"), "type": "function", "function": {"name": "", "arguments": ""}})
                    for k, v in t["function"].items():
                        x["function"][k] += v or ""
                msg["finish"] = ch.get("finish_reason") or msg.get("finish")
    return r.status, raw, {**msg, **({"tool_calls": [calls[i] for i in sorted(calls)]} if calls else {})}


TOOL = [{"type": "function", "function": {"name": "read_file", "description": "read", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}]
TURN = [
    {"type": "message_start", "message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": 90, "cache_creation_input_tokens": 5}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Need the file – é."}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "SIG=="}},
    {"type": "content_block_stop", "index": 0},
    {"type": "ping"},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Reading it."}},
    {"type": "content_block_stop", "index": 1},
    {"type": "content_block_start", "index": 2, "content_block": {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {}}},
    {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": "{\"path\": \"/a b/"}},
    {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": "é\\n.txt\"}"}},
    {"type": "content_block_stop", "index": 2},
    {"type": "content_block_start", "index": 3, "content_block": {"type": "tool_use", "id": "toolu_2", "name": "list", "input": {}}},
    {"type": "content_block_stop", "index": 3},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 33}},
    {"type": "message_stop"}]
DONE = [{"type": "message_start", "message": {"usage": {"input_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "All done."}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}}, {"type": "message_stop"}]


@pytest.mark.parametrize("cut", [None, 7])
def test_a_claude_tool_loop_keeps_its_thinking(home, cut):
    async def go():
        a = await Service(TURN, DONE, cut=cut).start()
        home(services=[a.entry()])
        s = sess(model="svc:opus", reasoning_effort="low")
        g = gate(one=s)
        async with TestClient(TestServer(g.app())) as c:
            ask = [{"role": "system", "content": "Be good."}, {"role": "user", "content": "Read it"}]
            status, raw, msg = await stream(c, {"messages": ask, "tools": TOOL, "temperature": 0.7})
            assert status == 200 and msg["finish"] == "tool_calls" and raw.rstrip().endswith("data: [DONE]")
            assert msg["content"] == "Reading it." and msg["reasoning_content"] == "Need the file – é."
            assert [t["id"] for t in msg["tool_calls"]] == ["toolu_1", "toolu_2"]
            assert json.loads(msg["tool_calls"][0]["function"]["arguments"]) == {"path": "/a b/é\n.txt"}
            assert json.loads(msg["tool_calls"][1]["function"]["arguments"]) == {}
            first = a.seen[0]
            assert first["model"] == "opus" and first["output_config"] == {"effort": "low"} and "temperature" not in first
            assert first["system"] == [{"type": "text", "text": "Be good.", "cache_control": {"type": "ephemeral"}}]
            assert "[Harness reminder" not in json.dumps(first)
            # Qwen Code sends the turn back without the thinking; Claude gets it as it wrote it
            back = {k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")}
            _, _, end = await stream(c, {"messages": ask + [back, {"role": "tool", "tool_call_id": "toolu_1", "content": "hello"},
                                                            {"role": "tool", "tool_call_id": "toolu_2", "content": ""}], "tools": TOOL})
            assert end["content"] == "All done." and end["finish"] == "stop"
        turn, results = a.seen[1]["messages"][1:]
        assert turn["content"][0] == {"type": "thinking", "thinking": "Need the file – é.", "signature": "SIG=="}
        assert [b["type"] for b in turn["content"]] == ["thinking", "text", "tool_use", "tool_use"]
        assert turn["content"][2]["input"] == {"path": "/a b/é\n.txt"} and turn["content"][3]["input"] == {}
        assert [b["tool_use_id"] for b in results["content"]] == ["toolu_1", "toolu_2"]
        call = [d for t, d in s.events if t == "model_call"][0]
        assert (call["prompt_tokens"], call["cached_tokens"], call["completion_tokens"]) == (105, 90, 33)
        await g.http.close()
    asyncio.run(go())


def test_what_claude_is_sent():
    here = {**OPUS, "model": "opus", "cloud": True, "format": "claude", "service": "a", "service_name": "A", "url": "https://api.anthropic.com/v1"}
    other = {**here, "url": "https://llm.example.com/v1", "vision": False}
    pic = {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}
    body = {"stream": True, "max_tokens": 999999, "temperature": 1, "top_p": 1, "tool_choice": "required", "tools": TOOL, "stop": "END", "messages": [
        {"role": "user", "content": [{"type": "text", "text": " "}, {"type": "text", "text": "look"}, pic]},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "t1", "function": {"name": "read_file", "arguments": "{bad"}}]},
        {"role": "tool", "tool_call_id": "t1", "content": [{"type": "text", "text": "x"}]},
        {"role": "user", "content": "go on"}, {"role": "system", "content": "late"}, {"role": "assistant", "content": ""}]}
    out = cloud.to_claude(body, here, OrderedDict())
    assert out["max_tokens"] == 64000 and out["tool_choice"] == {"type": "auto"} and out["stop_sequences"] == ["END"]
    assert not {"temperature", "top_p", "top_k"} & set(out) and out["tools"][0]["eager_input_streaming"] is True
    assert out["thinking"]["block_binding"] == {"prefix_mismatch_behavior": "drop_block"}
    u, a, r = out["messages"]
    assert u["content"] == [{"type": "text", "text": "look"}, {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}]
    assert a["content"] == [{"type": "tool_use", "id": "t1", "name": "read_file", "input": {}}]
    assert [b["type"] for b in r["content"]] == ["tool_result", "text", "text"] and r["content"][-1]["cache_control"]
    out = cloud.to_claude(body, other, OrderedDict())
    assert out["messages"][0]["content"][1] == {"type": "text", "text": cloud.NO_PICTURE}
    assert "block_binding" not in out["thinking"] and "eager_input_streaming" not in out["tools"][0]
    h, o = cloud.headers(here, KEY), cloud.headers(other, KEY)
    assert h["x-api-key"] == KEY and "Authorization" not in h and h["anthropic-version"] == "2026-10-21" and "thinking-binding" in h["anthropic-beta"]
    assert o["Authorization"] == f"Bearer {KEY}" and o["anthropic-version"] == "2023-06-01" and "anthropic-beta" not in o


def test_a_refusal_and_an_error_part_way_are_said_in_the_chat(home):
    async def go():
        no = [TURN[0], {"type": "message_delta", "delta": {"stop_reason": "refusal", "stop_details": {"category": "cyber", "explanation": "Not this."}}}]
        broke = DONE[:3] + [{"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}]
        a = await Service(no, broke).start()
        home(services=[a.entry()])
        g = gate(one=sess(model="svc:opus"))
        async with TestClient(TestServer(g.app())) as c:
            m = {"messages": [{"role": "user", "content": "x"}], "tools": TOOL}
            _, _, msg = await stream(c, m)
            assert msg["content"] == "Claude declined this request (cyber). Not this." and msg["finish"] == "stop"
            _, _, msg = await stream(c, m)
            assert msg["content"] == "All done.\n\n[Svc stopped with an error: Overloaded]" and msg["finish"] == "stop"
        await g.http.close()
    asyncio.run(go())


def test_openai_format_learns_what_a_service_refuses_and_carries_signatures(home):
    sig = {"google": {"thought_signature": "TS"}}
    first = [{"choices": [{"index": 0, "delta": {"reasoning": "hm", "reasoning_details": [{"type": "x"}]}}]},
             {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "c1", "type": "function", "extra_content": sig,
                                                                 "function": {"name": "read_file", "arguments": "{}"}}]}}]},
             {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}]
    end = [{"choices": [{"index": 0, "delta": {"content": "ok"}}]}, {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]

    async def go():
        a = await Service((400, {"error": {"message": "Unsupported parameter: 'max_tokens'. Use max_completion_tokens"}}),
                          (400, {"error": {"message": "reasoning_effort isn't supported with tools"}}), first, end).start()
        home(services=[a.entry("openai", "svc", {**OPUS, "vision": False})])
        g = gate(one=sess(model="svc:opus"))
        ask = {"tools": TOOL, "max_tokens": 50, "temperature": 0.7, "top_k": 20, "chat_template_kwargs": {}, "messages": [
            {"role": "user", "content": [{"type": "text", "text": "a"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,QQ=="}}]}]}
        async with TestClient(TestServer(g.app())) as c:
            _, _, msg = await stream(c, ask)
            assert msg["reasoning_content"] == "hm" and msg["tool_calls"][0]["id"] == "c1"
            back = {"role": "assistant", "content": "", "reasoning_content": "hm", "tool_calls": msg["tool_calls"]}
            await stream(c, {**ask, "messages": ask["messages"] + [back, {"role": "tool", "tool_call_id": "c1", "content": "r"}]})
        assert len(a.seen) == 4 and all(h["Authorization"] == f"Bearer {KEY}" for h in a.heads)
        assert a.seen[0]["model"] == "opus" and a.seen[0]["reasoning_effort"] == "high" and "parallel_tool_calls" not in a.seen[0]
        assert not {"temperature", "top_k", "chat_template_kwargs"} & set(a.seen[0])
        assert a.seen[0]["messages"][0]["content"][1] == {"type": "text", "text": cloud.NO_PICTURE}
        for x in a.seen[2:]:
            assert x["max_completion_tokens"] == 50 and "max_tokens" not in x and "reasoning_effort" not in x
        turn = a.seen[3]["messages"][1]
        assert turn["tool_calls"][0]["extra_content"] == sig and turn["reasoning_details"] == [{"type": "x"}] and "reasoning_content" not in turn
        await g.http.close()
    asyncio.run(go())


def test_waiting_and_giving_up(home, caplog):
    caplog.set_level(logging.DEBUG)

    async def go():
        busy = (429, {"error": {"message": "slow down"}}, {"Retry-After": "7"})
        a = await Service(busy, DONE, (401, {"error": {"message": f"bad key {KEY}"}}),
                          (429, {"error": {"code": "insufficient_quota", "message": "billing"}})).start()
        home(services=[a.entry()])
        s = sess(model="svc:opus")
        g = gate(one=s)
        ask = {"messages": [{"role": "user", "content": "x"}], "tools": TOOL}
        async with TestClient(TestServer(g.app())) as c:
            assert (await stream(c, ask))[2]["content"] == "All done." and g.naps == [7.0]
            texts = []
            for want in ("Svc refused the key. Check it in Settings.", "Svc says the account is out of credit."):
                n = len(a.seen)
                status, raw, _ = await stream(c, ask)
                assert status == 400 and json.loads(raw)["error"]["message"] == want and len(a.seen) == n + 1
                assert ("notice", {"text": want}) in s.events
                texts.append(raw)
        assert KEY not in json.dumps(s.events) + "".join(texts) + caplog.text
        await g.http.close()
    asyncio.run(go())


def test_a_cloud_chat_takes_no_turn_on_this_mac(home):
    async def go():
        a, b = await Service(DONE).start(), await Service({"choices": [{"message": {"content": "hi"}}]}).start()
        home([{"id": "local", "url": b.url, "load": ["x"]}], [a.entry()])
        far, near = sess(model="svc:opus"), sess(model="local")
        g = gate(one=far, two=near)
        far.model_used = time.monotonic()
        await g.gate.acquire()  # this Mac's one slot is taken
        async with TestClient(TestServer(g.app())) as c:
            assert (await asyncio.wait_for(stream(c, {"messages": [{"role": "user", "content": "x"}], "tools": TOOL}), 5))[0] == 200
            assert g._others_using(near, models.find("local")) is None
            assert (await (await c.get("/s/one/v1/models")).json())["data"][0]["id"] == "svc:opus"
        await g.http.close()
    asyncio.run(go())


CFG = {"url": "http://127.0.0.1:9/v1/judgments", "timeout_s": 5}


def test_a_local_chat_never_reaches_a_cloud_model(home, monkeypatch, tmp_path):
    async def go():
        a = await Service({"content": [{"type": "text", "text": "allow"}], "stop_reason": "end_turn"}).start()
        home([{"id": "local", "url": "http://127.0.0.1:9/v1"}], [a.entry()])
        monkeypatch.setattr(vision, "collect", lambda p, r: ("image", []))
        for mid in ("local", None, "gone:model", "svc:removed"):
            cfg = await models.route(CFG, mid)
            assert "cloud" not in cfg
            assert (await judge.judge("rm x", "do it", "/p", cfg))["verdict"] == "park"
            assert (await reviewer.review("rm x", "do it", "/p", {**cfg, "url": "http://127.0.0.1:9/v1/chat/completions"}))["decision"] != "approve"
            assert (await kinds.pick("write a memo", cfg))["kind"] == "build"
            for call in (checks.ask("q", model=mid), vision.review("x.png", tmp_path, model=mid), models.choose("q", {}, judge.OPTIONS, mid)):
                with pytest.raises(Exception):
                    await call
        assert a.seen == []
    asyncio.run(go())


def test_who_judges_a_cloud_chat(home):
    async def go():
        def says(t):
            return {"content": [{"type": "text", "text": t}], "stop_reason": "end_turn"}
        a = await Service(says("allow"), says("escalate"), says("Allow, I think"), (500, {}), says("write"), says("seen")).start()
        home([{"id": "local", "url": "http://127.0.0.1:9/v1"}], [a.entry()])
        cfg = await models.route(CFG, "svc:opus")
        got = [await judge.judge("ls", "list", "/p", cfg) for _ in range(4)]
        assert [x["verdict"] for x in got] == ["allow", "park", "park", "park"] and got[0]["by"] == "Opus"
        assert (await kinds.pick("a memo", cfg))["kind"] == "write"
        assert await checks.ask("what's here?", model="svc:opus") == "seen"
        b = await Service({"option_ids": ["allow", "escalate"], "probabilities": [0.97, 0.03]}).start()
        home([{"id": "local", "url": b.url}], [a.entry()])  # now the local model is up
        n = len(a.seen)
        cfg = await models.route({**CFG, "url": b.url + "/judgments"}, "svc:opus")
        assert "cloud" not in cfg and cfg["model"] == "local"
        assert (await judge.judge("ls", "list", "/p", cfg))["verdict"] == "allow" and len(a.seen) == n
        assert (await models.choose("q", {}, judge.OPTIONS, "svc:opus"))["allow"] == 0.97 and len(a.seen) == n
    asyncio.run(go())


def test_the_picker_and_the_rules_for_an_address(home):
    async def go():
        home([{"id": "local", "url": "http://127.0.0.1:9/v1", "load": ["x"]}],
             [{"id": "svc", "name": "Svc", "url": "https://x.example/v1", "format": "claude", "models": [OPUS]},
              {"id": "bad", "name": "Bad", "url": "http://x.example/v1", "format": "openai", "models": [OPUS]}])
        st = await models.status()
        assert st["models"] == ["local", "svc:opus"] and st["cloud"] == {"svc:opus": "Svc"} and st["loaded"] == [] and st["reachable"]
        assert st["efforts"]["svc:opus"] == {"efforts": ["low", "high"], "default": "high"}
        assert models.find(None)["id"] == "local" and models.find("svc:opus")["model"] == "opus"
        assert (await models.up())["id"] == "local"
    asyncio.run(go())
    ok = {"id": "x", "name": "X", "url": "https://a.example/v1", "format": "openai"}
    assert cloud.valid(ok) is None and cloud.valid({**ok, "url": "http://127.0.0.1:9/v1"}) is None
    for bad in ({"url": "http://a.example"}, {"url": "https://u:p@a.example"}, {"url": "ftp://a"}, {"url": ""}, {"format": "x"}, {"id": "A b"}, {"name": ""}):
        assert cloud.valid({**ok, **bad})


def test_the_list_of_models_is_read_from_each_kind_of_service():
    yes, no = {"supported": True}, {"supported": False}
    got = cloud._model({"id": "c", "display_name": "C", "max_input_tokens": 9, "max_tokens": 5, "capabilities": {
        "image_input": yes, "thinking": {"types": {"adaptive": yes}}, "effort": {"low": yes, "high": yes, "xhigh": no, "max": yes}}}, {"format": "claude"})
    assert got == {"id": "c", "name": "C", "context": 9, "max_output": 5, "vision": True, "adaptive": True, "efforts": ["low", "high"], "effort": "high"}
    o = {"format": "openai"}
    assert cloud._model({"id": "text-embedding-3"}, o) is None
    assert cloud._model({"id": "models/gemini-3-pro"}, o)["efforts"] and not cloud._model({"id": "gemini-2.0-flash"}, o)["efforts"]
    r = cloud._model({"id": "a/b", "context_length": 7, "architecture": {"input_modalities": ["text"]}, "supported_parameters": ["tools"]}, o)
    assert r["vision"] is False and r["context"] == 7 and r["efforts"] == []
