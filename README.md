# LumaCode

LumaCode is a local-first agent harness for Qwen4 on Apple Silicon. It runs coding and writing agents on your own Mac against a model served on the same machine. Your files, prompts and replies stay local; only web searches and package installs reach the internet.

## Download

[LumaCode-0.6.zip](LumaCode-0.6.zip) is the native Mac app: a window onto the LumaCode UI with a menu-bar item, approval notifications you can answer in place, a Dock badge for pending approvals, and Option+Cmd+L to bring it forward. It is ad-hoc signed, so the first launch needs right-click > Open.

It has six parts:

- **Daemon** (`lumad`): runs Qwen Code sessions over ACP and exposes a local HTTP + WebSocket API.
- **Model gateway**: sits between the agent and the model server. It keeps every prompt growing only at its end, so the server's cache is reused: 92 to 98% of prompt tokens in testing, shown under each reply. It adds a short focus reminder to every model call, stops runaway or repeating thinking, retries empty or malformed replies, waits out a model-server restart, and logs tokens and speed.
- **Permission gateway**: every tool call is allowed, denied, or sent to a judge and then to you.
- **Memory**: a global profile plus per-project notes in `<project>/.luma/`, which the harness writes itself; changes the agent proposes wait for your review.
- **Work kinds**: each session runs as Write, Build or Research, with its own short prompt and only the tools that kind needs.
- **Goal and Loop**: two switches on any message. Goal keeps working until everything you asked for is there; Loop keeps improving the result for as long as you say.

The design is in [docs/DESIGN.md](docs/DESIGN.md) and the build plan in [docs/PLAN.md](docs/PLAN.md).

## Status

Alpha. APIs, file layout and commands may change without notice.

## Requirements

