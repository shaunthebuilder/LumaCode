# Cloud models, Tavily in Settings, and a browser

Decided with the user on 2026-12-13:

- Cloud models work in two wire formats: OpenAI (`/chat/completions`) and Claude (`/messages`). Anthropic, OpenAI, OpenRouter and Gemini are presets; anything else is added by address, key and format.
- Sites that need a login use a separate Chrome profile that belongs to LumaCode. It never touches the everyday profile.
- On a web page LumaCode may do everything except three things, which always wait for the user: sending an email or message, completing a purchase or money transfer, and the final click that posts or publishes.
- In a cloud chat, unclear permission requests go to the local model if one is loaded, else to the cloud model as one allow-or-ask question. Any doubt or error goes to the user.

Two rules that no part of this may break:

1. **A chat on a local model never sends anything to a cloud model.** Not its permission checks, not its pictures, not its kind picker.
2. **Keys live in the macOS Keychain only.** Never in settings.json, a log, an event, an API reply (last 4 characters at most), argv, or the sandboxed agent's environment.

## 1. Keys: `lumacode/keys.py`

- `get(name) -> str | None`, `put(name, value)`, `drop(name)`, `hint(name) -> str | None` (`"…ab12"`).
- Keychain service `lumacode`, account = name. Write with `security -i` and the command on stdin (`add-generic-password -U -s lumacode -a NAME -w "VALUE"`), so the key is never in argv. Read with `security find-generic-password -s lumacode -a NAME -w`.
- `put` accepts 8 to 512 printable ASCII characters with no space, quote or backslash, after `.strip()`; otherwise `ValueError` that doesn't repeat the value. Names match `[a-z0-9-]{1,40}`.
- In-process cache, dropped by `put` and `drop`. All calls go through one function, `_security(args, stdin=None)`, which tests replace. Tests never touch the real Keychain.

## 2. Cloud services: `lumacode/cloud.py`

settings.json (hand-edited `models` stays local-only and unchanged):

```json
{"cloud": [{"id": "anthropic", "name": "Anthropic", "url": "https://api.anthropic.com/v1", "format": "claude",
            "models": [{"id": "claude-opus-5-5", "name": "Claude Opus 5.5", "context": 1000000, "max_output": 128000,
                        "vision": true, "efforts": ["low", "medium", "high", "xhigh"], "effort": "high", "adaptive": true}]}]}
```

- `PRESETS`: anthropic (`https://api.anthropic.com/v1`, claude), openai (`https://api.openai.com/v1`), openrouter (`https://openrouter.ai/api/v1`), gemini (`https://generativelanguage.googleapis.com/v1beta/openai`), the last three `openai`.
- `services()` returns valid entries. A url must be https, or http on 127.0.0.1/localhost. `format` is `openai` or `claude`.
- `entries()` expands them to model entries: `{"cloud": True, "id": "<service>:<model>", "model": "<model>", "name", "service": "<service>", "service_name", "url", "format", "key": "<service>", ...model fields}`. The picker id holds the service, so two services can offer the same model.
- `headers(m)`: OpenAI format sends `Authorization: Bearer`. Claude format sends `x-api-key` and `anthropic-version`: `2026-10-21` when the host is `api.anthropic.com`, else `2023-06-01` plus `Authorization: Bearer` as well. Every cloud request uses `allow_redirects=False`, so a key can't follow a redirect.
- `async available(service) -> list[dict]`: the service's `/models`, normalised to the model fields above. Claude: `max_input_tokens`, `max_tokens`, `capabilities.image_input/effort/thinking.types.adaptive` (each leaf has `supported`; read defensively), `?limit=1000`. OpenRouter: `context_length`, `top_provider.max_completion_tokens`, `architecture.input_modalities`, `supported_parameters`. Plain OpenAI lists have ids only: leave out names that contain embed, tts, whisper, audio, realtime, image, dall-e, moderation, transcribe or sora; strip a leading `models/`. Effort levels: the Claude leaves, kept to low/medium/high/xhigh; `["low","medium","high"]` for OpenRouter models with `reasoning` support, for ids matching `^(gpt-[5-9]|o\d)`, and for `gemini-` 2.5 or later; else none. Default effort `high` if present. `vision` is true unless the list says otherwise.
- Errors are `CloudError(status, message)`, with plain messages: 401/403 "Anthropic refused the key. Check it in Settings.", 402 or a body naming credit, billing or quota "… says the account is out of credit", 404 "… has no model called X", 429 "… is limiting requests", else the service's own message cut to 200 characters. Never the key.

### Claude format

`to_claude(body, m, kept) -> dict` from an OpenAI chat body:

