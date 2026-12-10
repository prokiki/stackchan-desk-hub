#!/usr/bin/env bash
set -euo pipefail

HUB_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_BIN="$HUB_DIR/.venv/bin"
LOG_DIR="$HUB_DIR/logs"
mkdir -p "$LOG_DIR"

export PATH="$VENV_BIN:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export DYLD_FALLBACK_LIBRARY_PATH="/opt/homebrew/lib:${DYLD_FALLBACK_LIBRARY_PATH:-}"

cd "$HUB_DIR"

# Stop stale instances if any
"$HUB_DIR/stop.sh" >/dev/null 2>&1 || true

# 1. Start offline macOS 'say' VOICEVOX-compatible fallback TTS on 127.0.0.1:50021
nohup "$VENV_BIN/python" "$HUB_DIR/macos_tts_fallback.py" \
  >> "$LOG_DIR/macos_tts.log" 2>&1 &
echo $! > "$LOG_DIR/macos_tts.pid"

# 2. Start shared stackchan-mcp Streamable HTTP daemon with Wake VAD auto-stop
nohup "$VENV_BIN/python" "$HUB_DIR/run_gateway.py" \
  >> "$LOG_DIR/daemon.log" 2>&1 &
echo $! > "$LOG_DIR/daemon.pid"

# 3. Start REST & Event WebSocket Bridge on 127.0.0.1:8768
nohup "$VENV_BIN/python" "$HUB_DIR/rest_bridge.py" \
  >> "$LOG_DIR/rest_bridge.log" 2>&1 &
echo $! > "$LOG_DIR/rest_bridge.pid"

sleep 2
echo "StackChan Hub started:"
echo "  MCP Streamable HTTP : http://127.0.0.1:8767/mcp"
echo "  REST & Events Bridge: http://127.0.0.1:8768"
echo "  ESP32 WebSocket     : ws://192.168.1.100:8765 (mDNS _stackchan-mcp._tcp.local.)"
echo "  Logs                : $LOG_DIR"
