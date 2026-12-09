# Phase 3a build notes (web UI core)

## Built
- `lumacode/daemon.py`: `GET /ui`, `/ui/{index.html,app.css,app.js}`, `/ui/vendor/*` (allow-listed map onto `vendor/node_modules`), no token, Host/Origin checks kept. Headers: CSP, `nosniff`, `no-referrer`, `no-cache`.
- WebSocket auth: subprotocols `["luma", "luma-token.<token>"]`, constant-time compare, stream route only; server selects `luma`. The old `?token=` query fallback was removed. `?since=` already existed.
- `POST /sessions/{sid}/cancel` sends the ACP `session/cancel` notification.
- Session summaries now include `kind`.
- Shutdown: sessions close concurrently; `AcpClient.close()` closes stdin, waits 1 s, terminates, waits 2 s, kills.
- `luma ui` opens `http://127.0.0.1:7788/ui#token=<token>`.
- `ui/`: sidebar (grouped by folder, status dots from session status + pending approvals), header with kind and context gauge (last `prompt_tokens` / 131,072), pinned plan, streaming markdown (marked > DOMPurify > highlight.js per animation frame), collapsed thinking, tool rows, approval cards, muted notices, per-turn line, composer with Send/Stop and Esc, new-session dialog, empty state, no-token screen.
- Vendor pins: marked 18.4.1, dompurify 3.5.1, @highlightjs/cdn-assets 11.12.0.

## 3a-ii
- Shutdown closes every browser stream with going-away first, and `run_app` has a 3 s shutdown timeout. The UI reconnects with backoff (1, 2, 4, up to 10 s), resumes with `since=`, and shows "Reconnecting".
- Sessions report `error` when the last turn failed or the agent process died; the error text rides in the summary.
- `GET /status` adds `home` and `model` (upstream, reachable, models served, waiting on backoff). `GET /skills` adds `description`.
- UI: Settings (model box, skills grouped by source with verdict, missing tools, token cost, per-kind toggles, refusal reasons), approvals inbox polled every 4 s with a count badge, friendly tool labels with relative, middle-truncated paths, titles from the first prompt, labelled inputs, everyday example prompts, folder with ~ in the header, End session and a collapsed Ended group.
- Tests: tests/test_shutdown_status.py (stream close under 3 s, error status).

## Not built (later workers)
Previews, diff view, email card.

## Known gaps
- Approval cards loaded from history show "Resolved" when the approval is no longer pending.
- Tests: tests/test_ui.py (4 tests). Live check: WS streamed 16 events for a one-word prompt; daemon stop with a session open took 0.6 s.