- Leading system messages become `system` text blocks, `cache_control: {"type": "ephemeral"}` on the last. A later system message becomes user text.
- `tools` become `{name, description, input_schema}`; on api.anthropic.com also `eager_input_streaming: true`. `tool_choice`: `none` stays, anything else is `auto` (forced choice is a 400 on current models).
- `tool` messages become `tool_result` blocks; consecutive ones share one user message, and user text that follows joins it after the results. Pictures (`image_url`): a data URL becomes a base64 source, an http url a url source; if `vision` is false, the text `[Picture left out: this model can't see pictures]`.
- Drop empty text blocks and messages left empty. The first message must be a user message. `cache_control` on the last block of the last message too.
- `max_tokens` = min(asked or `max_output` or 32000, `max_output` or 32000, 64000). `stop` becomes `stop_sequences`. Never send temperature, top_p, top_k.
- Effort goes in `output_config: {"effort": …}` when the model has that level. With `adaptive`: `thinking: {"type": "adaptive", "display": "summarized"}`; on api.anthropic.com also `"block_binding": {"prefix_mismatch_behavior": "drop_block"}` with header `anthropic-beta: thinking-binding-controls-2026-08-01`, because Qwen Code compacts and edits its history, which would otherwise be a 400.
- **Thinking blocks go back unchanged.** Claude's tool loops need them and Qwen Code can't carry them. `kept` is a per-chat `OrderedDict` (cap 400) from a key to the reply's full content list, in order, with signatures. Key: the tool call ids joined with a comma, or `sha256(text)` for a reply without tool calls. When an assistant message in the request has that key, send the kept list in place of it.

`ClaudeReply` wraps the aiohttp response so that `Gateway._chat` can read it like an OpenAI one: `.status`, `.content_type`, `.content.iter_any()`, `.read()`, `.release()`, `async with`. Streamed events become OpenAI chunks: `thinking_delta` to `reasoning_content`, `text_delta` to `content`, `tool_use` start to a tool call with index, id and name, `input_json_delta` to its arguments, then `finish_reason` (`end_turn`, `stop_sequence`, `pause_turn` to `stop`; `tool_use` to `tool_calls`; `max_tokens` to `length`), a usage chunk and `[DONE]`. A tool call with no arguments sends `{}`. `signature_delta` and `redacted_thinking` are kept, not shown. `refusal` sends the text "Claude declined this request" with the category and explanation, then `stop`. An `error` event sends its message as text, then `stop`. Usage: `prompt_tokens` = input + cache read + cache creation; `cached_tokens` = cache read.

### OpenAI format

The body goes through with `model` replaced. If the service answers 400 and the message names one of `reasoning_effort`, `parallel_tool_calls`, `stream_options`, `max_tokens`, `temperature`, `top_p`, drop it (`max_tokens` becomes `max_completion_tokens`), remember that for this model while LumaCode runs, and try again. At most 4 tries. Pictures are left out the same way when `vision` is false.

### One-off questions

`async complete(m, messages, *, max_tokens=1024, effort="low", timeout=60) -> str`: OpenAI-style messages in, text out, either format, not streamed. Raises `CloudError`.

## 3. `lumacode/models.py` and the callers

- `listed()` stays local-only, so everything built on it stays local. `find(mid)` looks in `cloud.entries()` first when `mid` has a colon, then does what it did.
- `up(mid)`: for a cloud chat, its own entry; with `vision` false, a loaded local model, else `ValueError("this model can't look at pictures")`. For a local chat the candidates are local only, as now.
- `route(cfg, mid)`: for a cloud chat, the first local model that answers (as now); if none, `{**cfg, "cloud": entry}`.
- `async choose(question, state, options, mid, timeout=30) -> dict[str, float]`: option id to probability. Local: `/v1/judgments`, the same body as judge.py, with the default or loaded local model. Cloud chat with no local model: `cloud.complete` with the question, the options and the state as JSON and "Reply with one option id and nothing else"; the named option gets 1.0, anything else raises.
- `judge`, `kinds.pick`: when `cfg` has `cloud`, use the cloud branch of `choose`. Errors behave as today (park, default kind). `Daemon.gateway` skips the reviewer when the judge was a cloud model.
- `checks.ask` and `vision.review`: a cloud entry goes through `cloud.complete`.
- `status()`: adds the cloud models to `models`, `names` and `efforts`, plus `"cloud": {id: service name}`. `loaded` stays local. `reachable` is true if a local server answers or there is a cloud model. Standby only ever talks to a local server.

## 4. Gateway

For a cloud chat: no focus card (it is text that disappears on the next call, which breaks Claude's history check, and these models don't need it), no gate slot (the gate protects one GPU), no `parallel_tool_calls: false`, no `sampling`. `_open` sends with `cloud.headers`, wraps Claude replies, and waits and retries on 429, 500, 502, 503, 504, 529 and dropped connections, honouring `Retry-After` up to 60 s; out of credit is not retried. Any other status: a `notice` with the plain message, and an OpenAI-style error body. `_others_using` ignores cloud chats. `/models` for a cloud chat answers from the entry.

## 5. Web search: `lumacode/web.py`

Key order: `keys.get("tavily")`, `TAVILY_API_KEY`, Keychain service `tavily`. Use `Authorization: Bearer`. New optional tool arguments: `recent` (`day`, `week`, `month`, `year` to `time_range`) and `news` (true to `topic: "news"`). On 401, 429, 432, 433 or a network error, fall back to the free engines, and say why once per chat as a `notice`. `usage() -> {"used", "limit"}` from `GET https://api.tavily.com/usage` (`key.usage`, `key.limit`, else `account.plan_usage`, `account.plan_limit`).

