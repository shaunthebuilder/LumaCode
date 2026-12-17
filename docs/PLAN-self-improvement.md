# LumaCode Self-Improvement

Written 2026-12-16. LumaCode looks after its own quality: at night it finds something worth improving in itself, makes the change in a separate copy, tests it, and keeps it only if it's measurably better. The owner's job is to answer the few questions it can't settle alone.

## The owner's decisions (2026-12-16)

- **Going live:** everything that passes goes live, visible changes too. Only controversial ones wait: removing something, new dependencies, big redesigns, its own safety rules. The owner reads about the rest in the morning report. Every change has an Undo. Nothing is ever pushed.
- **When:** one control, Off / Nights / Any time. Nights: between 11 pm and 5 am, plugged in, after 10 minutes without the owner. Any time (2026-12-17): plugged in and 5 quiet minutes, day or night. The Mac is kept awake while it may work. Unplugging stops the work and the keep-awake within seconds, and it carries on by itself, with the same attempt, when the Mac is plugged in again.
- **Effort (2026-12-17):** extra high by default, with "default" (the model's everyday effort) as the option. The before-and-after trial runs always use the everyday effort.
- **What matters most:** a better harness to use, adapted to a medium-intelligence, slow model.

## What a local model can and can't do here

The design follows from five findings.

| Finding | What follows |
|---|---|
| The model is a poor judge of its own work: 23 visual reviews gave eleven 2s, eleven 3s and one 4, and invented some faults. | Code decides what's kept. The model is asked only "which of these two is better", twice, with the order swapped, and a split answer counts as no gain. |
| Skills a model writes for itself added nothing in earlier research. | It may not rewrite its guides from its own head. A lesson needs a page it really opened, and a changed guide has to win on real tasks. |
| One sentence added to the standing prompt made the first drafts of decks worse, 3 of 3 against 0 of 3. | A change to a prompt is tested on every kind of work it reaches, more than once. |
| Timings of the same task vary by 20 to 40%. | Before and after run in turns on the same night, at least twice each, and a gain must be larger than the spread. |
| Small, closed tasks work; open ones wander. | One small change at a time, at most 5 files and 250 changed lines, planned before it's built. Bigger ideas become a question. |

Others report the same. [A 2026 paper on self-evolving harnesses](https://arxiv.org/html/2604.25850v2) lets the model propose and leaves every keep-or-drop decision to deterministic code. [SIFT](https://venturebeat.com/ai/new-mit-and-sakana-ai-framework-uses-an-llm-judge-to-cut-evaluation-costs-for-self-improving-coding-agents) runs a cheap check before the expensive one, and had to block patches that loosened its own tests.

## The areas

Seven from the owner, plus fixes. Each has a weight, which is its share of the night. `lumacode/improve/areas.toml` holds them.

| Area | Weight | A change is better when |
|---|---|---|
| ux: a better harness to use | 3 | a new test fails before and passes after, or the before and after pictures are judged better both ways round |
| design: taste, and what it designs | 2 | the same task, made before and after, is judged better both ways round, and no check fails |
| output: decks, documents, email, writing | 2 | as design, on the decks, documents and email tasks |
| speed: faster answers | 1 | time falls by 8% or more, and no check fails |
| cache: better use of the cache | 1 | the model reads 8% less text afresh, and no check fails |
| models: the right settings for each model | 1 | more checks pass, or the same number in 10% less time |
| code: structure, clarity, documentation | 1 | every test passes and a measured fact improves: shorter longest function, fewer lines, fewer public functions without a docstring |
| fixes: what went wrong in real use | 2 | a new test fails before and passes after |

## One attempt

1. **Pick.** The area furthest behind its share of time goes first. Inside it, the idea with the best gain × certainty ÷ effort. What the owner asked for jumps the queue.
2. **Look.** A fresh chat in the copy reads the code, changes nothing, and answers in JSON: which files, what change, how it will be proved, whether it's controversial, or that it's already there.
3. **Ask, if controversial.** The question goes on the project page and the night moves on to another idea.
4. **Build.** The same chat makes the change and its test. The harness runs the quick checks and sends back what failed, at most three times.
5. **Prove.** All tests; then the proof the area asks for, against the version without the change.
6. **Keep, ask or drop.** A dropped idea leaves one line about why, which later attempts see. After two failed attempts an idea is closed.

Where ideas come from: measured signals from real use (numbers and error names, never what was said), the last quality runs, the web, the owner, and the open findings of the December review.

When an area is short of ideas it **studies**: a research chat reads the web on that area's questions and returns lessons and at most three ideas. The harness throws out a lesson whose page wasn't opened in that chat. Lessons are kept per area in the project folder, and go into later plans for that area.

## Always ask first

Plain code decides this from the change itself, whatever the model says:

- Its own safety: `policy.toml`, `policy.py`, `reviewer.py`, `outside.py`, `keys.py`, `webproxy.py`, `launchd/`, `qwen.sh`, everything in `lumacode/improve/`, the quality tasks and their checks in `eval/battery/`, and in `daemon.py` and `browser.py` the functions that decide permissions, build the sandbox and guard the API.
- Removing something: a route, a tool, a command, a test, or checks inside a test.
- A new dependency or a new web address the code may reach.
- Size: more than 250 changed lines or 5 files (tests aside), or a picture of the app that changes over more than a third of its area.
- The Mac app (`mac/`), because it has to be rebuilt.
- Risky code in the added lines: deleting outside a temp folder, running what it downloads, reading logins, sending data out.
- Personal details: the owner's name, home folder or email in a public repository. This one isn't a question; the attempt is sent back.

## Safety

- The chat works in a separate clone inside the project folder, in the usual sandbox. It can't write to the LumaCode you use.
- Tests and trial runs of changed code run inside a fence (`sandbox-exec`): they can write only to the clone, temp folders and their own data, and can't read logins or your chats.
- A trial LumaCode runs on its own ports with its own data, without cloud models, keys or the signed-in browser.
- Nobody is there to approve at night, so anything that would ask is refused at once and the chat finds another way.
- A change goes live as one commit on the local `main`, only when the folder is clean. Then a small separate program restarts LumaCode. If it doesn't answer within a minute, that program takes the commit back and starts the old version.
- The owner comes back: the model's turn is stopped within seconds, trial runs are ended, and the memory is released. It carries on after 10 quiet minutes, and stops for the night at 5.

## Modules

```
lumacode/improve/
  areas.toml    the areas: goal, weight, proof, files, quality tasks, what to study
  CHARTER.md    what "best" means; copied to the project folder, where the owner can edit it
  seeds.json    the first ideas
  store.py      the project on disk: ideas, questions, changes, nights
  when.py       may it work now, in a mode: the hours (nights only), power, how long the owner has been away, the day it belongs to, the stretches ahead, keeping the Mac awake
  signals.py    numbers about real use, the code and the prompts
  guard.py      is this change controversial, risky or personal
  words.py      what the model is told at each step
  photograph.py takes the pictures of the app's screens, inside the fence
  trial.py      tests, trial LumaCode, quality tasks and pictures, all inside the fence
  work.py       the night: pick, look, build, prove, keep
  live.py       going live, Undo, and a model's settings
  revive.py     a program of its own: restarts LumaCode, and puts the old version back if the new one doesn't answer
  api.py        the routes of the project page
ui/self.js      the project page and its row in the sidebar
```

The project folder is `~/LumaCode/lumacode-self-improvement` (with `LUMACODE_HOME` set, it's `self-improvement` in that folder, so a test copy never touches yours): `CHARTER.md`, `JOURNAL.md` (a report per night), `learned/<area>.md`, `work/` (the clone) and `.state/` (the harness's own record, pictures and trial runs).

## How "better" is decided

| Proof | Rule |
|---|---|
| test | At least one test fails, or doesn't exist, on the old code and passes on the new. Every test that passed before still passes. |
| look | The app's eight main screens are photographed before and after. The new ones have to be preferred, with the pictures shown in both orders. |
| work | The same task before and after, pair by pair. An answer counts only if it stays the same when the order is swapped. Kept at 4 wins ahead, dropped at 1 behind, or after 8 pairs. |
| speed, tokens | Three runs each way, in turns. The average falls by 8%, and the slowest new run beats the old average. |
| setting | As speed, or more checks passed in about the same time. |
| tidy | One measured fact about the code improves and none gets worse. |

The limit of this: a change that makes no real difference can win four comparisons by luck. Worked out for a judge that is only guessing, that happens to about one in ten of them (5 to 14%). It costs nothing but a needless change, and Undo takes it out.

## Trying it by day

A test copy of LumaCode can be given a supervised night at any hour: set `LUMACODE_HOME`, `LUMA_PORT` and `LUMA_GW_PORT` to values of its own, and `LUMA_SELF_TRY` to a number of minutes.

## Interface between the parts

`GET /self` returns everything the page shows:

```json
{"on": true, "mode": "off|nights|anytime", "effort": "xhigh|default", "effort_default": "high", "awake": false, "state": "off|waiting|working|paused", "line": "one sentence for a person",
 "gates": {"power": true, "awake": false, "busy": false, "away_min": 5},
 "run": {"started": 0, "tried": 0, "landed": 0, "asked": 0, "dropped": 0},
 "plan": [[0, 0]], "worked": [[0, 0]], "log": [{"t": 0, "kind": "live|asked|dropped", "title": ""}],
 "now": {"title": "", "area": "ux", "stage": "Building", "step": 3, "steps": 5, "since": 0, "chat": "1216-ab12cd"},
 "window": {"from": "23:00", "to": "05:00"}, "folder": "/…",
 "questions": [{"id": "", "title": "", "area": "", "text": "", "why": "", "yes": "", "no": "", "made": true,
                "shots": [{"name": "q1-before.png", "label": "Before"}], "chat": "", "files": [], "lines": 0, "created": 0}],
 "changes": [{"id": "", "title": "", "area": "", "what": "", "proof": "", "measures": [{"name": "", "before": "", "after": ""}],
              "state": "live|undone|returned", "about": "", "landed": 0, "chat": "", "shots": []}],
 "ideas": [{"id": "", "title": "", "area": "", "why": "", "source": "signals|web|you|review|model", "links": [], "next": false}],
 "dropped": [{"id": "", "title": "", "area": "", "why": "", "ts": 0}],
 "areas": [{"id": "ux", "name": "", "goal": "", "minutes": 0, "live": 0, "tried": 0, "lessons": 0}],
 "nights": [{"started": 0, "ended": 0, "tried": 0, "landed": 0, "asked": 0, "dropped": 0, "line": ""}]}
```

`POST /self {"mode": "off|nights|anytime", "effort": "xhigh|default"}` (either or both; `{"on": bool}` still works, true meaning nights) · `POST /self/ideas {"text"}` · `POST /self/ideas/{id} {"do": "next|drop"}` · `POST /self/questions/{id} {"answer": "yes|no", "note"}` · `POST /self/changes/{id}/undo` · `GET /self/lessons/{area}` → `{"name", "text"}` · `GET /self/shots/{name}` → PNG. All need the token. Errors are `{"error": "words for the user"}`. `/pulse` carries the part `self`: `{"on", "mode", "awake", "state", "line", "questions", "ui"}`, where `ui` changes when the interface's files do.

`trial.py` offers:

```python
async def run(argv, cwd, writable, env=None, timeout=900) -> tuple[int, str]   # in the fence, in its own process group
def stop() -> None                                                             # end everything started here, at once
async def tests(code, files=None) -> dict        # {"failed": [ids], "passed": n, "broken": "" or why nothing ran, "seconds"}
def affected(code, changed) -> list[str]         # test files that touch the changed files
async def flips(base, code, files) -> list[str]  # test ids that pass in code and fail, or don't exist, in base
async def battery(code, tasks, tag, settings=None) -> list[dict]   # one trial LumaCode, the tasks in turn
def measures(results) -> dict                    # checks, checks_passed, wall_s, calls, out_tokens, read_tokens (afresh), cached, first_word_s
async def pictures(code, out, tag) -> list[dict] # [{"name", "label", "path"}] of the app's main screens
```

## What to expect

A night has six hours. An attempt takes 20 to 60 minutes, so 6 to 12 attempts fit, and most should end in "dropped": that's the gate doing its job. The gains this can find are small ones. Bigger steps will come to the owner as questions, and some will still need a stronger model or a person.
