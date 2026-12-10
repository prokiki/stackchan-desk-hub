#!/usr/bin/env bash
# Switch StackChan audio output routing (hybrid / homepod / builtin).
# Usage:
#   stackchan-audio status
#   stackchan-audio <hybrid|homepod|builtin|混合|客厅音箱|自带喇叭>
set -euo pipefail

ARG="${1:-status}"

$(cd "$(dirname "$0")" && pwd)/.venv/bin/python - "$ARG" << 'EOF'
import json, sys, urllib.request, urllib.error

arg = sys.argv[1].strip()
base = "http://127.0.0.1:8768"

if arg.lower() in ("status", "get", ""):
    with urllib.request.urlopen(f"{base}/api/audio_output", timeout=10) as resp:
        print(resp.read().decode("utf-8"))
else:
    req = urllib.request.Request(
        f"{base}/api/audio_output",
        data=json.dumps({"output": arg}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            print(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(e.read().decode("utf-8"), file=sys.stderr)
        sys.exit(1)
EOF
