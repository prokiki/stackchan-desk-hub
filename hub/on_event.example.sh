#!/usr/bin/env bash
# Example physical event hook for StackChan.
# Rename/copy to `on_event.sh` and `chmod +x on_event.sh` to auto-run on every tap/stroke!
# Event JSON is passed on stdin, e.g.:
#   {"event_type":"touch","subtype":"tap","duration_ms":0,"action":"head_pat",...}

EVENT_JSON="$(cat)"
echo "[$(date '+%H:%M:%S')] Received StackChan event: $EVENT_JSON" >> $(cd "$(dirname "$0")" && pwd)/logs/hook.log

# Example: on head tap, make StackChan flash cyan and greet you:
if echo "$EVENT_JSON" | grep -q '"subtype": "tap"'; then
  curl -s -X POST http://127.0.0.1:8768/api/led -H 'Content-Type: application/json' -d '{"r":0,"g":180,"b":255}' >/dev/null || true
fi