- macOS on Apple Silicon
- Python 3.12 and [uv](https://github.com/astral-sh/uv)
- Node 20+
- An OpenAI-compatible local model server on 127.0.0.1:8002. Tested with Splash 1.7.8 serving Qwen4-35B-A3B. The permission judge uses Splash's `/v1/judgments` endpoint. To choose between several models, see [More than one model](#more-than-one-model).

## Install

```sh
git clone https://github.com/shaunthebuilder/LumaCode.git
cd LumaCode
uv venv --python 3.12
uv pip install -e '.[test]'
(cd vendor && npm install)
```

## Quick start

```sh
bin/luma daemon start               # API on http://127.0.0.1:7788
bin/luma ui                         # open the web UI in your browser, signed in
bin/luma new ~/code/myproject --kind build --title "first try"
bin/luma send <id> "Summarise this repo" --wait
bin/luma ls                         # list sessions
bin/luma approvals                  # pending permission requests
bin/luma approve <id>               # or: luma deny <id>
bin/luma memory proposals           # review memory the agent proposed
bin/luma daemon stop
```

## More than one model

List your models in `settings.json` in the data folder (`~/Library/Application Support/LumaCode`) and they appear in the model picker, under the message box. The first is the default.

```json
{"models": [
  {"id": "qwen4-35b-a3b", "name": "Qwen4", "url": "http://127.0.0.1:8002/v1", "load": ["/path/to/switch.sh", "qwen4"]},
  {"id": "inkling-2-mini", "name": "Inkling", "url": "http://127.0.0.1:8000/v1", "load": ["/path/to/switch.sh", "inkling"],
   "effort": "high", "efforts": ["low", "high", "xhigh"], "sampling": {"temperature": 0.6, "top_p": 1.0}}
]}
```

- `id` is the name the server gives the model and `url` is a server on this Mac. The rest is optional.
- `load` is a command that starts that model's server and, if your memory holds only one, stops the other. LumaCode runs it when a chat needs a model that isn't answering. It must exit once the model is ready.
- `effort` is the level used until you pick another, `efforts` the levels on offer, and `sampling` is added to every request.
- Two chats on different models take turns: the second waits until the first has finished or paused for a minute.
- The permission checks run on whichever model is loaded, so list only models you'd trust with them.
- Each model needs a context of at least 128K tokens, because a chat can change model part way.

## Decks, documents and workbooks

Ask for a PowerPoint deck, a Word document or an Excel workbook in plain words, or start with `/deck`, `/doc` or `/sheet`. The model writes the content, and LumaCode's own builders do the drawing, check the result and show you the pages.

- **Decks** have native charts and 26 kinds of slide, including flows, system layers, swimlanes, roadmaps and priority grids. Every diagram is made of ordinary shapes you can edit in PowerPoint.
- **Documents** have covers, numbered figures and tables, key numbers, callouts, a table of contents, charts and the same diagrams. Edits to someone else's document arrive as tracked changes.
- **Workbooks** have live formulas, dashboards with Excel charts, trackers with dropdowns and overdue flags, and a Gantt view. In a workbook you already have, LumaCode changes only what you asked for and keeps its formatting, charts, pivots and macros. A backup comes first.

The look is blue by default. Ask for "the warm theme" to get terracotta, olive and cream. To use your own fonts, add them to `settings.json` in the data folder: `{"office_fonts": {"blue": {"head": "...", "body": "...", "num": "..."}}}`.

Page previews and formula results need [LibreOffice](https://www.libreoffice.org). Diagrams in Word documents need Google Chrome.

## Goal and Loop

Both are buttons under the message box, and both work in an ordinary chat. You can also type `/goal` or `/loop`, or just write "keep going in a loop for an hour".

- **Goal** works until everything you asked for is there. It stops after 2 hours, or after three passes in a row that bring it no further.
- **Loop** works for a set time, from 5 minutes to 24 hours. It starts at 30 minutes, every time. Once everything you asked for is there, it picks the weakest areas and improves those.
- **Both on** stops at whichever comes first.

After each pass LumaCode uses the result itself: it runs your check command, opens the page, plays the game, or looks at the document's pages. A separate call to the model compares what it found with a checklist made from your messages, and whatever is missing or broken goes back into the chat. You can write to it while it works, and what you say joins the checklist.

Stop ends it within seconds. If the final version doesn't work when the time is up, LumaCode puts back the last one that did. It keeps working versions only for that, not as a history, so commit your own work if you want to go back further. When you quit the app during a loop, it asks whether the loop should carry on. After a break of more than 10 minutes a loop waits for you to press Resume.

From the command line, a loop is the same kind of chat, so you can open it in the app:

```sh
bin/luma loop start ~/code/mygame --goal "An arcade shooter in one HTML file" --time 45m
bin/luma loop ls
bin/luma loop status <id>
bin/luma loop stop <id>
bin/luma loop resume <id>
```

What to expect: the model is small, so a first version of a game took 7 to 11 minutes in testing, and a loop can run a few minutes past the time you gave. If the result still can't be used when the time is up, it gets 5 to 20 minutes more to fix only that. All of it runs on your Mac, so it's best plugged in.

To start the daemon at login: `luma daemon install` (and `luma daemon uninstall` to remove it). This renders `launchd/lumacode.plist.template` into `~/Library/LaunchAgents`.

## Security model

1. The API binds 127.0.0.1 only, checks Host and Origin, and needs the `X-Luma-Token` from the data home on every call except `GET /health`.
2. Agent shell commands run inside a Seatbelt sandbox (`srt`) with a network allow-list.
3. Every tool call passes `lumacode/policy.py` and `policy.toml`: allow, deny, or gray.
4. Gray calls go to a model judge, which can only allow or park them for your approval.
5. Every decision is written to an append-only audit log; durable memory changes need your approval.

## Folder layout

```
bin/          luma and lumad launchers
lumacode/     the Python package (daemon, CLI, gateways, policy, memory)
launchd/      login-item template
memory/       profile.example.md, the template for your profile
prompts/      system prompts
templates/    Qwen Code settings template
tests/        pytest suite
vendor/       pinned Node dependencies (Qwen Code, srt)
policy.toml   permission policy
qwen.sh       runs Qwen Code against the local server
```

## Data location

All personal and runtime data lives outside the repo, in `~/Library/Application Support/LumaCode` (override with `LUMACODE_HOME`): sessions, approvals, audit log, API token, logs, pid, `profile.md` (seeded from `memory/profile.example.md` on first run) and the shared Qwen Code home.

## License

Apache-2.0
