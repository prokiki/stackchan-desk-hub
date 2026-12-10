"""Voice & physical interaction bridge between StackChan and Hermes.

Supports continuous multi-turn hands-free conversation for both entry modes:
  1. Touch event (JSON on argv[1] or stdin):
     - tap    -> light blue, listen 6s via MCP, chat continuously with Hermes `stackchan-voice`
     - stroke -> warm pink glow + playful head wiggle
  2. Hands-free wake-word audio (`--audio-file /path/to/capture.ogg`):
     - Transcribe Ogg/Opus locally via faster-whisper (with VAD filter)
     - Strip wake prefixes (你好小智 / hi小智 / 嗨小智 / 小智)
     - If user only called the wake word, reply "在呢！有什么事呀？" and listen 6s
     - After every Hermes reply, automatically re-open a 6s blue-light follow-up window
       so the user can keep talking without repeating the wake word.
     - Automatically exits to idle on 6s silence, goodbye phrase, or MAX_TURNS cap.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

HUB_DIR = Path(str(Path(__file__).resolve().parent))
LOG_PATH = HUB_DIR / "logs" / "hermes_voice.log"
LOCK_PATH = Path("/tmp/stackchan_hermes_voice.lock")
BRIDGE_BASE = "http://127.0.0.1:8768"
HERMES_BIN = "~/.local/bin/hermes"
SESSION_NAME = "stackchan-voice"

FOLLOWUP_LISTEN_MS = int(os.getenv("STACKCHAN_FOLLOWUP_LISTEN_MS", "6000"))
MAX_CONTINUOUS_TURNS = int(os.getenv("STACKCHAN_MAX_TURNS", "12"))

WAKE_PREFIX_RE = re.compile(
    r"^\s*(?:(?:你好|您好|嗨|哈喽|喂|嘿|hi|hey)[\s,，。！!]*小智|小智)[\s,，。！!、:：]*",
    re.IGNORECASE,
)

END_PHRASE_RE = re.compile(
    r"^\s*(?:好了|没事了|没什么事了|没问题了|不用了|先这样|就这样|结束对话|退出对话|"
    r"拜拜|再见|晚安|退下吧?|歇着吧?|可以了|谢谢啦?|多谢|bye|goodbye|stop|done)"
    r"[\s,，。！!、~～]*$",
    re.IGNORECASE,
)

# Common Whisper hallucinations on pure silence / room noise
NOISE_PHRASES = {
    "", "对", "嗯", "啊", "哦", "呃", "好", "哈", "嘿", "是", "不",
    "谢谢观看", "感谢观看", "请订阅", "请不吝点赞", "字幕由", "字幕提供", "谢谢大家",
    "优优独播剧场", "明镜与点点", "yoyo",
    "you", "thank you", "thanks for watching", ".", "...", "。",
}

LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    filename=str(LOG_PATH),
    level=logging.INFO,
    format="%(asctime)s [hermes-voice] %(levelname)s %(message)s",
)
log = logging.getLogger("hermes_voice")


def api_post(path: str, payload: dict[str, Any] | None = None, timeout: float = 45.0) -> dict[str, Any]:
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        f"{BRIDGE_BASE}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def clean_for_tts(text: str) -> str:
    lines = []
    for line in text.splitlines():
        if re.match(r"^\s*(session_id|Session|Resuming|Resume with)[\s:]", line, re.I):
            continue
        lines.append(line)
    out = "\n".join(lines).strip()
    out = re.sub(r"```[\s\S]*?```", " ", out)
    out = re.sub(r"`([^`]+)`", r"\1", out)
    out = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", out)
    out = re.sub(r"[*_#~>|]+", "", out)
    out = re.sub(r"\s+", " ", out).strip()
    if len(out) > 280:
        out = out[:280].rstrip("，。！？,.!? ") + "。"
    return out


def strip_wake_prefix(text: str) -> tuple[str, bool]:
    stripped = WAKE_PREFIX_RE.sub("", text.strip()).strip()
    had_wake = stripped != text.strip()
    return stripped, had_wake


def is_end_phrase(text: str) -> bool:
    return bool(END_PHRASE_RE.match(text.strip()))


def is_noise(text: str) -> bool:
    t = re.sub(r"[\s\.,!?，。！？、~…\"'「」]+", "", text).lower()
    if len(t) <= 1:
        return True
    if t in NOISE_PHRASES or text.strip().lower() in NOISE_PHRASES:
        return True
    for bad in ("谢谢观看", "感谢观看", "请不吝点赞", "字幕由", "优优独播"):
        if bad in t:
            return True
    return False


def transcribe_ogg(ogg_path: Path) -> str:
    from faster_whisper import WhisperModel

    model_name = os.getenv("STACKCHAN_FASTER_WHISPER_MODEL", "base")
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(
        str(ogg_path),
        language=os.getenv("STACKCHAN_LISTEN_LANGUAGE", "zh"),
        vad_filter=True,
        beam_size=3,
    )
    return "".join(seg.text for seg in segments).strip()


def ask_hermes(user_text: str) -> str:
    prompt = (
        "[来自桌面机器人 StackChan 的连续实时语音对话]\n"
        f"用户说：{user_text}\n\n"
        "请用简洁自然的中文口语直接回复（通常 1~3 句话，不要输出 Markdown 格式）。"
        "系统会自动把你的文字回复通过 StackChan 朗读出来，所以请不要重复调用 say 工具；"
        "但如果用户让你看桌面/转头/变灯等，可以直接调用 stackchan 的 take_photo、move_head、set_all_leds 等工具。"
    )
    env = os.environ.copy()
    env["PATH"] = "~/.local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    cmd = [
        HERMES_BIN, "chat",
        "-Q",
        "--continue", SESSION_NAME,
        "--create-if-missing",
        "-q", prompt,
    ]
    log.info("Calling Hermes for text=%r", user_text)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=env)
    if proc.returncode != 0:
        log.error("Hermes failed rc=%s stderr=%s", proc.returncode, proc.stderr[:500])
        return "抱歉，大脑刚才开小差了，你再说一遍试试。"
    reply = clean_for_tts(proc.stdout)
    log.info("Hermes reply=%r", reply)
    return reply or "嗯，我收到啦。"


def set_face(face: str) -> None:
    try:
        api_post("/api/avatar", {"face": face}, timeout=5)
    except Exception:
        pass


def listen_once(duration_ms: int = FOLLOWUP_LISTEN_MS) -> str:
    set_face("idle")
    api_post("/api/led", {"r": 0, "g": 140, "b": 255}, timeout=5)
    res = api_post("/api/listen", {"duration_ms": duration_ms, "language": "zh"}, timeout=30)
    for item in res.get("content", []):
        if item.get("type") == "json" and isinstance(item.get("data"), dict):
            return str(item["data"].get("text", "")).strip()
    return ""


def speak_text(text: str) -> None:
    set_face("happy")
    api_post("/api/led", {"r": 40, "g": 220, "b": 160}, timeout=5)
    api_post("/api/say", {"text": text, "voice": "edge-tts"}, timeout=45)


def run_continuous_conversation(first_utterance: str) -> None:
    """Keep conversing turn-by-turn until user goes quiet or says goodbye."""
    utterance = first_utterance
    for turn in range(1, MAX_CONTINUOUS_TURNS + 1):
        if is_end_phrase(utterance):
            log.info("Turn %d: goodbye phrase %r -> exiting conversation", turn, utterance)
            speak_text("好的，有事再叫我！")
            break

        log.info("Turn %d/%d user=%r", turn, MAX_CONTINUOUS_TURNS, utterance)
        set_face("thinking")
        api_post("/api/led", {"r": 140, "g": 70, "b": 255}, timeout=5)
        reply = ask_hermes(utterance)
        speak_text(reply)

        if turn >= MAX_CONTINUOUS_TURNS:
            log.info("Reached MAX_CONTINUOUS_TURNS (%d), ending session", MAX_CONTINUOUS_TURNS)
            break

        # Short anti-echo gap, then open follow-up listening window
        time.sleep(0.35)
        raw_next = listen_once(FOLLOWUP_LISTEN_MS)
        next_text, _ = strip_wake_prefix(raw_next)
        log.info("Turn %d follow-up raw=%r clean=%r", turn, raw_next, next_text)

        if is_end_phrase(next_text):
            log.info("Follow-up goodbye phrase %r -> exiting", next_text)
            speak_text("好的，有事随时叫我！")
            break

        if is_noise(next_text):
            log.info("Follow-up silent/noise (%r) -> returning to idle", raw_next)
            break

        utterance = next_text

    set_face("idle")
    api_post("/api/led", {"clear": True}, timeout=5)


def handle_tap() -> None:
    log.info("Handling head TAP -> starting continuous voice loop...")
    try:
        api_post("/api/move", {"yaw": 0, "pitch": 25, "speed": "mid"}, timeout=5)
        raw_heard = listen_once(FOLLOWUP_LISTEN_MS)
        heard, _ = strip_wake_prefix(raw_heard)
        log.info("Tap heard raw=%r clean=%r", raw_heard, heard)

        if is_noise(heard):
            log.info("Ignored likely silence/noise: %r", raw_heard)
            api_post("/api/led", {"r": 120, "g": 80, "b": 0}, timeout=5)
            time.sleep(0.5)
            api_post("/api/led", {"clear": True}, timeout=5)
            return

        run_continuous_conversation(heard)
    except Exception as exc:
        log.exception("handle_tap error: %s", exc)
        _flash_error()


def handle_wake_audio(audio_path: Path) -> None:
    log.info(
        "Handling hands-free WAKE audio: %s (%d bytes)",
        audio_path,
        audio_path.stat().st_size if audio_path.exists() else 0,
    )
    try:
        raw_heard = transcribe_ogg(audio_path)
        heard, had_wake = strip_wake_prefix(raw_heard)
        log.info("Wake heard raw=%r clean=%r had_wake=%s", raw_heard, heard, had_wake)

        # If user only said the wake word ("你好小智") and waited for acknowledgment
        if is_noise(heard) and had_wake:
            speak_text("在呢！有什么事呀？")
            time.sleep(0.3)
            follow_raw = listen_once(FOLLOWUP_LISTEN_MS)
            heard, _ = strip_wake_prefix(follow_raw)
            log.info("Post-ack heard raw=%r clean=%r", follow_raw, heard)

        if is_noise(heard):
            log.info("Wake capture had no usable speech; returning to idle.")
            api_post("/api/led", {"clear": True}, timeout=5)
            return

        run_continuous_conversation(heard)
    except Exception as exc:
        log.exception("handle_wake_audio error: %s", exc)
        _flash_error()
    finally:
        try:
            audio_path.unlink(missing_ok=True)
        except Exception:
            pass


def handle_stroke() -> None:
    log.info("Handling head STROKE -> happy wiggle!")
    try:
        set_face("embarrassed")
        api_post("/api/led", {"r": 255, "g": 120, "b": 180}, timeout=5)
        api_post("/api/move", {"yaw": 18, "pitch": 28, "speed": "mid"}, timeout=5)
        time.sleep(0.6)
        api_post("/api/move", {"yaw": -18, "pitch": 28, "speed": "mid"}, timeout=5)
        time.sleep(0.6)
        api_post("/api/move", {"yaw": 0, "pitch": 22, "speed": "mid"}, timeout=5)
        time.sleep(0.8)
        set_face("idle")
        api_post("/api/led", {"clear": True}, timeout=5)
    except Exception as exc:
        log.exception("handle_stroke error: %s", exc)


def _flash_error() -> None:
    try:
        api_post("/api/led", {"r": 255, "g": 40, "b": 40}, timeout=5)
        time.sleep(0.6)
        api_post("/api/led", {"clear": True}, timeout=5)
    except Exception:
        pass


def main() -> None:
    lock_file = open(LOCK_PATH, "w")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.info("Voice handler busy, ignoring concurrent trigger")
        return

    try:
        if len(sys.argv) >= 3 and sys.argv[1] == "--audio-file":
            handle_wake_audio(Path(sys.argv[2]))
            return

        raw = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()
        try:
            ev = json.loads(raw)
        except Exception:
            log.warning("Invalid event JSON: %r", raw)
            return

        if ev.get("event_type") != "touch":
            return

        subtype = ev.get("subtype")
        if subtype == "tap":
            handle_tap()
        elif subtype == "stroke":
            handle_stroke()
    finally:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        lock_file.close()


if __name__ == "__main__":
    main()
