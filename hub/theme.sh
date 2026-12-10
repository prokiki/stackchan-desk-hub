#!/usr/bin/env bash
# Switch StackChan avatar style pack on the fly.
# Usage:
#   stackchan-theme list
#   stackchan-theme <neon|cat|cyber|pixel|cream|小猫|赛博|像素|奶油|霓虹>
set -euo pipefail

ARG="${1:-list}"

$(cd "$(dirname "$0")" && pwd)/.venv/bin/python - "$ARG" << 'EOF'
import json, sys, urllib.request, urllib.error

arg = sys.argv[1].strip()
base = "http://127.0.0.1:8768"

if arg in ("list", "-l", "--list", ""):
    with urllib.request.urlopen(f"{base}/api/themes", timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    for t in data.get("themes", []):
        mark = "*" if t.get("active") else " "
        print(f" {mark} {t['id']:6s}  {t['name']}")
else:
    req = urllib.request.Request(
        f"{base}/api/theme",
        data=json.dumps({"theme": arg}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=75) as resp:
            print(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(e.read().decode("utf-8"), file=sys.stderr)
        sys.exit(1)
EOF
