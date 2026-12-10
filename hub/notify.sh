#!/usr/bin/env bash
# Quick CLI for physical StackChan notifications (for Codex, Antigravity, scripts, cron).
# Usage:
#   stackchan-notify <success|error|attention|morning|reminder|info> "<message>" [--silent] [--force]
set -euo pipefail

LEVEL="${1:-info}"
TEXT="${2:-}"
SPEAK="true"
FORCE="false"

shift 2 2>/dev/null || true
for arg in "$@"; do
  case "$arg" in
    --silent) SPEAK="false" ;;
    --force)  FORCE="true" ;;
  esac
done

$(cd "$(dirname "$0")" && pwd)/.venv/bin/python - "$LEVEL" "$TEXT" "$SPEAK" "$FORCE" << 'EOF'
import json, sys, urllib.request
level, text, speak_s, force_s = sys.argv[1:5]
payload = {
    "level": level,
    "text": text,
    "speak": speak_s == "true",
    "force": force_s == "true",
}
req = urllib.request.Request(
    "http://127.0.0.1:8768/api/notify",
    data=json.dumps(payload).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST",
)
with urllib.request.urlopen(req, timeout=120) as resp:
    print(resp.read().decode("utf-8"))
EOF
