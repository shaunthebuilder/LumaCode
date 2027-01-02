# LumaCode

LumaCode is a local-first agent harness for Qwen4 on Apple Silicon. It runs coding and writing agents on your own Mac against a model served on the same machine. With a local model, your files, prompts and replies stay on this Mac; only web searches, pages it opens and package installs reach the internet. You can also add cloud models, and a chat that uses one sends its contents to that service.

## Download

[LumaCode-0.9.zip](LumaCode-0.9.zip) is the native Mac app: a window onto the LumaCode UI with a menu-bar item, approval notifications you can answer in place, a Dock badge for pending approvals, and Option+Cmd+L to bring it forward. It isn't notarized by Apple, so macOS blocks the first launch: try to open it once, then go to System Settings > Privacy & Security and click Open Anyway ([why](https://developer.apple.com/news/?id=saqachfa)).

It has eight parts:

- **Daemon** (`lumad`): runs Qwen Code sessions over ACP and exposes a local HTTP + WebSocket API.
- **Model gateway**: sits between the agent and the model server. It keeps every prompt growing only at its end, so the server's cache is reused: 92 to 98% of prompt tokens in testing, shown under each reply. It adds a short focus reminder to every model call, stops runaway or repeating thinking, tells an agent that keeps making the same calls to move on and ends the turn if it doesn't, retries empty or malformed replies, waits out a model-server restart, and logs tokens and speed.
- **Permission gateway**: every tool call is allowed or refused without stopping to ask you. Safe steps the task needs go ahead; risky steps, and ones you didn't ask for, are refused with a reason the agent can act on. "Decide permissions for me" in Settings turns the questions back on.
- **Second reader**: when an answer or a text is done, code counts the limits you gave, a fresh model call reads it against its sources, and LumaCode looks up claims that came from memory. If something is wrong, only those words change in the answer you're reading, and a line under it says which. The answer is never written again. You can turn it off in Settings.
- **Memory**: a global profile plus per-project notes in `<project>/.luma/`, which the harness writes itself; changes the agent proposes wait for your review.
- **Drafts**: an email, message, post or letter comes back as a card in the chat, with its subject line and a Copy button that keeps the formatting and takes nothing but the text. Ask for a change and the card shows a new version.
- **Chats without a folder**: a new task starts with no folder, for questions and writing. Pick a folder when the result should be files, or hover over a project in the sidebar and press `+`.
- **CleanUp**: say "clean up my Mac" and it finds junk that apps rebuild by themselves (browser and app caches, old logs, leftover update and package downloads) and shows a card with every item and its size. Nothing moves until you click Approve, also when LumaCode settles other permissions itself. It goes to the Trash, never further, and "undo that" puts it back. Old installers in Downloads are only listed, until you name one. It leaves alone anything an open app is using. Needs macOS 15 or later.
- **UltraCode**: your strongest model plans, designs and finishes, while helpers on a fast model build and test the parts side by side.
- **Goal and Loop**: two switches on any message. Goal keeps working until everything you asked for is there; Loop keeps improving the result for as long as you say.
- **Eyes**: the agent sees what it makes, and checks it against what you asked for and any design picture you attached. Checking a page returns a picture of all of it, not just the first screen; `pdf_build` makes a PDF and shows its pages; `picture_build` (there when the visual-assets skill is on) turns a drawing into a sharp .png and lists text that's too small, cut off or overlapping; a Mac app is opened out of sight and shown in light and dark. Goal and Loop judge the same pictures.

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
.venv/bin/python -m playwright install --only-shell chromium   # page checks and pictures; keeps them off your own Chrome
(cd vendor && npm install)
```

## Quick start

```sh
bin/luma daemon start               # API on http://127.0.0.1:7788
bin/luma ui                         # open the web UI in your browser, signed in
bin/luma new ~/code/myproject --title "first try"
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

## Cloud models

Open Settings, Cloud models, and add Anthropic, OpenAI, OpenRouter or Gemini with your own API key. Any other service works too if it speaks the OpenAI or the Claude format: give its address, key and format. Then choose which of its models appear in the picker under the message box.

