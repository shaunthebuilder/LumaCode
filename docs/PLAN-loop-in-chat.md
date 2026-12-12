# Plan: goal and loop in the ordinary chat

Written 2026-12-12. Steps 0 to 4 are done (results under each). Steps 5 to 10 aren't built yet. They run in order; each has one acceptance check.

## What this is based on

Session `1212-50f259` (the Starfall game, 5 turns, 31.5 minutes of work, Extra high) and loop `1212-1431-8ec4` (Nova Storm, 28 minutes, default effort).

| Finding | Evidence |
|---|---|
| The "out of context" stop was false. | The gateway adds "Budget: call N this turn, context NK of 72K" to every model call (`lumacode/gateway.py:118`). The real window is 131K. Turn 2 ended at 75K with "this session ran out of context". |
| The same line shrank work in every turn. | The thinking text says "budget" 184 times. In turn 4 the model turned down a framework rewrite as "unrealistic" in "48K" of remaining context, and added two small effects instead. |
| 72K was never a limit. | It was the point where the gateway was meant to mask old tool output. That was never built (`docs/DESIGN.md` section 1, Compaction). |
| Compaction worked the one time it ran. | Turn 3 went from 98,771 to 11,596 tokens, and the model carried on with the same file. One case, so step 4 tests it properly. |
| The goal on the card goes stale. | `daemon.py:370` sets the goal from the first message and never changes it. After you dropped the single-file rule, the card still said "1 file HTML", and the model wrote "There's tension". |
| The model is a poor judge of "done". | Turn 3 ended "polished and done" after visual reviews of 2, 2, 3, 2 and 3 out of 5. |
| The first model call has none of LumaCode's own tools. | True in both sessions checked. The model looked for `update_plan`, didn't find it, and never used it in 5 turns, though you had asked it to plan first. |
| Enter during a run stops the run. | `ui/app.js:1881`. You can't correct it while it works, which matters far more in a 30-minute loop. |
| The separate loop wasted time a chat would have saved. | 571 of its 1,680 seconds went on a fault that the previous step had already checked and found absent. Each improvement starts in a fresh session, so it didn't know. |

The two runs used different effort levels, so they don't prove that chat beats the loop engine. Step 9 tests that.

## The design

One conversation. Goal and Loop are switches on a message, not a place you go.

- **Goal** sets the finish line. After each turn the harness uses the result itself (runs the check, opens and plays the page) and a separate critic call compares it with the goal. If something is broken or missing, the chat carries on with that list. If not, it stops.
- **Loop** sets the clock. It works the same way, but when the goal is met and time is left, it picks the next most noticeable improvement. It always has a time, 30 minutes unless you change it.
- **Both on:** the finish line is your goal text, and the clock is the limit. It stops at whichever comes first.
- **Goal alone** has no clock. It stops after three passes in a row that fix nothing, or after 2 hours.

The harness decides when it's done, never the model in the chat. That is the main difference from Qwen Code's built-in `/goal`, whose verifier only reads the transcript and only runs when the model says it has finished.

Claude Code's `/loop` means something else: repeat a prompt on an interval. LumaCode's Loop is closer to Claude Code's `/goal` with a time limit. Interval repeats are out of scope.

## Steps

### 0. Commit what's there
The loop rewrite, the game kit and the 0.3 build are uncommitted. Run the privacy grep, then commit, so this work can be undone on its own.
**Done:** commit 1003ad8, on the branch `loop-in-chat`.

### 1. Take the budget off the card
- `lumacode/gateway.py`: remove the Budget line from `build_card`, plus `CONTEXT_K` and the two arguments that fed it. Show no call count either: the model read "call 3 this turn" as a limit of three.
- `lumacode/daemon.py`: update `gateway_card`. Delete `Session.focus()` and `MAX_TURNS`, which nothing uses.
- `prompts/build.md`, `write.md`, `research.md`, under "Harness messages": "Context is managed for you. Old history is compacted automatically. Never stop, shrink or postpone work to save context or calls."
- `docs/DESIGN.md` section 1: correct the steering and compaction paragraphs.

**Check:** `tests/test_gateway.py` asserts the card has no "Budget", "context" or call count. In a live session, the model never talks about saving context.

**Done:** ca1ad1e. The card has no numbers at all. In a six-turn live build the model never mentioned running low. Not yet seen live past 27K tokens with the new card; step 9 covers that.

### 2. Keep the goal current
- `lumacode/daemon.py`: the card shows "First asked" and "Latest from the user (this wins where they differ)". A bare go-ahead ("go ahead", "yes") doesn't replace the latest request; reuse the test for that in `lumacode/reviewer.py`.
- `meta["goal"]` stays as it is, because the sidebar title uses it.

**Check:** a unit test replays the five Starfall messages. After message 4 the card says the single-file rule is gone, and after "go ahead" it still does.

**Done:** ca1ad1e. The project's `state.md` also keeps the latest request under Goal, so a new session sees it. Go-aheads have their own test (`go_ahead` in `gateway.py`): the reviewer's only counts words, and "make it blue" is a real request.

### 3. Give the first call its tools
`Session.wait_mcp` returns when Qwen Code asks for the tool list, which is before Qwen Code has registered it. Hold the first prompt until registration is done.
**Check:** in three fresh sessions, the first `model_call` event lists `mcp__luma__update_plan`.

**Done:** ca1ad1e, 3 of 3 sessions. Qwen Code has a switch for it (`QWEN_CODE_LEGACY_MCP_BLOCKING`). Check it still exists when Qwen Code is upgraded.

### 4. Prove compaction before relying on it
- Let an environment variable override `COMPACT_AT` for tests.
- Run one build task at a low threshold so that it compacts at least four times.
- If the model loses the thread, have the harness add the goal and the plan to the first message after a compaction. It can spot one because the prompt shrinks by more than half.

