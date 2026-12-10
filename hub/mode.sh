#!/usr/bin/env bash
# Switch StackChan voice mode (normal Chinese / Grade-4 American English buddy).
# Usage:
#   stackchan-mode status
#   stackchan-mode english [--announce]
#   stackchan-mode normal  [--announce]
set -euo pipefail

ARG="${1:-status}"
ANNOUNCE="false"
if [[ "${2:-}" == "--announce" ]]; then
  ANNOUNCE="true"
fi

$(cd "$(dirname "$0")" && pwd)/.venv/bin/python - "$ARG" "$ANNOUNCE" << 'EOF'
import json, sys, urllib.request

arg, announce_s = sys.argv[1].strip().lower(), sys.argv[2]
base = "http://127.0.0.1:8768"

if arg in ("status", "get", ""):
    with urllib.request.urlopen(f"{base}/api/mode", timeout=10) as resp:
        print(resp.read().decode("utf-8"))
else:
    req = urllib.request.Request(
        f"{base}/api/mode",
        data=json.dumps({"mode": arg, "announce": announce_s == "true"}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        print(resp.read().decode("utf-8"))
EOF
