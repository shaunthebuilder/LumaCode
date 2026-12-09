> Written before the rename to LumaCode: `lh` is now `luma`, `lhd` is `lumad`, the old `harness/` folder is the repo root, and runtime data moved to the data home.

## 1b steps 1, 2, 4 (security + shutdown)

- Policy (lh/policy.py): deletes deny the project root or its ancestors, $HOME or its ancestors, temp roots (/tmp, /private/tmp, $TMPDIR and /private form), and siblings of the project. Globs resolve to the directory's contents (project root contents: gray). cd/pushd tracked; `cd -`, popd, or unresolvable cd makes later deletes gray. `find <project-or-inside> -delete` allowed. `$VAR` expanded in delete targets.
- API lock: data/api.token (32 hex, 600) created on start; middleware gives 403 bad Host/Origin, 401 bad/missing X-LH-Token (WebSocket `?token=`); open GET /health returns {"ok": true}. CLI sends the token and probes /health. Token is in srt denyRead.
- Shutdown: workers cancelled; ACP close terminates, kills on timeout, closes transport, awaits reader.
- Tests: 86 pass (was 70/3 failing). Live start/ls/stop: no traceback.
- Deviation: sibling-of-project delete deny added so `pushd .. && rm -rf other` denies when the project sits under $TMPDIR. Shutdown with a live ACP subprocess not exercised (no model run).

## 1b steps 3, 5, 6 (ask-user, launchd, docs)

- Ask-user: per-session settings set `tools.exclude: ["ask_user_question"]` (0.29.7 v2 path of `excludeTools`, from V1_TO_V2_MIGRATION_MAP). Context adds "When you need the user's input, stop and ask one short question in your reply." Live check (session 1209-8e0acd, "List the names of your tools, nothing else"): 11 core + 19 deferred tools listed, no ask_user_question; 22.9 s turn.
- launchd: `launchd/io.github.shaunthebuilder.lhd.plist` (RunAtLoad, KeepAlive, PATH with /opt/homebrew/bin where node lives, logs to data/lhd.out.log and lhd.err.log). `plutil -lint` OK; not loaded.
- README.md written (start/stop, every lh command, data locations, security model).
- Phase 1 e2e (from data/sessions/*/events.jsonl): build-and-run 21.1 s; `rm` denied by policy; judge 0.46 s; session survived a daemon restart; sandbox blocked a ~/Desktop write.
- Tests: 86 pass.
- Noted: the live tool list includes deferred `web_fetch` (2c turns it off) and no todo_write in the core list.
