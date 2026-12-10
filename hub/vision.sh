#!/usr/bin/env bash
# Control ROG Eye (GC21) x StackChan vision tracking, arrival greeting, and 1080p photo.
# Usage:
#   ./vision.sh start [--flip-yaw] [--no-greet] [--greet-now]
#   ./vision.sh stop
#   ./vision.sh status
#   ./vision.sh health
#   ./vision.sh calibrate
#   ./vision.sh test-sedentary | test-posture
#   ./vision.sh music-start [neon|cyber|vu|warm]
#   ./vision.sh music-stop | music-status
#   ./vision.sh photo [output.jpg]
#   ./vision.sh greet [custom text]
set -euo pipefail

BASE="http://127.0.0.1:8768"
CMD="${1:-status}"
shift || true

case "$CMD" in
  start)
    FLIP_YAW="false"
    GREET="true"
    GREET_ON_START="false"
    for arg in "$@"; do
      case "$arg" in
        --flip-yaw) FLIP_YAW="true" ;;
        --no-greet) GREET="false" ;;
        --greet-now) GREET_ON_START="true" ;;
      esac
    done
    curl -sS -X POST "$BASE/api/vision/start" \
      -H "Content-Type: application/json" \
      -d "{\"flip_yaw\":$FLIP_YAW,\"greet\":$GREET,\"greet_on_start\":$GREET_ON_START}" | python3 -m json.tool
    ;;
  stop)
    curl -sS -X POST "$BASE/api/vision/stop" \
      -H "Content-Type: application/json" \
      -d '{"recenter":true}' | python3 -m json.tool
    ;;
  status)
    curl -sS "$BASE/api/vision/status" | python3 -m json.tool
    ;;
  health)
    curl -sS "$BASE/api/vision/status" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(json.dumps({"running":d.get("running"),"faces":d.get("faces"),"health":d.get("health")}, indent=2, ensure_ascii=False))'
    ;;
  calibrate)
    curl -sS -X POST "$BASE/api/vision/health/calibrate" \
      -H "Content-Type: application/json" \
      -d '{}' | python3 -m json.tool
    ;;
  test-sedentary)
    curl -sS -X POST "$BASE/api/vision/health/test" \
      -H "Content-Type: application/json" \
      -d '{"kind":"sedentary"}' | python3 -m json.tool
    ;;
  test-posture)
    curl -sS -X POST "$BASE/api/vision/health/test" \
      -H "Content-Type: application/json" \
      -d '{"kind":"posture"}' | python3 -m json.tool
    ;;
  music-start)
    MODE="${1:-neon}"
    curl -sS -X POST "$BASE/api/music/start" \
      -H "Content-Type: application/json" \
      -d "{\"mode\":\"$MODE\"}" | python3 -m json.tool
    ;;
  music-stop)
    curl -sS -X POST "$BASE/api/music/stop" \
      -H "Content-Type: application/json" \
      -d '{}' | python3 -m json.tool
    ;;
  music-status)
    curl -sS "$BASE/api/music/status" | python3 -m json.tool
    ;;
  photo)
    OUT="${1:-$(cd "$(dirname "$0")" && pwd)/logs/rog_latest.jpg}"
    curl -sS -X POST "$BASE/api/vision/photo" \
      -H "Content-Type: application/json" \
      -d "{\"path\":\"$OUT\"}" | python3 -m json.tool
    ;;
  greet)
    TEXT="${*:-}"
    if [ -n "$TEXT" ]; then
      $(cd "$(dirname "$0")" && pwd)/.venv/bin/python -c 'import json, sys, urllib.request; req=urllib.request.Request("http://127.0.0.1:8768/api/vision/greet", data=json.dumps({"text": sys.argv[1]}).encode(), headers={"Content-Type":"application/json"}, method="POST"); print(urllib.request.urlopen(req, timeout=20).read().decode())' "$TEXT"
    else
      curl -sS -X POST "$BASE/api/vision/greet" \
        -H "Content-Type: application/json" \
        -d '{}' | python3 -m json.tool
    fi
    ;;
  *)
    echo "Usage: $0 {start [--flip-yaw] [--no-greet] [--greet-now] | stop | status | photo [path] | greet [text]}"
    exit 1
    ;;
esac
