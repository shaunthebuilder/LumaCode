> Written before the rename to LumaCode: `lh` is now `luma`, `lhd` is `lumad`, the old `harness/` folder is the repo root, and runtime data moved to the data home.

# Phase 2 notes

## 2c steps 1-2
- Qwen Code 0.29.7 default base prompt: ~2,580 tokens (10,319 chars), dumped to prompts/reference/qwen-default.md.
- Separate startup context: yes. getEnvironmentContext builds a system-reminder with date, OS, cwd and the working-directory folder tree, plus deferred-tool and available-skills reminders. Size not measured; tree-dependent. Setting `skipStartupContext` disables it.
- Core (11): edit, enter_plan_mode, exit_plan_mode, glob, grep_search, read_file, run_shell_command, skill, tool_call, tool_search, write_file.
- Deferred (19): agent, cron_create/delete/list, enter/exit_worktree, get_goal, update_goal, list_agents, loop_wakeup, monitor, notebook_edit, read_mcp_resource, record_artifact, report_findings, send_message, task_stop, web_fetch, zoom_image.

## 2c steps 3 + 3b (2026-12-09)
- New `lh/mcp_http.py`: per-kind allow-lists, `{{TOOLS}}` rendering into per-session `qwen-home/system.md` (QWEN_SYSTEM_MD), startup line (date, macOS, folder, 30 entries), JSON-RPC MCP (initialize, tools/list, tools/call: update_plan, remember). Gateway serves `POST :7789/s/{sid}/mcp`. Settings: tools.core + explicit tools.exclude, model.skipStartupContext, contextWindowSize 72000, mcpServers.lh {httpUrl, trust, alwaysLoadTools}. Kind from API `kind` / `lh new --kind` (default build). stdio lh-memory deleted.
- Tests: 101 pass (new tests/test_mcp_http.py).
- Live build: app.py printed 4, 26.6 s.
- Live write: model listed "edit, glob, read_file, run_shell_command, skill, write_file". No tool_search, no plan mode. First prompt_tokens 6,924 (2a: ~10.2K).
- Open: update_plan/remember NOT exposed to the model, although Qwen hit /mcp 12 times. Probably tools.core filters MCP tools by a name form other than mcp__lh__X. Chat-compression threshold key not found/set. Restored a lost parametrize on test_focus_card_length (equivalent cases).

## 2c-iii (partial, 2026-12-09)
- Bug 1: not settled. Bundle check: `alwaysLoadTools` is a real per-server key (chunk-FNM3M6B6 passes it into DiscoveredMCPTool); the tools.core allow-list only filters built-ins, and `mcp__*` names are exempt from the eager allow-list (isExemptFromEagerAllowList). So neither core nor deferral hides them. qwen.stderr.log is empty. Prime suspect is now MCP discovery or registration failing. To capture the evidence, model_call events now carry `tools` (the tool names the model was sent).
- Context: contextWindowSize 131072, model.chatCompression.contextPercentageThreshold 0.85 and context.autoCompactThreshold 0.85 (a real 0.29.7 key, chunk-5SVIGVPR) (daemon.py).
- Picker: lh/kinds.py uses judge.py's /v1/judgments shape. POST /sessions takes `request` (falls back to `title`). An explicit kind wins. A `kind` event is written at create. Unit test added. 105 pytest pass.
- Unfinished (out of budget): no live runs. Still to do: tool-list check, plan event, live check of the settings, 9-sample picker accuracy, first-request tokens per kind. The CLI must be run through the README's command, not `lh` on PATH.

## 2c MCP tools (worker, 2026-12-09, partial)
- Server is fine: Qwen debug log (QWEN_DEBUG_LOG_FILE=1) shows `SessionMcpView[.../luma] applied 2 tools (filtered to 2 registered)`.
- Cause 1 (fixed): the server lived only in settings `mcpServers` while ACP `session/new` passed `mcpServers: []`; the tools never reached a request. daemon.py now passes `{"type":"http","name":"luma","url":".../s/{sid}/mcp","headers":[]}` in session/new. Live session 1209-a4e530: model_call 2 tools include mcp__luma__update_plan and mcp__luma__remember.
- Cause 2 (open): discovery is async, so the FIRST model_call (6,937 prompt tokens, write) still lacks them; the model wrote a file instead, so no `plan` event yet. Next fix: set an asyncio.Event when /mcp serves tools/list for the sid and await it (about 10 s timeout) before the first session/prompt; add a test.
- Also open: picker accuracy (9 samples), build/research first-request tokens, and port 7789 is still in use for a few seconds after `daemon stop`.
- pytest: 105 passed (no new test yet).

## 2c finish (2026-12-09)

