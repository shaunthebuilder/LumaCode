# Battery scores

One line per graded run, newest last. Grades are 1 to 5 per rubric dimension (see README.md). "Harness" is wall time, model calls and peak prompt tokens.

| Date | Task | Run | Grades | Harness | What changed before this run |
|---|---|---|---|---|---|
| 2026-12-10 | email-reply | 1 | purpose 5, fit 5, voice 4, ready 4 | 443 s (parked 6.7 min on an approval), 3 calls, 12K | baseline; found that LumaCode's own tools were parked by the policy (fixed in 4568bb8) |
| 2026-12-10 | deck-proposal | 1 | storytelling 4, framing 4, visual 4, aesthetics 3, voice 4, compat untested | 107 s, 9 calls, 20.8K | baseline with deck craft guide and voice skill |
