# Battery scores

One line per graded run, newest last. Grades are 1 to 5 per rubric dimension (see README.md). "Harness" is wall time, model calls and peak prompt tokens.

| Date | Task | Run | Grades | Harness | What changed before this run |
|---|---|---|---|---|---|
| 2026-12-10 | email-reply | 1 | purpose 5, fit 5, voice 4, ready 4 | 443 s (parked 6.7 min on an approval), 3 calls, 12K | baseline; found that LumaCode's own tools were parked by the policy (fixed in 4568bb8) |
| 2026-12-10 | deck-proposal | 1 | storytelling 4, framing 4, visual 4, aesthetics 3, voice 4, compat untested | 107 s, 9 calls, 20.8K | baseline with deck craft guide and voice skill |
| 2026-12-10 | deck-proposal | 2 (fixture re-render) | aesthetics 3 -> 4 by eye: exec summary, scorecard, centred layouts, labelled bars | n/a (same spec) | deck visual pass (12d62fd) |
| 2026-12-10 | email-reply | 2 (runner) | checks 5/5 | 56 s, 5 calls, 16.6K | policy fix, runner |
| 2026-12-10 | deck-iterate | 1 | framing 4, visual 3, aesthetics 3, faithfulness 2 | 73 s, 8 calls | baseline: import + rebuild loses the owner's template |
| 2026-12-10 | doc-memo | 1 | structure 5, clarity 4, finish 3, voice 4 | turn cut by daemon restart after build | baseline |