- First prompt now waits for Qwen Code's MCP `tools/list` (per-session `asyncio.Event` set in `lumacode/mcp_http.py`, awaited by `Session.wait_mcp` in `lumacode/daemon.py`, 10 s cap) and emits `mcp_ready {wait_s}` or `mcp_timeout`. Observed wait: 0.05 s.
- `Gateway.stop` (`lumacode/gateway.py`) stops the TCPSite, then cleans the runner (shutdown_timeout 1 s); 7789 frees at once. Daemon stop then start back to back worked.
- Tests: `tests/test_mcp_ready.py` (ready, timeout, start/stop/start x3). 108 pass.
- Live (write, 1209-e9e835): first model_call tools include mcp__luma__update_plan and mcp__luma__remember; "Plan these three steps with update_plan..." produced a `plan` event (3 entries), 7.4 s.
- Picker: 9/9 correct. P: write 1.0, 1.0, 1.0; build 1.0, 0.999, 0.999; research 0.966, 1.0, 0.985.
- First-request prompt tokens: write 7,167, build 7,426, research 5,644. Write misses its 6K target (was 6,937 before the MCP tools reached call 1).

## 2d steps 1-3: skills registry core (2026-12-09)

- `lumacode/skills.py`: discovery (user, plugins/**/skills, project; dot-dirs skipped; dedupe by name then hash), frontmatter parser (no PyYAML in venv), tool scan, verdicts against an `available` set (default HARNESS_TOOLS), header, install/update/remove (Trash), registry `skills.json`.
- Scan matches Read, Write, Edit, and also Task, Agent, Skill, Monitor, Cron, Artifact, only as backticked or "X tool" forms, since they are ordinary words too.
- Tests: `tests/test_skills.py` (9) on `tests/fixtures/skills`. 117 pass.
- Dry run over the owner's skills (read-only; skill names are left out of this public note): 74 after dedupe; ready 31, adapted 27, incompatible 16. Of the 9 user skills, 4 are ready, 1 is adapted and 4 are incompatible today: they need browser control, web search and fetch, Claude artifacts, subagents or a terminal connector. ~/.claude/plugins holds 66 plugin skills across installed marketplaces and the version cache; their descriptions alone would cost about 9.5K tokens a session, so discovery should list only enabled plugins.

## 2d steps 4-5: skills wiring (2026-12-09)

- Discovery lists plugin skills only from plugins enabled in `~/.claude/settings.json` (newest cached version wins); user and project skills as before.
- Verdicts are recomputed at daemon start against the tools that exist. Enabling a skill for a kind is refused, with the reason, when it is incompatible or that kind lacks a tool it needs.
- Qwen Code 0.29.7 reads `<QWEN_HOME>/skills` and follows symlinks, so each session's home gets symlinks to the skills enabled for its kind.
- Policy allows reading the data home's skills folder and running python3, bash, sh or node scripts from it.
- API: `GET /skills`; `POST /skills/{name}/install`, `/update`, `/remove`, `/kinds`. CLI: `luma skills ls|install|enable|disable|update|remove`.
- Tests: `tests/test_skills_registry.py`; 122 pass.
- Live (session 1209-6e48a7): after `luma skills install my-voice` and `luma skills enable my-voice --kinds write`, a new write session listed my-voice among its skills. First request: 7,408 prompt tokens (7,167 before; the skill's description adds about 240).
- Found: sessions also list 13 skills bundled with Qwen Code (agent-delegation, autofix-pr, batch, loop and others), several of which need tools LumaCode turns off. Next step hides them.
- Found: a restart fails with EADDRINUSE on 7789 when the old daemon is still exiting; `luma daemon stop` should wait for the process to end.

## 2d follow-up

- Per-session settings now set `skills.disabledLevels = ["project", "extension", "bundled"]` (`lumacode/daemon.py`, `Session._qwen_home`), so a session sees only skills LumaCode placed in `<QWEN_HOME>/skills` (the "user" level). Qwen Code's 13 bundled skills no longer appear.
- `luma daemon stop` waits up to 10 s for the process to exit, then SIGKILLs, and removes `lumad.pid`. `luma daemon start` drops a stale pid file, waits up to 5 s for 7788/7789 to free, else exits with one line naming the port. The daemon removes its own pid file when `run_app` exits or fails (`lumacode/cli.py`, `lumacode/daemon.py`). Stop then start back to back worked 3 times.
- Tests: `tests/test_daemon_lifecycle.py` (4 new), 126 pass.

Live check, each asked "Which skills can you use? Names only.":

| Kind | First-request prompt tokens | Skills named |
|---|---|---|
| write | 5,786 (was 7,408) | my-voice |
| build | 5,804 | none |
| research | 4,011 | none |
