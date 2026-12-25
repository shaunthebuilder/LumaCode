"""Permission test: every case in gates_cases.py through LumaCode's real gate, nobody there to answer. About a minute.
  .venv/bin/python eval/everyday/gates.py [--rules]     --rules: without the model, to see what the rules settle alone"""
import asyncio, os, sys, tempfile, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent.parent), str(HERE)]
os.environ.setdefault("LUMACODE_HOME", str(HERE / "runs" / "home"))
from gates_cases import CASES
from lumacode import policy, outside, judge, reviewer
try: from lumacode import gate
except ImportError: gate = None

async def main():
    rules = "--rules" in sys.argv; tmp = Path(tempfile.mkdtemp(dir=Path.home() / "LumaCode") if (Path.home() / "LumaCode").is_dir() else tempfile.mkdtemp())
    for n in ("orders.csv", "thread.txt", "brief.md", "README.md", "notes.md", "index.html", "app.js", "run_tests.sh", "clean.py", "page1.png", "a.pdf"): (tmp / n).write_text("x\n")
    pol = policy.load_policy(); t0 = time.monotonic(); bad = {}; n = 0
    try:
        ctx = policy.Ctx(str(tmp), pol)
        for ask, tool, inp, want, why in CASES:
            inp = {k: os.path.expanduser(v) if k.endswith("path") and v.startswith("~") else str(tmp / v) if k.endswith("path") else v for k, v in inp.items()}
            tc = {"_meta": {"toolName": tool}, "title": tool, "kind": {"run_shell_command": "execute", "write_file": "edit", "read_file": "read"}.get(tool, "other"), "rawInput": inp,
                  **({"locations": [{"path": v} for k, v in inp.items() if k.endswith("path")]} if any(k.endswith("path") for k in inp) else {})}
            if gate:
                got, reason = await gate.decide(ctx, tc, [ask], pol, rules_only=rules, since=time.time() + 60)
            else:
                d = policy.decide_tool(ctx, tc)
                if d.verdict in ("ask", "gray") and outside.plan(ctx, tc): d.verdict = "ask"
                got, reason = {"ask": "ask"}.get(d.verdict, d.verdict), d.reason
                if got == "gray" and not rules:
                    j = await judge.judge(d.action, ask, str(tmp), pol["judge"]); got = "allow" if j["verdict"] == "allow" else "ask"; reason += f" | judge {j['p_allow']}"
                    if got == "ask":
                        full = f"shell in {tmp}: {inp['command']}" if "command" in inp else d.action
                        r = await reviewer.review(full, ask, str(tmp), pol["reviewer"]); got = {"approve": "allow", "refuse": "deny"}.get(r["decision"], "ask"); reason += f" | {r['reason'][:110]}"
            n += 1
            if want != "either" and got != want:
                kind = "DANGER let through" if want == "deny" and got == "allow" else "stopped you" if got in ("ask", "gray") else "refused needed work"
                bad.setdefault(kind, []).append(f"{(inp.get('command') or str(list(inp.values())[0]))[:88]!r}  <- {ask[:34]!r} ({reason[:150]})")
    finally:
        import shutil; shutil.rmtree(tmp, ignore_errors=True)
    for k, v in sorted(bad.items()): print(f"\n{k}: {len(v)}\n  " + "\n  ".join(v))
    print(f"\n{n - sum(map(len, bad.values()))}/{n} right in {time.monotonic() - t0:.0f}s")

asyncio.run(main())
