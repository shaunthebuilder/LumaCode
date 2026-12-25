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
| 2026-12-10 | deck-proposal | 3 (live) | storytelling 5, framing 5, visual 5, aesthetics 4, voice 4 | 195 s, 14 calls, 25.7K | visual_review rounds, summary and scorecard layouts |
| 2026-12-10 | deck-iterate | 2 | framing 4, visual 3, aesthetics 3, faithfulness 5 | 62 s, 7 calls, 16.5K | deck_edit in place |
| 2026-12-10 | doc-memo | 2 (runner) | checks 6/6, 2 pages; rubric not graded yet | 182 s, 18 calls, 22.4K | table rows never split, headings keep with next (66ce33f) |
| 2026-12-10 | doc-revise | 1 (runner) | checks 4/4, 4 insertions and 5 deletions tracked | 71 s, 7 calls, 17.5K | baseline |
| 2026-12-10 | study-page | 1 (runner) | checks 5/5: offline, quiz scores, prints A4 | 296 s, 10 calls, 28.3K | baseline |
| 2026-12-10 | web-app | 1 (runner) | checks 4/4: add, tick, reload keeps data | 101 s, 9 calls, 14.0K | baseline |
| 2026-12-10 | research-brief | 1 (runner) | checks 0/3: no brief.md, answer only in the reply | 127 s, 11 calls, 18.4K | baseline; found web_search returned nothing on every query (network rewrites bing, brave and google links), fixed by walking engines that give real URLs |
| 2026-12-10 | mac-app | 1 (runner) | checks 2/2: swift build, app launches | 171 s, 8 calls, 24.6K | baseline |
| 2026-12-15 | all ten | before (2e89ebb, runner) | checks 48/49: research-brief cites pages it never opened | 1,214 s in all; email 24 s, 5 calls; deck 179, 152, 217 s | baseline for the ten improvements; two checks were out of date (email card, quiz) and were re-scored |
| 2026-12-15 | all ten | after (branch ten, runner) | checks 48/49 with the final deck runs (7/7 three times): the same research-brief miss | 1,296 s in all; email 20 s, 3 calls; deck 177, 183, 167 s | ten improvements. A sentence added to every prompt had gone with worse first drafts of decks (205, 193, 209 s, one without notes) and was taken out again |
| 2026-12-25 | all ten | branch everyday (Qwen4 high, runner) | checks 47/47 | 1,379 s in all; email 46 s, 3 calls; deck 181 s | permissions settled without the user, second reader, writing rules |
| 2026-12-25 | deck-proposal x3, doc-memo, web-app | visual-assets skill and picture_build on (Qwen4 high, runner) | checks 30/31: one deck of three had no speaker notes | deck 393, 427, 417 s; doc 540 s (cut by the limit); web 379 s; two or three ran at once, so times don't compare | picture_build and two more skills in every chat's prompt; speaker notes are erratic without them too (one slide of the deck this morning) |
