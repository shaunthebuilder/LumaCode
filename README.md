# LumaCode

LumaCode is a local-first agent harness for Qwen4 on Apple Silicon. It runs coding and writing agents on your own Mac against a model served on the same machine. Your files, prompts and replies stay local; only web searches and package installs reach the internet.

## Download

[LumaCode-0.1.zip](LumaCode-0.1.zip) is the native Mac app: a window onto the LumaCode UI with a menu-bar item, approval notifications you can answer in place, a Dock badge for pending approvals, and Option+Cmd+L to bring it forward. It is ad-hoc signed, so the first launch needs right-click > Open.

It has four parts:

- **Daemon** (`lumad`): runs Qwen Code sessions over ACP and exposes a local HTTP + WebSocket API.
- **Model gateway**: sits between the agent and the model server. It adds a short focus reminder to every model call, stops runaway or repeating thinking, retries empty or malformed replies, waits out a model-server restart, and logs tokens and speed.
- **Permission gateway**: every tool call is allowed, denied, or sent to a judge and then to you.
- **Memory**: a global profile plus per-project notes in `<project>/.luma/`, which the harness writes itself; changes the agent proposes wait for your review.
- **Work kinds**: each session runs as Write, Build or Research, with its own short prompt and only the tools that kind needs.

A native Mac app is coming. The design is in [docs/DESIGN.md](docs/DESIGN.md) and the build plan in [docs/PLAN.md](docs/PLAN.md).

## Status

Alpha. APIs, file layout and commands may change without notice.

## Requirements

- macOS on Apple Silicon
- Python 3.12 and [uv](https://github.com/astral-sh/uv)
- Node 20+
- An OpenAI-compatible local model server on 127.0.0.1:8002. Tested with Splash 1.7.8 serving Qwen4-35B-A3B. The permission judge uses Splash's `/v1/judgments` endpoint.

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
