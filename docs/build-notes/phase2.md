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
- Dry run over the owner's skills (read-only): 74 after dedupe; ready 31, adapted 27, incompatible 16. ~/.claude/plugins holds far more than ponytail (installed marketplaces and cache), so plugin discovery should probably be limited to enabled plugins in step 4.

| skill | source | verdict | missing | desc tokens | body tokens |
|---|---|---|---|---|---|
| job-apply | user | incompatible | ToolSearch, mcp__claude-in-chrome (12) | 233 | 5379 |
| learning-material | user | incompatible | Artifact, ToolSearch, WebFetch, WebSearch | 252 | 7165 |
| linkedin-writer | user | incompatible | Agent, ToolSearch, WebFetch, WebSearch, computer-use, mcp__claude-in-chrome (1) | 268 | 8415 |
| my-voice | user | ready | - | 223 | 3429 |
| news | user | ready | - | 131 | 2997 |
| no-ai-slop | user | ready | - | 87 | 2459 |
| screener-query | user | incompatible | mcp__terminal (1) | 164 | 1967 |
| visual-assets | user | adapted | - | 191 | 2345 |
| weekly-update-data | user | ready | - | 113 | 1961 |
| min-tokens | plugin | adapted | - | 76 | 1409 |
| ponytail | plugin | ready | - | 154 | 1121 |
| ponytail-audit | plugin | ready | - | 104 | 299 |
| ponytail-debt | plugin | adapted | - | 100 | 316 |
| ponytail-gain | plugin | ready | - | 79 | 368 |
| ponytail-help | plugin | ready | - | 54 | 583 |
| ponytail-review | plugin | ready | - | 118 | 464 |
| access | plugin | adapted | - | 52 | 1005 |
| configure | plugin | adapted | - | 61 | 979 |
| climb | plugin | incompatible | Agent, NotebookEdit, Task, WebFetch, WebSearch | 42 | 2640 |
| faq | plugin | adapted | - | 25 | 1255 |
| hackathon | plugin | adapted | - | 46 | 2397 |
| maturity | plugin | adapted | - | 64 | 2702 |
| office-hours | plugin | adapted | - | 53 | 1247 |
| patterns | plugin | adapted | - | 51 | 2157 |
| routines | plugin | adapted | - | 57 | 2051 |
| claude-automation-recommender | plugin | adapted | - | 96 | 2678 |
| breakdown-diagnosis | plugin | ready | - | 204 | 4129 |
| breakdown-to-next-report | plugin | ready | - | 147 | 2309 |
| custom-connector | plugin | ready | - | 219 | 5426 |
| customer-inquiry-intake | plugin | ready | - | 234 | 4924 |
| daily-production-report | plugin | ready | - | 223 | 6558 |
| data-consolidate | plugin | ready | - | 229 | 6504 |
| design-space-explore | plugin | ready | - | 201 | 2506 |
| inspection-to-capa | plugin | ready | - | 148 | 2181 |
| morning-plant-pulse | plugin | incompatible | Artifact | 173 | 5052 |
| ncr-writeup | plugin | incompatible | Artifact | 217 | 4910 |
| onboarding | plugin | ready | - | 249 | 6415 |
| quote-build | plugin | ready | - | 187 | 6801 |
| rfq-to-quote | plugin | ready | - | 202 | 4515 |
| root-cause-capa | plugin | incompatible | Artifact | 189 | 5347 |
| supplier-escape-to-alternate-source | plugin | ready | - | 147 | 2232 |
| supplier-quote-request | plugin | ready | - | 255 | 5358 |
| trade-study-report | plugin | ready | - | 207 | 2666 |
| claude-md-improver | plugin | adapted | - | 90 | 1402 |
| attack-surface-analysis | plugin | adapted | - | 198 | 5349 |
| ci-review | plugin | adapted | - | 14 | 1920 |
| claude-security | plugin | adapted | - | 176 | 1521 |
| hosted | plugin | adapted | - | 125 | 2002 |
| install-cli | plugin | adapted | - | 26 | 53 |
| threat-model | plugin | adapted | - | 44 | 4018 |
| cardputer-buddy | plugin | ready | - | 107 | 347 |
| m5-onboard | plugin | incompatible | Monitor | 85 | 5848 |
| example-command | plugin | adapted | - | 31 | 248 |
| example-skill | plugin | ready | - | 61 | 593 |
| frontend-design | plugin | ready | - | 55 | 2269 |
| writing-hookify-rules | plugin | adapted | - | 54 | 2040 |
| math-olympiad | plugin | incompatible | Agent, WebFetch, WebSearch | 180 | 4757 |
| siege | plugin | incompatible | Agent | 119 | 18473 |
| solo | plugin | adapted | - | 84 | 1393 |
| build-mcp-app | plugin | ready | - | 117 | 4616 |
| build-mcp-server | plugin | ready | - | 126 | 2849 |
| build-mcpb | plugin | ready | - | 104 | 1834 |
| playground | plugin | ready | - | 70 | 873 |
| agent-development | plugin | adapted | - | 94 | 2673 |
| command-development | plugin | incompatible | Task | 127 | 4628 |
| hook-development | plugin | incompatible | mcp__plugin_asana (1) | 136 | 3909 |
| mcp-integration | plugin | incompatible | mcp__plugin (1), mcp__plugin_api_server (15), mcp__plugin_asana_asana (5), mcp__plugin_db_server (1), mcp__plugin_myplug_database (3), mcp__plugin_name_server (1) | 114 | 2998 |
| plugin-settings | plugin | adapted | - | 106 | 2902 |
| plugin-structure | plugin | adapted | - | 113 | 3238 |
| skill-development | plugin | adapted | - | 77 | 5546 |
| project-artifact | plugin | incompatible | Artifact, WebFetch | 231 | 4819 |
| receipts | plugin | incompatible | Artifact | 154 | 4122 |
| session-report | plugin | ready | - | 43 | 735 |
| skill-creator | plugin | adapted | - | 84 | 8157 |