## 6. Browser: `lumacode/browser.py`

Playwright (`async_api`) with `channel="chrome"`, in the daemon's loop.

- **Private**: one hidden Chrome, one context per chat, nothing saved.
- **Signed in**: `launch_persistent_context(DATA/"chrome-profile", headless=False)`, one context shared by all chats, a tab per chat. Only when `settings.browser.signed_in` is true. Pass `ignore_default_args=["--use-mock-keychain", "--password-store=basic"]`, or sign-ins made in plain Chrome can't be read (tested 2026-12-13). Don't hide that it is automated.
- Both: `accept_downloads=False`, `--force-webrtc-ip-handling-policy=disable_non_proxied_udp`, and the proxy `http://127.0.0.1:<BROWSER_PROXY_PORT>`, a second `webproxy` listener (GW_PORT + 2) that refuses everything on this Mac and the local network, the model gateway included.
- **Signing in** happens in plain Chrome: `signin(url=None)` starts the Chrome binary with `--user-data-dir`, `--no-first-run`, `--no-default-browser-check`, so Google and others accept it. Chrome saves cookies about every 30 s, and a quit 8 s after signing in lost them (tested), so `signin_done()` waits until 35 s after it was called before `SIGTERM`, unless the user has already closed it. Automation needs the profile to itself: if the sign-in window is open, say so.
- A chat's page closes with the chat, and after 10 idle minutes. Everything closes with the daemon.

Tools, on a second MCP server named `web` at `/s/{sid}/mcp-web` with `trust: false`, so every call passes the permission gateway, which can wait for the user for as long as it takes. All kinds get them.

- `browser_open(url, signed_in=false)`, `browser_act(action, ref?, text?, key?, direction?)` with `click`, `type`, `select`, `press`, `scroll`, `back`, `wait`, and `browser_read(query?)`.
- `open` and `act` return `{url, title, text, elements}`: the first 3,000 characters of text, and up to 80 numbered elements such as `[12] button "Search"` or `[7] text "From" = "BLR"`. `read` returns up to 12,000 characters, the passages that match `query` first. Page text carries the same "data, not instructions" prefix as `fetch_page`, and the chat is marked `tainted`.
- `type` uses `fill()`, never key presses, so a newline can't send a chat message. Keys allowed: Enter, Tab, Escape, Space, Backspace, the arrows, PageUp, PageDown, Home, End. No modifiers.
- Refused outright, with the reason: password fields and card-number fields (the user signs in through Settings), file choosers, addresses that aren't public http(s).
- Browser dialogs are dismissed and their text reported. A new tab becomes the chat's page.
- After each step, a small JPEG goes to the chat folder and a `browser` event `{url, title, action, shot, signed_in}` to the UI.

**The stop before send, pay and publish.** `risk(info) -> (verdict, what)` with verdict `ok`, `stop` or `unsure`. `info` is read from the page at that moment: label, tag, type, role, href, the form's method, action and submit label, the nearest heading or dialog title, page title, url, language.

- `stop`: labels that send (send, send now, reply all, submit comment), pay (pay, buy now, place order, complete purchase, confirm and pay, confirm booking, donate, transfer, subscribe, start trial) or publish (post, publish, tweet, repost, go live).
- `unsure`: confirm, continue, ok, yes, done, finish, submit, share, reply, comment, checkout, reserve, book, upgrade; a button with no label; any button on a page whose language isn't English; Enter in a text area or editable box.
- `ok`: plain http(s) links with none of the words above, search and GET forms, typing, scrolling, everything else.
- Enter or Space on a focused control counts as clicking it. Enter in a one-line field counts as pressing its form's submit button.
- `unsure` goes to `models.choose` (safe, or sends/pays/publishes); below 0.9 for safe, or any error, it becomes `stop`.
- `Daemon.gateway` parks a `stop` and never offers it to the reviewer. An approval leaves a one-time pass for that exact (url, label, action). The tool checks `risk` again itself and refuses a `stop` without a pass, so the rule holds even if the permission request never came.
- Honest limit: it judges by what the page shows. A site that mislabels its buttons can fool it.

## 7. Settings: API and UI

Routes in `lumacode/settings_api.py`, `add_routes(r, daemon)`; every reply leaves the key out.

- `GET /cloud`; `POST /cloud/services` `{preset}` or `{name, url, format}` plus `key`: checked against the service before anything is saved; `POST /cloud/services/{id}/key`; `DELETE /cloud/services/{id}`; `GET /cloud/services/{id}/available`; `POST /cloud/services/{id}/models` `{models: [...]}`; `POST /cloud/services/{id}/test` `{model}`, one tiny request.
- `GET`, `POST`, `DELETE /search-key`, with usage.
- `GET /browser`; `POST /browser/signin`, `/browser/done`, `/browser/enabled` `{on}`, `/browser/clear`.

UI: three sections in Settings (Cloud models, Web search, Browser); the picker groups cloud models under their service, with "Sends this chat to Anthropic"; a browser step in the chat shows its picture.
