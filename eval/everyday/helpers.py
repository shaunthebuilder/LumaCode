"""Turns helper-agent answers (REPLY.md + transcript) into answer.json, so another model is scored like LumaCode.
  python3 helpers.py SET NAME task=agentid ..."""
import json, sys
from pathlib import Path
from run import HERE, URL
T = Path(sys.argv[1]); S, N = sys.argv[2:4]
for pair in sys.argv[4:]:
    t, a = pair.split("="); d = HERE / "runs" / S / N / t; ev = [json.loads(l) for l in open(T / f"{a}.output")]
    tool = json.dumps([e for e in ev if e.get("type") == "user"][1:])
    ts = [e["timestamp"] for e in ev if e.get("timestamp")]
    from datetime import datetime as D
    f = lambda x: D.fromisoformat(x.replace("Z", "+00:00"))
    (d / "answer.json").write_text(json.dumps({"task": t, "status": "turn_end", "wall": round((f(ts[-1]) - f(ts[0])).total_seconds()), "reply": (d / "REPLY.md").read_text(), "draft": "", "asked": [],
        "seen": sorted(set(URL.findall(tool.replace("\\n", " ").replace("\\", " "))))}, indent=1))
