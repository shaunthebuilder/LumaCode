# LumaCode: design v2 (2026-12-09)

LumaCode is a local-first agent harness and native Mac app, built around Qwen4-35B-A3B on Splash, for emails, Word, PowerPoint, study pages, small Mac and web apps, and long unattended loops. It was designed for one person's daily work and is published as is; where this document says "you", it means that owner. The evidence behind it comes from the author's research notes, which aren't published. The build plan is [PLAN.md](PLAN.md).

## What changed in v2

Written after Phase 0 and most of Phase 1 were built and tested.

- **A model gateway now sits between Qwen Code and Splash.** Over ACP the daemon only touches the start of each user turn, so v1's per-turn focus card and stream guard had nowhere to run during a 40-call autonomous turn. The gateway sees every model request. It adds the focus card, stops runaway thinking, retries broken replies, waits out a Splash restart, puts your interactive work ahead of background runs, and records tokens and speed for the app.
- **Each session gets our own short prompt and tool list.** Qwen Code's built-in prompt and tools cost 13,952 tokens before any of your memory loads (measured in Phase 1). That is about 17 s of prefill on a cold start and a seventh of the room before compaction, spent on a coding-agent brief that doesn't fit emails or decks. Qwen Code accepts a replacement prompt (`QWEN_SYSTEM_MD`) and a tool allow-list, so each session gets one lean prompt for all its work. (Until 2026-12-14 there were three, Write, Build and Research, and the daemon guessed which from your first message. A wrong guess cost more than the shorter prompt saved.)
- **The app is a native shell around a web UI** (your decision). SwiftUI does the Mac parts; the transcript, previews and dashboards are HTML served by the daemon.
- **Web search and fetch are ours.** Qwen Code's fetch spends an extra model call on every page. Ours extracts the text and returns the parts that match the question without one.
- **Two security gaps from Phase 1 get fixed first.** A delete that climbs above the project (`cd .. && rm -rf *`, or `rm -rf ../../..` from a project inside a temp folder) passed the rules. And the daemon's local API had no token or host check, so a malicious web page in your browser could have reached it.
- **The engine stays Qwen Code.** With the prompt override and the gateway, its remaining costs are small, and Phase 1 already runs on it.

## The idea in one paragraph

On Qwen4 the agent loop is a commodity: 16 of 20 harnesses tie on the leaderboard, and a one-tool agent ties the leaders. Quality comes from what no off-the-shelf harness does for this user and this model. That means deterministic builders for decks and docs that Qwen fills with specs, a supervisor that runs work in short, verified, fresh-context steps, memory the harness writes, a sandbox that makes most approvals unnecessary, and a native app. So we adopt a proven loop and own everything around it.

## Downsides first

- **Upstream churn.** Qwen Code 1.0 will merge in Qoder's harness. We pin a version and talk to it only over ACP (Agent Client Protocol), so OpenHands can replace it without touching the app.
- **The permission judge is weak evidence.** No published false-allow rate exists for a small model judging shell actions. The sandbox and hard rules are the boundary; the judge only reduces prompts. We measure it on our own replay set before trusting it overnight.
- **Qwen4's long-context curve is only lightly tested.** Phase 0 found no loss at 33K, 69K or 101K tokens, but on one simple retrieval run each, not a long agentic session. Sessions compact at about 98K (see Compaction below).
- **Vision passed a basic slide test, not a fine one.** It read titles and chart values and caught overflow and overlap, at 994 tokens and 3 to 5 s a slide. It wasn't tested on alignment, contrast or small fonts, so those checks stay structural (validator, render, diff).
- **The browser can't run inside the sandbox** (nested Seatbelt fails), so browsing runs as a separate, read-only service with its own rules.
- **The prompt override depends on Qwen Code internals.** `QWEN_SYSTEM_MD` and the tool allow-list exist in 0.29.7; a later version could rename them, which is one more reason to stay pinned.
- **A web UI can feel less native than SwiftUI.** The shell covers what makes an app feel like a Mac app (Dock, menu bar, notifications, hotkey, drag-and-drop, Quick Look), but scrolling and text selection follow WebKit, not AppKit.
- **The second-opinion model costs time.** Splash holds one model, so an Inkling attempt means a swap of a minute or two each way.

