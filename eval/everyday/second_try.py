"""Replays the second reader over a finished run's answers, without running the tasks again. About 3 minutes.
  .venv/bin/python eval/everyday/second_try.py dev main [task ...]"""
import asyncio, json, os, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent; sys.path[:0] = [str(HERE.parent.parent)]
os.environ.setdefault("LUMACODE_HOME", str(HERE / "runs" / "home"))
from lumacode import second
async def one(S, N, t, sem):
    d = HERE / "runs" / S / N / t; a = json.loads((d / "answer.json").read_text()); ask = json.loads((HERE / S / t / "task.json").read_text())["prompt"]
    ev = [json.loads(l) for l in open(d / "events.jsonl")]
    async with sem: n, r = await second.look(ask, ev, str(d / "work"), a["reply"], a["draft"])
    (d / "second.json").write_text(json.dumps({"note": n, **r}, indent=1))
    print(f"## {t}: reader {r['read_s']}s, search {r['search_s']}s {r.get('odd','')}"); [print("  LIMIT", x) for x in r["limits"]]
    for p in r["problems"]: print(f"  PROBLEM {str(p.get('quote'))[:90]!r}: {str(p['wrong'])[:260]} => {str(p.get('right'))[:120]}")
    for x in r["lookup"]: print(f"  LOOKUP {str(x.get('claim'))[:120]} [{x['search'][:70]}]")
async def main():
    S, N, *only = sys.argv[1:]; sem = asyncio.Semaphore(2)
    ts = only or sorted(p.parent.name for p in (HERE / "runs" / S / N).glob("*/answer.json"))
    await asyncio.gather(*(one(S, N, t, sem) for t in ts))
asyncio.run(main())