**Check:** after every compaction the next turn works on the right file, redoes nothing that was finished, and keeps the goal. This gates step 5: if it fails even with the added text, passes in a long loop start in fresh contexts behind the scenes, and the chat looks the same to you.

**Done, passed.** Seven compactions in a six-turn build (expense tracker), each from about 27K to 10-14K tokens. The model stayed on the right file, rewrote nothing it had finished, listed the starting rules correctly after three compactions, and applied two facts that were only ever said in the chat after three more. It had also noted those two as memory proposals, which help only once you approve them. Each compaction is a pause of 33 to 39 seconds. The harness doesn't need to add anything afterwards.

Still open: these were small compactions. At the real size (98K to 12K) there is one good case, the Starfall session. Step 9 runs long enough to add more.

Also fixed: Qwen Code's compaction message showed inside the reply as a warning. It's now a notice, and the app shows notices, which it used to drop.

### 5. The engine, inside the chat session (done)
- New `lumacode/pursue.py`. Move `verify()`, `critic()` and `review()` out of the `Loop` class so both engines share them. Done in `lumacode/checks.py`.
- `daemon.py`, `_run_prompt`: when a turn ends with a goal or loop on, check the result, then send the findings as the next turn in the same session. Any normal turn behaves as it does today.
- `POST /sessions/{id}/prompt` takes `goal` and `minutes`. Loop without minutes is refused.
- Save a checkpoint after each good pass in a private git history in the session's own folder (`copies.git`), so your project's git is never touched and folders without git work too. If time runs out on a broken version, go back to the last good one and say so.
- The harness keeps the clock. The model hears about time once, in the last 3 minutes, so it doesn't ration its work again.
- A finding the model has checked and shown to be wrong is dropped, not sent again.
- Version 1 plays and reviews pages, and runs your check command. For Word, PowerPoint and research it reviews the rendered file or the text.

**Check:** unit tests with a fake runner cover: goal met, gaps sent back, time up, three passes with no progress, Stop, a daemon restart mid-pass, and going back to the last good version.

### 6. Let people talk to it while it runs (done)
Enter with text in the box hands the message to the model at its next step, not its next pass: Qwen Code asks for waiting messages after every tool call. It counts as the latest request, and the checklist is rewritten to include it. With an empty box the button is Stop. Esc still stops.
**Check:** a UI test sends a message mid-run. The run carries on, and the next pass has the message.

### 7. The composer (done)
- Goal and Loop buttons on the home and chat composers, and `/goal` and `/loop` in the slash menu. `/goal` works anywhere in a message, since you typed it mid-sentence.
- Switching Loop on shows the time row at 30 minutes. It opens at 30 every time. Send stays off until the time is valid. A time in the text ("/loop 2h", "for 45 minutes") fills it in.
- Plain words switch Loop on while you type, and one click takes it off: "in a loop", "keep looping", "loop until", "loop for 30 minutes". "Game loop", "for loop" and "fix the loop" don't.

**Check:** your own message from 15:43 ("Keep going in a loop untill ... the /goal of a very polished game") switches both on and shows 30 minutes. "Fix the game loop stutter" switches on neither.

### 8. Show the run in the chat (done)
- A strip above the composer: "Loop, pass 3, 18 min left", with Stop and "+15 min".
- A divider per pass with one plain line, such as "Pass 2: played it, 2 things missing". One summary at the end: what improved and what's still open.
- The sidebar row shows the time left. New loops no longer use the separate board; it stays until step 9 so old loops are readable.

**Check:** the UI tests pass, and one screenshot each of the home and chat composers looks right.

### 9. Compare, then delete one (done)
Run the Starfall prompt for 30 minutes each way: chat loop against the current engine, both at Extra high. Score both with the existing playtest judge, beside the Starfall you already have. Then run the chat loop once at the default effort, to decide whether Loop should default to Extra high.
**Check:** if the chat loop is as good or better, delete the old engine and its board (most of `loop.py`, 1,114 lines) and point `luma loop` at the new one. If it's worse, find out why before deleting anything.

**Result (2026-12-12, one run each, the first Starfall prompt, 30 minutes, every game played with the mouse for 45 s and compared blind in pairs by Qwen):**

| Game | First version | Afterwards | Pairs won of 10 |
|---|---|---|---|
| New loop, default effort, improvements picked by their own call | 6.6 min | 4 big passes, 224 lines | 10 |
| Old loop, Extra high | 29 min | nothing | 8 |
| New loop, default effort, first version only | 6.6 min | | 6 |
| The Starfall chat (five messages from the user) | | | 4 |
| New loop, Extra high, improvements picked by the checklist call | 11 min | 10 small passes, 49 lines, 7 on one detail | 2 |
| New loop, Extra high, first version only | 11 min | | 0 |

- The checklist call kept refining its last idea, so improvements now come from a separate call that scores the areas, takes the weakest, and moves to other areas each round.
- Extra high bought nothing here, so Loop keeps whatever effort the chat has.
- The old loop's game starts with 45 seconds of invulnerability, and nothing in that loop noticed.
- Read the scores with care: one run each, the judge is the model that built the games, it misread some pictures, and the two Extra high games of the new loop need Space held to fire, which the mouse-only player never did.

### 10. Release (done: 0.4)
Full suite, build 0.4, replace the zip at the repo root, and update the README link, the loop section and DESIGN section 5, all in one commit.
**Check:** the README link opens the new file, and no other zip is in the tree.

## Not doing
- Interval repeats ("every 5 minutes"). Nothing in LumaCode needs polling yet.
- Qwen Code's built-in `/goal`. Less code, but the model has to say it's finished before anything checks it, and that check can't play the game.