## Architecture

```
Mac app: SwiftUI shell (menu bar, notifications, hotkey, drag-and-drop, Quick Look)
  '-- WKWebView: web UI --HTTP + WebSocket :7788, token + host check--> lumad, the supervisor daemon (Python, LaunchAgent)
     |-- ACP client --> Qwen Code 0.29.7 (pinned, one per session, inside srt)
     |                    |-- our own prompt (QWEN_SYSTEM_MD), trimmed tool list
     |                    |-- MCP: luma (plan, memory, deck, doc, email, web, render, check)
     |                    '-- every model call --> gateway :7789/s/<session>/v1
     |-- model gateway --> Splash :8002 (Qwen4): focus card, stream guard, retries, priority, telemetry
     |-- permission gateway (rules, judge via /v1/judgments, park queue)
     |-- goal and loop (use the result, judge it, send back what's missing)
     |-- memory writer + SQLite FTS5 index
     |-- model manager (Inkling swap, claude -p advisor)
     '-- notifier, audit log, event log (JSONL)
```

The daemon owns every session, so closing the app never stops a run. The app is a view onto the daemon's event log. The sandboxed Qwen Code can reach only the gateway port, never the control port.

## 1. Driving Qwen4 (the model contract)

- **One prompt, no task types** (since 2026-12-14). `prompts/task.md` covers writing, building and research in about 1,200 words, and every chat has every tool. What a job needs on top comes from the words of the request and what is attached: `crafts.py` adds the guide for an email, a deck or a page to that message. Nothing is picked up front, so nothing can be picked wrong, and the first reply no longer waits for a picker call (6 s in the chat that prompted this). The reasons are in `PLAN-writing-and-chats.md`.
- **What you give it is in the prompt.** Attached text goes in with the message (12,000 characters a file, 40,000 in all), and so do up to four pictures. The model looks in the folder only when the request is about the folder.
- **A chat can have no folder.** It then works in `work/` inside its own session folder, in LumaCode's data. Project notes and the project card are left out.
- **Stable prefix, frozen per session.** In order: tools, the prompt and global profile, which every chat shares, then the date, project card and task state in a message of their own, so a new chat resumes from the last one's cache (first reply starts in about 1 s instead of 4 to 15 s). The tool list and effort never change mid-conversation. Prefill runs at 700 to 900 tok/s cold, so every cache miss on a 64K prefix costs over a minute.
- **Steering at the end of every model call.** Qwen4 drops system-prompt rules deep in a session, so the gateway adds a short focus card near the end of the request: the goal, the user's latest request (which wins where the two differ), the current step, and the two or three rules that matter now. A card stays where it was first put, and a new one is added only when its text changes or 4,000 tokens have passed. It used to be rewritten at the end of every request, on the idea that only the card would miss the cache. That was wrong: Splash can resume these models only from the points it saved (the end of a prompt, the end of a reply, the start of the first user message), so each call read 1,000 to 3,000 tokens again. Fixing it took reuse from 85% to 92-98% (2026-12-13). Anything that edits earlier text has the same cost; `reread_tokens` on each model_call event shows it. It carries no numbers: an earlier card said "context 75K of 72K", and the model took that as a hard cap, dropped work to fit and ended a turn "out of context" with 56K free.
- **The gateway's other jobs.** Repeated text or a very low compression ratio in the thinking stream aborts the reply and retries it with a one-line nudge, inside the same response, so Qwen Code never sees the failure. An agent that goes round in circles is caught too: when 4 tool calls in a row repeat earlier ones of the same turn and get the same results, the model is told to work from what it has, and at 10 the turn ends with a line saying why (`Repeats`; a new call, a changed result, or a command that waits never counts). A refused or dropped connection to Splash waits and retries for up to 10 minutes. One request runs at a time, and your interactive sessions go ahead of background runs. Every call logs prompt, cached and output tokens, time to first token and tok/s, which feed the app's context gauge and model status.
- **Sampling.** Use the official values. No lower temperature (it makes thinking run away) and no repetition penalty. Effort is medium by day and high overnight, where time is cheap and quality scales with reasoning.
- **Tool calls.** Set `parallel_tool_calls: false` for grammar-exact calls. Validate every argument in code. Text that looks like a tool call, or an empty `stop` reply, gets an automatic retry with a one-line correction.
- **Constraints in code.** Counts, lengths, "no em dashes" and formats are checked by scripts, never trusted to the model.
- **Compaction.** Qwen Code compacts a session by itself at about 98K: the 131K window less the 33K it keeps free for the summary. The prompts tell the model that this happens, so it never saves context by doing less. A test build went through seven compactions without losing the thread (2026-12-12); each is a pause of 33 to 39 seconds. `LUMA_COMPACT_AT` lowers the trigger for tests.
- **Splash settings (done in Phase 0).** Pinned at 1.7.8 (1.8.0 would switch Qwen to a 41 GB n-gram table), `--strict-thinking` on (20 of 20 clean replies against 11 of 20), vision on, idle release at 5 minutes. Use the `:IQ3_XXS-ngram-Q8_0` spec if we ever upgrade.