- The picker shows which models are cloud models. A chat on one sends your messages, the files it reads and its tool results to that service, which charges your account.
- A chat on a local model never sends anything to a cloud model, not even a permission check.
- Keys are kept in the macOS Keychain. The agent can't read them, and Settings shows only the last 4 characters.
- In a cloud chat, unclear permission requests go to your local model if it's loaded. Otherwise the cloud model answers one allow-or-ask question, and any doubt comes to you.
- Cloud models are held to the same 128K context as local ones, because a chat can change model part way.

## Web search and the browser

Search works without a key, on free search engines. A [Tavily](https://tavily.com) key, added in Settings, gives more relevant results with dates, and lets the agent limit a search to recent pages or news. If Tavily fails or your searches run out, LumaCode goes back to the free engines and says so.

When a page needs JavaScript, clicking or a login, the agent opens it in Google Chrome:

- **Private browser**: hidden, and it forgets everything when the chat ends.
- **Signed-in browser**: a separate Chrome profile that belongs to LumaCode, off until you turn it on. Under Settings, Browser, choose Sign in and log in to the sites you want it to use. It can't see your own Chrome profile, its tabs or its logins. It opens in a window, so you can watch.

The agent may do anything on a page except send a message, pay or move money, or publish. Those three always wait for your approval. It won't type into password or card fields, download or upload files, or open addresses on this Mac or your local network.

LumaCode decides what counts as sending, paying or publishing from what the page shows, such as a button's label. A site that labels its buttons misleadingly can get past it, so sign in only to sites you'd trust the agent with.

## Writing

Say what you need and paste or attach what it should work from: "reply to the attached letter and agree to the new date". No folder is needed. The text of what you attach goes straight to the model, up to 12,000 characters a file; it reads the rest of a longer one when it needs to.

The draft appears as a card. **Copy** puts formatted text on the clipboard for your mail app, a chat or a document, and **Copy as plain text** leaves the formatting out. An email's subject has its own copy button, because mail apps keep it in a separate field.

## Projects and chats

Chats without a folder sit under Chats in the sidebar. Anything they make stays inside LumaCode's own data. Deleting the chat erases all of it, so move a file you want to keep first. Right-click a project, or press its `…` button, to start a task there, show the folder in Finder or delete the project. Deleting erases its chats from LumaCode for good, with a few seconds to undo. The folder and everything in it stay where they are.

### Find something you said

Press Cmd+K and type. The search covers chat titles, your messages, replies, drafts and the names of files, and opens the chat at that line. Cmd+F finds words in the open chat. The inside of files isn't searched.

### See what changed, and undo it

When a task has changed files, a line under it says how many. **Review** shows each change, also the words of Word, PowerPoint and Excel files. **Undo** puts the files back as they were before the task, and pressing it again redoes them. A file you changed since is left alone.

LumaCode keeps the earlier versions of the last 10 tasks of each chat, at most 200 MB in all. Undo doesn't cover files over 50 MB, installed packages and build output, git commits, or a folder with over 10,000 files or 2 GB. It's a way back from a mistake, not a backup.

### When it's done

The Mac app tells you when a task of a minute or more has ended, or failed, while you're in another app. Click the notification to open the chat. If a Goal or Loop asked for approval and moved on, the question stays open, and your late yes is passed back to it. Your own messages go ahead of a Goal or Loop running in another chat.

Files a chat made or changed are listed under the reply. Click one to preview it; right-click to open it in an app or show it in Finder. File names in the reply are links too.

### It checks its own work

When a task made or changed something you'd look at, LumaCode opens it before the task ends, whether or not the model did.

- **A web page** is opened offline on a desktop window, on a phone and, if it has one, in its dark look. LumaCode measures what's wrong (cut-off, overlapping or unreadable text, a page that scrolls sideways, missing pictures, "undefined" where a value should be) and presses the buttons to find the ones that fail or do nothing. Things that may be intended, such as small text or a small button on a phone, are only pointed out to the model. A new page also has to work when you double-click the file, not only from a server.
- **A web app with a server** (Vite, Flask, FastAPI and so on) is started in the sandbox and opened the same way, but its buttons aren't pressed for you, because they could change its data. A card under the reply says it's running, with **Open** and **Stop**. The preview pane shows an app's page without its server, and says so. The server can use only the ports it was given. It has no internet, so an app that needs an outside service can't be checked in full.
- **A Mac app** is opened out of sight, and the model can click, type and press keys in it.
- **Decks, documents, workbooks and PDFs** are shown to the model as pages.
- **Code** that was changed and never run since goes back once to be run, and once more if that run fails. If it still hasn't run well, the line under the reply says so.

What's wrong with a page or app goes back to the model, at most twice; the model mends the work, and its message to you stays as it was unless something in it is no longer true. Then a line under the reply says what was checked and anything that's still wrong, so "nothing wrong found" means those checks passed, not that the result is what you wanted. With the second reader switched on, someone who didn't build it (a fresh model call) also compares pictures of a new page, deck or PDF with what you asked for.

## Decks, documents and workbooks

Ask for a PowerPoint deck, a Word document or an Excel workbook in plain words, or start with `/deck`, `/doc` or `/sheet`. The model writes the content, and LumaCode's own builders do the drawing, check the result and show you the pages.

- **Decks** have native charts and 26 kinds of slide, including flows, system layers, swimlanes, roadmaps and priority grids. Every diagram is made of ordinary shapes you can edit in PowerPoint.
- **Documents** have covers, numbered figures and tables, key numbers, callouts, a table of contents, charts and the same diagrams. Edits to someone else's document arrive as tracked changes.
- **Workbooks** have live formulas, dashboards with Excel charts, trackers with dropdowns and overdue flags, and a Gantt view. In a workbook you already have, LumaCode changes only what you asked for and keeps its formatting, charts, pivots and macros.

If you change a file by hand after LumaCode made it, your changes stay: LumaCode won't rebuild over them and edits the file itself instead. Every overwrite leaves a copy in `.luma/backups`, the last 20 of each file.

The look is blue by default. Ask for "the warm theme" to get terracotta, olive and cream. To use your own fonts, add them to `settings.json` in the data folder: `{"office_fonts": {"blue": {"head": "...", "body": "...", "num": "..."}}}`.

Page previews and formula results need [LibreOffice](https://www.libreoffice.org). The browser and diagrams in Word documents need Google Chrome.

## UltraCode

A strong model decides and finishes; helpers on a fast model do the building. It's for work that splits into parts, such as an app with several screens. Pick your strongest model for the chat, press **UltraCode** (or type `/ultra`), and choose the helpers' model and how many work at once: 2, 3 or 4. On one Mac 3 is the sweet spot, because the helpers share the model's speed.

1. The chat's model works out what you want. If facts are missing, helpers look them up first.
2. It writes a short plan, the shared code and look, and a task for each part: what, why, and when it's done.
3. You get a minute to read the plan. Press **Review plan** to stop the clock, type what to change, or leave it and it starts.
4. Helpers build the parts side by side, each in its own copy of the project. When all are in, other helpers write down how to try each one, and LumaCode does those steps itself on a fresh copy.
5. A part or check that fails twice goes to the chat's model. It gets the product back with pictures and a list of what doesn't work, finishes it, and LumaCode goes through every check once more.
6. A security look follows only if the plan says the work needs one.

The bar above the message box shows each part, and a click opens the helper's chat. Stop ends all of it, and **Keep going** builds only what's missing. UltraCode works in folders of up to 3,000 files or 200 MB.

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

## LumaCode improves itself

**Self-Improvement**, at the top of the sidebar, is a standing project in which LumaCode works on its own code, at night or at any time. Choose Off, Nights or Any time there, or with `bin/luma self nights|anytime|off`.

**When.** Nights: between 11 pm and 5 am, only on mains power, after you've been away for 10 minutes. Any time: on mains power, after 5 quiet minutes, day or night. It keeps the Mac awake while it may work; a closed lid still puts it to sleep. Touch the Mac or unplug it and it stops within seconds, then carries on by itself. The page also sets its effort: extra high by default, or the model's everyday one.

**What it does.** It picks one small thing in one of eight areas: the harness itself, design taste, documents and writing, speed, the cache, model settings, code, and what went wrong in real use. It makes the change in a copy of its own, runs every test there, and then has to show that the change is better: a new test that the old version fails, the same real tasks done before and after, or measured time. Most attempts fail that, and are dropped. When it runs short of ideas it reads the web, and keeps only lessons from pages it really opened.

**What goes live.** Whatever passes becomes one commit on your local `main`, and LumaCode restarts with it. If the new version doesn't answer, the old one comes back by itself. Each change has an **Undo**. Nothing is ever pushed.

**What it asks first.** Anything that takes something away, adds a dependency, is large, changes a big part of the screen, or touches its own safety rules waits on the page for your Yes or No, and it goes on with something else. Your answers teach it your taste.

**What to expect.** Small gains. A local model is a weak judge of quality, so code decides what's kept, and now and then a change that makes no real difference will get through. It needs a clean `main`: if you have uncommitted work in LumaCode's folder, finished changes wait.

The project is the folder `~/LumaCode/lumacode-self-improvement`: `CHARTER.md` says what it aims for and is yours to edit, `JOURNAL.md` has a report of each night, and `learned/` holds what it read. To change the hours, add `"self_improvement": {"from": "22:00", "to": "06:00"}` to `settings.json`. [The design](docs/PLAN-self-improvement.md) explains the rest.

## Upkeep

Once a day, when nothing is running, LumaCode clears one kind of leftover by itself: temporary folders of trial runs that were cut short and that nothing has touched for a day.

Anything that would change what LumaCode knows or can do waits for you in Settings, under Upkeep: project notes or a profile past their budget (every chat reads them), a skill list that costs too many tokens, a skill from Claude Code you haven't used in 30 days, and skills whose source is gone or that can't load. `bin/luma upkeep` shows the same list, `bin/luma upkeep --now` checks again, and `"upkeep": false` in `settings.json` turns it off.

It never touches your chats, project folders, models, settings, keys, the audit log, or skills and their sources. The self-improvement work may suggest changes to it, never make them.

## Security model

1. The API binds 127.0.0.1 only, checks Host and Origin, and needs the `X-Luma-Token` from the data home on every call except `GET /health`.
2. Agent shell commands run inside a Seatbelt sandbox (`srt`) with a network allow-list. They can't read your logins and keys (the list in `policy.toml`), browser data, shell histories, Mail, Messages or your other chats, and can write only in the project, temp folders and LumaCode's package cache (emptied when it passes 500 MB). They can read the rest of your files. Each chat's tools need a key that its scripts don't get.
3. Every tool call passes `lumacode/policy.py` and `policy.toml`: allow, deny, ask or gray. Anything that sends or publishes off this Mac (`git push`, changes on GitHub, package publishing, `ssh`, deploys) runs only when your own message asks for that exact kind of step, and a reviewer model has to agree that it matches; otherwise it's refused. With "Decide permissions for me" off, it waits for you, and no model can approve it.
   When you ask for or approve a `git push`, a `gh` command, `brew install`, or a file saved to another folder, LumaCode runs it itself outside the sandbox, exactly as the card shows it. Only simple, whole commands qualify. It refuses a push from a repository whose own settings could start another program.
4. Gray calls go to `lumacode/gate.py`: fixed rules first (secrets, private folders, code piped from the web, wiping work, deleting files you had before the chat), then the model judge and the reviewer. A step neither approves is refused, not parked. With "Decide permissions for me" off, the judge can only allow or park.
5. Every decision is written to an append-only audit log. What LumaCode wants to remember about you, or as a decision, waits for your yes on a card in the chat. See, add or remove it in Settings, under Memory.

## Folder layout

```
bin/          luma and lumad launchers
lumacode/     the Python package (daemon, CLI, gateways, policy, memory)
lumacode/improve/  how LumaCode improves itself, at night or at any time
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
