import asyncio
import json
from pathlib import Path

from lumacode import mcp_http


class Sess:
    def __init__(self, d):
        self.meta, self.plan, self.events = {"dir": str(d), "kind": "write"}, [], []

    async def emit(self, k, data):
        self.events.append((k, data))


def draft(s, args):
    m = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "email_draft", "arguments": args}}
    return asyncio.run(mcp_http.handle(s, m))["result"]


def test_email_draft_files_and_issues(tmp_path):
    s = Sess(tmp_path)
    body = "I hope this email finds you well — quick one.\n\n- **one**\n- [link](https://x.org)\n\nPlease do not hesitate to ask <b>."
    r = draft(s, {"body": body, "subject": "Q3 plan", "to": "sam@x.org"})
    assert not r["isError"]
    out = json.loads(r["content"][0]["text"])
    md, html = Path(out["path"]), Path(out["html_path"])
    assert md.parent == tmp_path / "emails" and md.name.endswith("-q3-plan.md")
    assert md.read_text().startswith("Subject: Q3 plan\nTo: sam@x.org\n")
    h = html.read_text()
    assert "<li><strong>one</strong></li>" in h and '<a href="https://x.org">link</a>' in h and "&lt;b&gt;" in h
    joined = " ".join(out["issues"])
    assert "dash" in joined and "hope this email finds you" in joined and "do not hesitate" in joined
    assert "greeting" in joined
    assert s.events[0][0] == "email" and s.events[0][1]["subject"] == "Q3 plan"


def test_email_clean_in_any_kind(tmp_path):
    out = json.loads(draft(Sess(tmp_path), {"body": "Hi Sam,\n\nCan you send the file?\n\nThanks"})["content"][0]["text"])
    assert out["issues"] == [] and out["words"] == 8
    s = Sess(tmp_path)
    s.meta["kind"] = "build"
    m = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "email_draft", "arguments": {"body": "x"}}}
    assert not asyncio.run(mcp_http.handle(s, m))["result"]["isError"]
    assert "email_draft" in [t["name"] for t in mcp_http.tool_defs("write")]