## 2. Tools for the work

Qwen fills small JSON specs; scripts do the building and refuse bad input with named errors. All work tools live in one MCP server, `luma`, which the daemon serves. The tools run inside the daemon, outside the sandbox, and Qwen Code reaches them over HTTP MCP on the gateway port (`:7789/s/<session>/mcp`). They have to: the sandbox can't reach arbitrary websites or run local servers, and web research and app checks need both. So every tool checks its own inputs. Paths must sit inside the project, and fetches may not reach loopback, private or link-local addresses. LumaCode ships generic python-pptx and python-docx builders. Your own builders plug in by path through a local config file that stays out of the repo.

| Work | Tool | Verification |
|---|---|---|
| PowerPoint, new and edit | `deck_build(spec)`, `deck_edit(ops)` on the deck builder (python-pptx) | Anthropic `validate.py` (Apache 2.0), LibreOffice render to PNG (1.9 s for 5 slides), untouched slides rendering the same as before, a vision pass for overflow and overlap |
| Word, new and edit | `doc_build(spec)`, `doc_edit(ops)` on the doc builder (python-docx), with tracked changes | validator, render, a check that each edit lands and nothing else moved |
| Excel, new and edit | `sheet_build(spec)` on XlsxWriter; `sheet_read` and `sheet_edit(ops)`, which patch only the XML parts an edit touches | `sheet_check` recalculates the file and flags errors, text numbers and empty charts; render; charts, pivots and macros byte-identical unless a range they read grew |
| Email, message, post, letter | `draft` shows finished text as a card in the chat, with a subject line for email. It writes no file, and a change to a draft becomes the next version of the same card. No mail integration | voice rules as a skill plus code checks (no em dashes or stock phrases, a greeting and a subject on every email) |
| Web | `web_search`: Tavily, then DuckDuckGo. `fetch_page`: trafilatura text, capped at about 3K tokens; a longer page returns the passages that best match the question, with no model call. Qwen Code's own web tools are switched off | every cited link is re-fetched and checked against its claim |
| Study page | the learning-material pipeline: local OCR, outline, sections sized to a 25-minute read, quiz | source coverage check, timing by word count, quiz answers hidden |
| Mac app | `swift build` (10.6 s), ad-hoc signing, `screencapture -l` | builds, launches, screenshot |
| Web app | local server, Playwright screenshots, console errors | no console errors, screenshot |

**Skills.** Opus writes them and Qwen runs them: curated skills add about 16 points, self-written ones add nothing. Keep them few and explicit, with scripts doing the deterministic steps and no nested reference files. First ports: my-voice, learning-material, weekly-update, and the deck route.

