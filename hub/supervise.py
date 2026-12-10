"""Foreground supervisor for launchd (com.stackchan.hub)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

HUB_DIR = Path(str(Path(__file__).resolve().parent))
VENV_BIN = HUB_DIR / ".venv" / "bin"
LOG_DIR = HUB_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)


def main() -> None:
    env = os.environ.copy()
    env["PATH"] = f"{VENV_BIN}:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    env["DYLD_FALLBACK_LIBRARY_PATH"] = f"/opt/homebrew/lib:{env.get('DYLD_FALLBACK_LIBRARY_PATH', '')}".rstrip(":")
    env["HF_HUB_OFFLINE"] = "1"

    specs = [
        ("macos_tts", [str(VENV_BIN / "python"), str(HUB_DIR / "macos_tts_fallback.py")]),
        ("daemon", [str(VENV_BIN / "python"), str(HUB_DIR / "run_gateway.py")]),
        ("rest_bridge", [str(VENV_BIN / "python"), str(HUB_DIR / "rest_bridge.py")]),
    ]

    procs: list[tuple[str, subprocess.Popen, object]] = []
    stopping = False

    def handle_stop(signum, frame):
        nonlocal stopping
        stopping = True
        for _, p, _ in procs:
            try:
                p.terminate()
            except Exception:
                pass

    signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGINT, handle_stop)

    try:
        for name, cmd in specs:
            logf = open(LOG_DIR / f"{name}.log", "ab", buffering=0)
            p = subprocess.Popen(cmd, cwd=str(HUB_DIR), env=env, stdout=logf, stderr=subprocess.STDOUT)
            procs.append((name, p, logf))

        while not stopping:
            for name, p, _ in procs:
                rc = p.poll()
                if rc is not None:
                    stopping = True
                    break
            time.sleep(0.5)
    finally:
        for _, p, _ in procs:
            if p.poll() is None:
                try:
                    p.terminate()
                except Exception:
                    pass
        deadline = time.time() + 5.0
        for _, p, logf in procs:
            rem = max(0.1, deadline - time.time())
            try:
                p.wait(timeout=rem)
            except subprocess.TimeoutExpired:
                p.kill()
            try:
                logf.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
