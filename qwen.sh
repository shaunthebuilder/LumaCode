#!/bin/zsh
# Qwen Code (pinned 0.29.7, vendored) against Splash Qwen4 on :8002. Config lives in the shared qwen-home in the LumaCode data home.
H="${0:A:h}"
D="${LUMACODE_HOME:-$HOME/Library/Application Support/LumaCode}"
export QWEN_HOME="${QWEN_HOME:-$D/qwen-home}" OPENAI_API_KEY=sk-local OPENAI_BASE_URL=http://127.0.0.1:8002/v1 OPENAI_MODEL=qwen4-35b-a3b
exec /opt/homebrew/bin/node "$H/vendor/node_modules/@qwen-code/qwen-code/cli-entry.js" "$@"