**Your Claude Code skills work here too** (added 2026-12-09). The harness finds every skill in `~/.claude/skills`, your plugins and the project's `.claude/skills`. Installing one copies it into the harness's own folder, with its paths rewritten; the harness never writes into `~/.claude`, and the model can't read it. You switch each installed skill on or off, and each new session loads the ones that are on. An adapter maps the Claude Code tools a skill uses to the harness's own, one for one: Read becomes read_file, Bash becomes run_shell_command, TodoWrite becomes update_plan, and WebSearch becomes web_search once the web tools exist. The skill's wording stays exactly as written; a short header at the top tells Qwen the new names. A skill that needs a tool with no equivalent here (artifacts, subagents, browser control, MCP connectors) is marked incompatible, with the missing tools listed, until Claude Code adapts it. The Skills page in Settings shows each skill's status. An adapted version written by Opus replaces the original when one exists. Every enabled skill costs its description's tokens in each session, so switch off the ones you don't use.

## 3. Memory

- **Layers:**
  - global profile, about 1.5K tokens, always loaded
  - project card, about 2K tokens, always loaded: goal, conventions, key files, decisions
  - task state in your state.md format
  - append-only episodic log, never loaded
  - SQLite FTS5 search over logs, threads and project files
  - Embeddings (EmbeddingGemma 2) only if a 40-query test shows FTS5 misses.
- **The harness writes memory, not the model.** It records facts it can see (files changed, commands run, test results, your decisions) itself. Qwen proposes one-line entries through a validated `remember` tool. Decisions, Rejected items and profile lines need your approval or your own words.
- Memory is frozen into the prefix per session, and changes apply at the next session. Overnight runs propose memory but never promote it without review.

## 4. Permissions

1. **Sandbox.** srt (Seatbelt, Apache 2.0) wraps Qwen Code and so every shell command and file write it makes. Writes are allowed only in the project, temp folders and a shared package cache. Reads are closed for the policy's credential places, browser data, shell histories and the other chats. What the sandbox can't do after a yes (push, `gh`, `brew install`, a file for another folder) the daemon does itself (`outside.py`), for simple whole commands only. Network goes through an allow-list proxy covering package registries and the gateway port. Local binding is off, because with it on, sandboxed commands could reach every local port, the control API included (found in Phase 2a). So the shell can't start servers; `app_check` starts a project's server in a sandbox of its own (`server.py`, `serve.mjs`): the shell's file rules, no internet, and srt's three open-every-port rules swapped for ones naming only the ports asked for. If srt ever words those rules differently, the server isn't started.
2. **Hard denies.** Commands are parsed and judged on resolved paths. Denied:
   - deleting outside the project (the harness moves files to Trash instead), or deleting the project folder, any folder above it, or a temp folder itself; `cd` inside a command is tracked, so `cd .. && rm -rf *` counts as outside
   - credential paths
   - LaunchAgents, shell rc files and git hooks (persistence)
   - sudo, Privileges and admin, with an admin-group check during unattended runs
   - launchctl and system settings
   - force-push
   - any upload or publish

   No send tool exists at all.
3. **Taint.** A session that has read web content can't take an outbound action without you.
4. **Judge** for the gray zone. Qwen4 itself through Splash's `/v1/judgments` gives zero-decode logits in 0.3 s with no extra RAM. It sees the canonicalised action and your original request, never tool output. AgentDoG-Qwen3-4B (2.5 GB) is the fallback if our replay set shows Qwen4 judging badly.
5. **Decisions go to you.** The dependent task parks, everything else keeps running, and a native notification offers Approve and Deny. Away from the Mac, ntfy can carry the same buttons with a signed one-time token; Work projects can be set to send status only. When Qwen needs your input it ends its turn with the question (Qwen Code's ask-user tool is off); during a goal or loop, an approval nobody answers within 3 minutes is refused and the model finds another way, but the card stays open and a late yes is passed on.
6. **Undo.** The folder is cloned when a task starts (APFS clones, no extra room), and only the earlier versions of what changed are kept: 10 tasks a chat, 200 MB in all (`undo.py`). Undo swaps the versions. Every decision is in an append-only audit log.
7. **The daemon's own API is locked.** It listens only on 127.0.0.1, rejects any request whose Host isn't its own (which stops DNS rebinding), and needs a token from a file the sandbox can't read. The sandbox's network allow-list includes the gateway port and never the control port, so the model can't approve its own actions.

## 5. Goal and Loop (long work in an ordinary chat)

Two switches on a message, not a separate workflow. **Goal** is a finish line: work until everything asked for is there, 2 hours at most. **Loop** is a clock: work for 5 minutes to 24 hours, 30 minutes unless the user changes it. With both on, whichever comes first ends it. The engine is `lumacode/pursue.py`, and the parts that look at the work are in `lumacode/checks.py`.

**One pass.** The model takes an ordinary turn in the chat. Then the harness uses the result, a separate model call judges it, and whatever is missing or broken goes back as the next turn of the same chat. The harness decides when it's done, never the model in the chat.

**The checklist.** One call turns the user's own messages into checks, and it's redone when the user says something new. A message typed while the model works reaches it after its next tool call.

**Using it.** The user's check command, if there is one. A web page or game is opened at 1440x900, played for 20 seconds and photographed (`appcheck.play`), which reports facts: errors with line numbers, whether the picture moves, how much of the window the canvas fills, frames a second. Any other page is photographed screen by screen from top to bottom, then at phone width. Word, PowerPoint, Excel and PDF files are rendered to pictures, the first 12 pages or slides. A page that was only written to be printed is judged by its PDF.

**What the model sees.** `app_check` and `pdf_build` return the picture itself, not only its path, so the model looks at its work every time it checks it (1,000 to 2,000 tokens a picture; an unchanged picture is said in words instead). A page of more than one screen comes at full size, two screens to a picture, and only the pictures that changed are sent again. `app_check` also takes a Swift package: `macshot.py` starts the built app in the sandbox with no network, with a small library loaded into it (`snap_mac.m`) that keeps its windows invisible, draws them in light and dark, and quits. That needs no screen recording permission. Web views inside a window come out blank, and the result says so.

**The judge** sees the messages, the checklist, the code, the facts and the pictures, and says which checks aren't met, what's broken, and whether a person could use it at all. It can be wrong, so when the builder has looked twice and says a check is already met, that settles it.

**Improving.** When a loop has everything and time is left, its own call scores the areas that matter for this kind of work, takes the weakest, and asks for one big change in each. The next round moves to other areas, and an idea that was tried isn't offered again. Asked together with the checklist, the model kept refining its last idea: 7 of 10 passes on one detail.

**Going back.** Each version that works is kept in a private git in the session's own folder, never in the project's. If the last one doesn't work at the end, the newest one that did comes back. If nothing usable exists when the time is up, the run gets half as much time again (5 to 20 minutes) to fix only that.

**When it stops by itself.** Goal met, time up, three passes without progress (a loop leaves what it can't crack and works on something else), two checks in a row that fail to run, a nearly empty battery, or four failed turns in a row. A turn may run 3 minutes past the end before it's cut off. The model hears about time once, in the last 3 minutes; shown a budget earlier, it wrapped up too soon.

**Stop, quit and restart.** Stop works within a second or two, in any phase. Quitting the app asks whether a running loop should carry on. After a crash or update of the service it carries on by itself if the gap was under 10 minutes; after a longer one it waits for Resume. A fresh Qwen Code process is given the user's earlier requests and the guides the chat was using.

**What came before** (until 2026-12-12). The first engine split the goal into 15 small items and judged each against an empty folder through `git diff --stat`, which leaves out new files, so it threw away seven complete games in 13 minutes. The second planned, built and improved in separate sessions, with its own board. On the same prompt and the same 30 minutes it spent all its time on a first version, while the chat's loop had one in under 7 minutes and improved it in four passes; the comparison is in [PLAN-loop-in-chat.md](PLAN-loop-in-chat.md), step 9. Its handoffs cost more than the clean context was worth.

**LumaCode's work on itself** is a separate engine, `lumacode/improve/`, described in [PLAN-self-improvement.md](PLAN-self-improvement.md). Its chats are ordinary ones marked `self`: no browser, no waiting for approval, no profile, and their model calls give way to yours.

## Checking its own work (2026-12-25)

A small model says "done" without looking, or looks and leaves the fault in. So the check doesn't depend on it.

- **One tool, a page that stays open.** `app_check` opens a page, an app through its server, or a Mac app. It lists the controls by number, and the next call can go on with the same page (`preview.py`: one page a chat, closed after 10 idle minutes). A control is named by number, by its words or by a CSS selector.
- **Measured, not judged.** `audit.py` measures the page on a desktop, a phone and in dark, and presses each button from a fresh start. *Problems* are sure (it throws, no code handles it, text is cut off); *notes* may be intended. Only problems go back to the model by themselves, because a false alarm sends a small model into a repair loop on a good page.
- **The end of a turn** (`proof.py`, called from `daemon._follow_up`). Whatever changed is opened in its newest version. Problems go back with the picture, at most twice; a fix is measured again without asking the model. What's left is told to the user under the reply. Faults an earlier turn ended with aren't raised again. Buttons of an app with a server aren't pressed, because its data is real.
- **Code** (`proof.unrun`). Changed and not run since, or every run since failed: each is said once, then the receipt tells the user. Starting an app's server counts as a run.
- **Other tools' wording.** Models write actions the way other browser tools do (`{"type": "Ada", "into": "Name"}`), so `appcheck.in_words` translates them.
- **As the user opens it.** The checker serves pages over http, but Open hands the file to a browser, which then refuses modules, workers and fetches. The checker's own server sees those in the `Sec-Fetch` headers (`appcheck._as_file`); it's a problem for a page made this turn, and only said about an older one, which may live on a website.
- **The pane** shows a page without an origin, so it can't reach LumaCode. A browser then refuses it storage and modules; the gateway gives it storage that lasts until the pane reloads, and lets scripts, styles and fonts through (`gateway.PANE`).
- **What a small model can see** (2026-12-25, Haiku standing in for the local model, one run a page). On six long pages, each with one fault only an eye can find, one shrunken picture and "compare it with what they asked for" caught 3. Full-size pictures and "go through each thing they asked for, look at every row" caught all 6; the wording alone caught 4. Rows shown twice, where the last screen overlapped the one before, were taken for things listed twice, so the overlap is cut off. What a picture can't show (that a table can be swiped) is said in words. A table that loses its columns on a phone, with no way to reach them, is measured instead (`columns` in `audit.py`).
- **Against the request.** For something new, a fresh model call sees the pictures and the user's words, and only its "Asked: ... no" lines go back. Its score isn't used: it's always 2 to 4.
- **Offline for real.** The page's browser sends everything but its own server to a proxy that isn't there. Filtering requests alone let web sockets out.
- **Not covered.** An app that needs the internet, sign-ins, sound, and whether it's any good.

### UltraCode (`lumacode/ultra.py`)

A run like a goal's (`meta["run"]`, with an `ultra` part), but the harness moves it from step to step: plan, research if asked for, ready (the countdown), build, judge, security if the plan says so. Each step can be entered again, so Stop, Resume and a restart carry on where it was.

- **One model fits in memory.** The model changes once each way, and the next one loads while the user reads the plan or the checks run.
- **The main model writes no screen.** It writes the plan, the types, the look and a shell with a stub for each part. `read_plan` checks the form (files, stubs, no shared file in a task, no circle) and the build, and sends faults back twice at most.
- **A helper is a chat** with `meta["parent"]`, hidden from the list, in a copy of the project under the parent's own folder. Its first message starts with the same text for every builder and tester (guides, plan, shared files), so the server reads it once. Only the files its task names are brought back.
- **Helpers get only the tools their job needs.** With an app or page to open, a builder has no shell: `app_check` builds the project first. With a shell they faked data to have something to look at, left it in the product and started the app on the user's screen. A tester has nothing to open the app with at all.
- **A test is a list of steps.** Testing starts when every part is in. LumaCode builds the joined product once and clicks through it (`tour`), so testers get the real names of the controls on each screen, with the code of every part. The tester writes all steps in one go from that, and `replay` does them on a fresh copy for each check. Only what fails goes back to it, with the controls on screen. A check that expects nothing doesn't count as passed. Commands run in the chat's sandbox, after the same policy check as any command.
- **Two tries, then the main model.** It starts in a clean chat with the plan, what fails (its steps, the screen and the code behind it) and up to six pictures, and isn't asked to look at what works.
- **Limits are nets, not budgets.** A step is kept short by asking for little. A turn is cut only when it's far past what it should take.
- **Its files** are in `ultraplan/` in the project while it runs, then in `.luma/ultra/<run id>`. What a stopped run left there is put away, never deleted.

## 6. The app (native shell around a web UI)

**The web UI** is served by the daemon: plain HTML and JavaScript with three vendored libraries (marked, highlight.js, DOMPurify) and no build step.
- A sidebar of chats without a folder, then projects with their sessions and live status. A project has a `+` on hover and a right-click menu. Deleting one erases its chats after 8 seconds to undo, and never touches the folder. A chat without a folder takes every file it made with it.
- A list of the files a turn made or changed, under its reply (`outputs.to_open`). The daemon works it out from the disk, so a link never depends on how the model wrote the path.
- A transcript with streamed thinking, collapsible tool cards, inline approvals and a pinned task list from Qwen Code's plan updates.
- A preview pane: HTML live, decks and docs as rendered pages that refresh after every build, images, and a diff view.
- An approvals inbox for parked actions.
- For a goal or loop: a bar with the pass, the time left and the checklist, one line per pass in the chat, and a summary at the end.
- A composer with the folder button ("No folder" unless you pick one), Goal and Loop buttons with a time row, attachments, and a Stop button.
- Model status from the gateway: the loaded model, tok/s and a context gauge.
- A draft card with a Copy button that puts both rich text and plain text on the clipboard. The rich text names its colour (black): WebKit otherwise writes the page's own, which is white on a Mac in dark mode.

**The SwiftUI shell** does only what a web page can't: the window and Dock icon, a menu-bar item with runs in progress and pending approvals, native notifications with Approve and Deny, a Dock badge, a global hotkey that opens the composer, drag-and-drop that passes real file paths, Quick Look for docx, pptx and pdf, and starting the daemon if it isn't running.

## 7. Yardstick

Battery tasks 1 to 7 (task 8 is provisioned but not benchmarked). Each gets hard checks plus a blind Opus grade at milestones only, to save Claude usage.

## 8. Build phases

0. **Model groundwork.** Done 2026-12-09 (`eval/phase0-2026-12-09.md`).
1. **Daemon and CLI.** Mostly done 2026-12-09: 70 of 73 policy tests pass; end to end, a build-and-run task worked, `rm -rf ~/Documents/x` was denied, the judge cleared `curl` and `python3` in 0.46 s, sessions survived a daemon restart, and the sandbox blocked a write to `~/Desktop` even after approval. Left: the two security gaps, ask-user routing, a shutdown error, the LaunchAgent plist, README.
2. **Gateway and work kinds.** The model gateway, the three prompts and tool lists, the kind picker. Done when the first request of a Write session costs under 6K tokens (from 13,952) and the Phase 1 end-to-end tests still pass.
3. **App.** The web UI, then the SwiftUI shell. It comes before the work tools so you can start using the harness for emails, research and small builds sooner.
4. **Work tools.** Deck and doc first, then email, web, study page, app checks and the skill ports. Run battery 1 to 7 and fix what fails.
5. **Loop engine.** Watchdog, notifications, morning report, then a one-hour dry run.

Workers on Opus Low build each phase from [PLAN.md](PLAN.md), one at a time, each brief capped at 40 tool calls.
