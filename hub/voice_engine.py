"""In-process, low-latency voice conversation engine for StackChan + Hermes.

Key optimizations over cold subprocess scripts:
  - Keeps `WhisperModel` pre-loaded in memory (`local_files_only=True`, zero HF network checks)
  - Uses gateway-side 60 ms RMS VAD auto-stop (`/vad_listen`) for head-tap AND continuous
    follow-up turns (stops ~1.0 s after speech finishes instead of waiting out a fixed 6 s timer)
  - Skips Whisper completely when VAD reports zero speech (`X-Speech-Detected: 0`)
  - Drives real 5-shape lip-sync animations (`set_mouth_sequence`) + expressive 90-frame faces
    (`idle` / `thinking` / `happy` / `embarrassed`) while speaking
  - Splits multi-sentence replies naturally so speech starts faster and sounds crisp
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from homepod_audio import (
    HomePodStreamer,
    get_audio_output_info,
    get_audio_output_mode,
    set_audio_output_mode,
)

logger = logging.getLogger("voice_engine")

HERMES_BIN = "~/.local/bin/hermes"
HERMES_API_URL = os.getenv("HERMES_API_URL", "").strip()
HERMES_API_KEY = os.getenv("HERMES_API_KEY", "").strip()
HERMES_API_MODEL = os.getenv("HERMES_API_MODEL", "hermes-agent").strip()
SESSION_NAME = "stackchan-voice"
SESSION_ID_FILE = Path(__file__).resolve().parent / ("logs/hermes_session_id.txt")
ENGLISH_SESSION_NAME = "stackchan-english"
ENGLISH_SESSION_ID_FILE = Path(__file__).resolve().parent / ("logs/hermes_english_session_id.txt")
ENGLISH_LOG_FILE = Path(__file__).resolve().parent / ("logs/english_practice.md")
ENGLISH_VOICE = os.getenv("STACKCHAN_ENGLISH_VOICE", "en-US-EmmaMultilingualNeural").strip()
ENGLISH_RATE = os.getenv("STACKCHAN_ENGLISH_RATE", "-12%").strip()
ENGLISH_IDLE_TIMEOUT_S = float(os.getenv("STACKCHAN_ENGLISH_TIMEOUT_S", "1800"))
ENGLISH_FOLLOWUP_SILENCE_MS = int(os.getenv("STACKCHAN_ENGLISH_FOLLOWUP_MS", "7500"))
ENGLISH_TRAILING_SILENCE_MS = int(os.getenv("STACKCHAN_ENGLISH_TRAILING_MS", "2100"))
ENGLISH_LONG_TRAILING_SILENCE_MS = int(os.getenv("STACKCHAN_ENGLISH_LONG_TRAILING_MS", "2600"))
VAD_LISTEN_URL = f"http://127.0.0.1:{os.getenv('CAPTURE_PORT', '8766')}/vad_listen"
RESET_AUDIO_URL = f"http://127.0.0.1:{os.getenv('CAPTURE_PORT', '8766')}/internal/reset_audio_session"
STREAM_SAY_URL = f"http://127.0.0.1:{os.getenv('CAPTURE_PORT', '8766')}/internal/stream_say"
MAX_CONTINUOUS_TURNS = int(os.getenv("STACKCHAN_MAX_TURNS", "12"))
FOLLOWUP_INITIAL_SILENCE_MS = int(os.getenv("STACKCHAN_FOLLOWUP_SILENCE_MS", "5700"))
TRAILING_SILENCE_MS = int(os.getenv("STACKCHAN_TRAILING_SILENCE_MS", "1620"))
LONG_TRAILING_SILENCE_MS = int(os.getenv("STACKCHAN_LONG_TRAILING_SILENCE_MS", "2340"))
TTS_ENGINE = os.getenv("STACKCHAN_TTS_ENGINE", "edge-tts")
WHISPER_INITIAL_PROMPT = None

ENGLISH_ENTER_RE = re.compile(
    r"(?:进入|打开|开启|切换到?|开始).{0,4}(?:英语|英文)|(?:英语|英文)(?:陪练|模式|对话|老师|时间)|"
    r"(?:练|练习|学|说|聊)(?:一下|一会儿)?(?:英语|英文)|english\s*mode|practice\s*english|speak\s*english",
    re.IGNORECASE,
)
ENGLISH_EXIT_RE = re.compile(
    r"(?:退出|关闭|结束|停止).{0,4}(?:英语|英文)|(?:切回|回到|换成|换回|说|用).{0,3}中文|"
    r"中文模式|不练英语|exit\s*english|stop\s*english|chinese\s*mode",
    re.IGNORECASE,
)
ENGLISH_PURE_ENTER_RE = re.compile(
    r"^\s*(?:帮我|请你?|我想|我要|咱们|我们)?(?:进入|打开|开启|切换到?|开始|来)?(?:英语|英文)(?:陪练|模式|对话|老师|时间)?(?:吧|呀|哦|啊)?[\s,，。！!]*$|"
    r"^\s*(?:我想|我要|来|陪我)?(?:练|练习|学|说|聊)(?:一下|一会儿)?(?:英语|英文)(?:吧|呀|哦|啊)?[\s,，。！!]*$|"
    r"^\s*(?:english\s*mode|practice\s*english|speak\s*english)[\s,.!?]*$",
    re.IGNORECASE,
)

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

NOISE_PHRASES = {
    "", "对", "嗯", "啊", "哦", "呃", "好", "哈", "嘿", "是", "不",
    "谢谢观看", "感谢观看", "请订阅", "请不吝点赞", "字幕由", "字幕提供", "谢谢大家",
    "优优独播剧场", "明镜与点点", "yoyo",
    "you", "thank you", "thanks for watching", ".", "...", "。",
}


def strip_wake_prefix(text: str) -> tuple[str, bool]:
    stripped = WAKE_PREFIX_RE.sub("", text.strip()).strip()
    return stripped, stripped != text.strip()


def is_end_phrase(text: str) -> bool:
    return bool(END_PHRASE_RE.match(text.strip()))


def is_noise(text: str, *, english_mode: bool = False) -> bool:
    t = re.sub(r"[\s\.,!?，。！？、~…\"'「」]+", "", text).lower()
    if len(t) <= 1:
        return True
    if english_mode and t in ("you", "thankyou"):
        return False
    if t in NOISE_PHRASES or text.strip().lower() in NOISE_PHRASES:
        return True
    for bad in ("谢谢观看", "感谢观看", "请不吝点赞", "字幕由", "优优独播", "thanksforwatching"):
        if bad in t:
            return True
    return False


def clean_for_tts(text: str, max_chars: int = 280) -> str:
    lines = []
    for line in text.splitlines():
        if re.match(r"^\s*(session_id|Session|Resuming|Resume with)[\s:]", line, re.I):
            continue
        lines.append(line)
    out = "\n".join(lines).strip()
    out = re.sub(r"```[\s\S]*?```", " ", out)
    out = re.sub(r"`([^`]+)`", r"\1", out)
    out = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", out)
    out = re.sub(r"https?://\S+", "", out)
    out = re.sub(r"[（(]\s*[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(?:/[^\s)）]*)?\s*[)）]", "", out)
    out = re.sub(r"[*_#~>|]+", "", out)
    # Preserve newline paragraph breaks so stream_say inserts natural section pauses
    out = re.sub(r"[ \t]+", " ", out)
    out = re.sub(r" *\n+ *", "\n", out).strip()
    if len(out) > max_chars:
        out = out[:max_chars].rstrip("，。！？,.!? \n") + "。"
    return out


NEGATIVE_MOOD_RE = re.compile(
    r"(抱歉|对不起|不好意思|不能|不行|没听清|没看清|没办法|无法|失败|出错|超时|暂时没有|找不到|遗憾)",
    re.IGNORECASE,
)
SURPRISED_MOOD_RE = re.compile(
    r"(哇|居然|竟然|没想到|哎呀|注意|小心|警告|雷雨|暴雨|大风|太棒了|厉害)",
    re.IGNORECASE,
)


def classify_reply_mood(text: str) -> str:
    """Pick an expressive face + head gesture matching Hermes's reply tone."""
    if NEGATIVE_MOOD_RE.search(text):
        return "shake"
    if SURPRISED_MOOD_RE.search(text):
        return "surprised"
    return "nod"


def build_lipsync_steps(text: str, lead_in_ms: int = 450) -> list[dict[str, Any]]:
    """Build natural mouth animation steps matching Chinese/English syllable pacing."""
    steps: list[dict[str, Any]] = []
    if lead_in_ms >= 10:
        steps.append({"shape": "closed", "duration_ms": lead_in_ms})
    vowel_cycle = ("half", "open", "e", "half", "u", "open")
    idx = 0
    for ch in text:
        if ch in "，,、；;：:":
            steps.append({"shape": "closed", "duration_ms": 180})
        elif ch in "。！？!?.…":
            steps.append({"shape": "closed", "duration_ms": 260})
        elif ch.isspace():
            continue
        else:
            shape = vowel_cycle[idx % len(vowel_cycle)]
            idx += 1
            dur = 175 if ord(ch) > 127 else 95
            steps.append({"shape": shape, "duration_ms": dur})
        if len(steps) >= 240:
            break
    steps.append({"shape": "closed", "duration_ms": 80})
    return steps


class VoiceEngine:
    def __init__(
        self,
        call_tool: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]],
        on_before_ws_reset: Callable[[], None] | None = None,
    ) -> None:
        self._call_tool = call_tool
        self._on_before_ws_reset = on_before_ws_reset
        self._whisper_model: Any = None
        self._whisper_lock = asyncio.Lock()
        self._convo_lock = asyncio.Lock()
        self._think_side = 1
        self._http = httpx.AsyncClient(timeout=60.0)
        self._homepod = HomePodStreamer()
        self._last_notify: tuple[str, float] = ("", 0.0)
        self._mode: str = "normal"
        self._mode_touched_at: float = 0.0
        self._hermes_session_id: str = ""
        self._english_session_id: str = ""
        try:
            if SESSION_ID_FILE.is_file():
                self._hermes_session_id = SESSION_ID_FILE.read_text(encoding="utf-8").strip()
        except Exception:
            pass
        try:
            if ENGLISH_SESSION_ID_FILE.is_file():
                self._english_session_id = ENGLISH_SESSION_ID_FILE.read_text(encoding="utf-8").strip()
        except Exception:
            pass

    @property
    def is_english_mode(self) -> bool:
        if self._mode != "english":
            return False
        if self._mode_touched_at and (time.monotonic() - self._mode_touched_at) > ENGLISH_IDLE_TIMEOUT_S:
            logger.info("English mode auto-reverted to normal after %.0fs idle", ENGLISH_IDLE_TIMEOUT_S)
            self._mode = "normal"
            return False
        return True

    def set_mode(self, mode: str) -> dict[str, Any]:
        norm = "english" if mode.strip().lower() in ("english", "en", "英语", "英文", "陪练") else "normal"
        self._mode = norm
        self._mode_touched_at = time.monotonic()
        logger.info("Voice mode switched -> %s", norm)
        return self.get_mode_info()

    def get_mode_info(self) -> dict[str, Any]:
        is_en = self.is_english_mode
        return {
            "mode": "english" if is_en else "normal",
            "label": "小学四年级美式英语陪练" if is_en else "日常中文对话",
            "voice": ENGLISH_VOICE if is_en else os.getenv("STACKCHAN_EDGE_TTS_DEFAULT_VOICE", "zh-CN-XiaoxiaoNeural"),
            "rate": ENGLISH_RATE if is_en else "+0%",
        }

    def _log_english_turn(self, child_text: str, buddy_reply: str) -> None:
        try:
            ENGLISH_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            today = datetime.now().strftime("%Y-%m-%d")
            now_hm = datetime.now().strftime("%H:%M")
            header = f"## {today}\n"
            existing = ENGLISH_LOG_FILE.read_text(encoding="utf-8") if ENGLISH_LOG_FILE.is_file() else "# 小朋友英语陪练记录（小学四年级 · 美式）\n\n"
            with ENGLISH_LOG_FILE.open("a", encoding="utf-8") as f:
                if not ENGLISH_LOG_FILE.exists() or len(existing.strip()) == 0:
                    f.write("# 小朋友英语陪练记录（小学四年级 · 美式）\n\n")
                if header not in existing:
                    f.write(f"\n{header}")
                f.write(f"- `{now_hm}` **小朋友**: {child_text}\n  - **StackChan**: {buddy_reply}\n")
        except Exception as exc:
            logger.debug("Failed to write english practice log: %s", exc)

    async def _rearm_wake_word(self) -> None:
        """Reset ESP32 audio_channel_open_=false via clean WS cycle so wake word works with screen ON."""
        try:
            if self._on_before_ws_reset:
                self._on_before_ws_reset()
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(RESET_AUDIO_URL)
        except Exception as exc:
            logger.debug("rearm_wake_word failed: %s", exc)

    async def warmup(self) -> None:
        """Pre-load faster-whisper into RAM once at bridge startup (local files only)."""
        t0 = time.monotonic()
        try:
            await self._ensure_whisper()
            logger.info("Whisper model pre-loaded in %.2fs (offline local cache)", time.monotonic() - t0)
        except Exception as exc:
            logger.warning("Whisper warmup failed (will retry on first use): %s", exc)

    async def _ensure_whisper(self) -> Any:
        if self._whisper_model is not None:
            return self._whisper_model
        async with self._whisper_lock:
            if self._whisper_model is not None:
                return self._whisper_model
            model_name = os.getenv("STACKCHAN_FASTER_WHISPER_MODEL", "small")

            def _load() -> Any:
                from faster_whisper import WhisperModel
                try:
                    return WhisperModel(model_name, device="cpu", compute_type="int8", local_files_only=True)
                except Exception:
                    return WhisperModel(model_name, device="cpu", compute_type="int8")

            self._whisper_model = await asyncio.to_thread(_load)
            return self._whisper_model

    async def transcribe_ogg_bytes(self, ogg_bytes: bytes) -> tuple[str, int]:
        if not ogg_bytes:
            return "", 0
        model = await self._ensure_whisper()
        # Auto-detect English + Chinese in English buddy mode; lock zh in normal mode
        lang: str | None = None if self.is_english_mode else os.getenv("STACKCHAN_LISTEN_LANGUAGE", "zh")
        t0 = time.monotonic()

        def _run() -> str:
            import numpy as np
            from faster_whisper.audio import decode_audio

            with tempfile.NamedTemporaryFile(suffix=".ogg", delete=True) as tmp:
                tmp.write(ogg_bytes)
                tmp.flush()
                audio = decode_audio(tmp.name, sampling_rate=16000)
                if audio.size == 0:
                    return ""
                # Strip DC & <110 Hz living-room low-frequency rumble before AGC
                audio = audio - float(np.mean(audio))
                if audio.size >= 256:
                    kernel = np.ones(128, dtype=np.float32) / 128.0
                    low_freq = np.convolve(audio, kernel, mode="same")
                    audio = (audio - low_freq).astype(np.float32)
                # Automatic Gain Control (up to +21 dB) so distant living-room voices transcribe clearly
                rms = float(np.sqrt(np.mean(audio * audio)))
                if 0.0015 < rms < 0.10:
                    gain = min(11.0, 0.12 / rms)
                    audio = np.clip(audio * gain, -0.98, 0.98).astype(np.float32)
                segments, _ = model.transcribe(
                    audio,
                    language=lang,
                    vad_filter=True,
                    condition_on_previous_text=False,
                    beam_size=2,
                )
                return "".join(seg.text for seg in segments).strip()

        text = await asyncio.to_thread(_run)
        stt_ms = int((time.monotonic() - t0) * 1000)
        return text, stt_ms

    async def transcribe_pcm16_bytes(self, pcm_bytes: bytes, sample_rate: int = 16000) -> tuple[str, int]:
        """Transcribe raw 16-bit signed LE mono PCM (streamed from M5StickC Plus PDM mic)."""
        if not pcm_bytes or len(pcm_bytes) < 3200:
            return "", 0
        model = await self._ensure_whisper()
        lang: str | None = None if self.is_english_mode else os.getenv("STACKCHAN_LISTEN_LANGUAGE", "zh")
        t0 = time.monotonic()

        def _run() -> str:
            import numpy as np

            even_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
            audio = np.frombuffer(pcm_bytes[:even_len], dtype=np.int16).astype(np.float32) / 32768.0
            if audio.size == 0:
                return ""
            # Strip DC offset & <110 Hz rumble (SPM1423 PDM mic often has noticeable DC bias!)
            audio = audio - float(np.mean(audio))
            if audio.size >= 256:
                kernel = np.ones(128, dtype=np.float32) / 128.0
                low_freq = np.convolve(audio, kernel, mode="same")
                audio = (audio - low_freq).astype(np.float32)
                # Gentle 3-tap low-pass suppresses 6-8 kHz PDM quantization hiss before AGC
                lp = np.array([0.25, 0.5, 0.25], dtype=np.float32)
                audio = np.convolve(audio, lp, mode="same").astype(np.float32)
            rms = float(np.sqrt(np.mean(audio * audio)))
            if 0.0015 < rms < 0.12:
                gain = min(9.0, 0.12 / rms)
                audio = np.clip(audio * gain, -0.95, 0.95).astype(np.float32)
            segments, _ = model.transcribe(
                audio,
                language=lang,
                vad_filter=True,
                condition_on_previous_text=False,
                beam_size=2,
            )
            return "".join(seg.text for seg in segments).strip()

        text = await asyncio.to_thread(_run)
        stt_ms = int((time.monotonic() - t0) * 1000)
        return text, stt_ms

    async def _set_face(self, face: str) -> None:
        try:
            await asyncio.wait_for(self._call_tool("set_avatar", {"face": face}), timeout=3.5)
        except Exception as exc:
            logger.debug("_set_face(%s) skipped: %s", face, exc)

    async def _set_led(self, r: int = 0, g: int = 0, b: int = 0, clear: bool = False) -> None:
        try:
            if clear:
                await asyncio.wait_for(self._call_tool("clear_leds", {}), timeout=3.5)
            else:
                await asyncio.wait_for(self._call_tool("set_all_leds", {"r": r, "g": g, "b": b}), timeout=3.5)
        except Exception as exc:
            logger.debug("_set_led skipped: %s", exc)

    async def _move(self, yaw: int, pitch: int, speed: str = "mid") -> None:
        try:
            await asyncio.wait_for(
                self._call_tool("move_head", {"yaw": yaw, "pitch": pitch, "speed": speed}),
                timeout=3.5,
            )
        except Exception as exc:
            logger.debug("_move skipped: %s", exc)

    async def vad_listen(
        self,
        initial_silence_ms: int | None = None,
        *,
        set_idle_face: bool = True,
        warmup_ignore_frames: int = 16,
    ) -> tuple[str, bool, dict[str, Any]]:
        """Capture audio via gateway VAD auto-stop and transcribe using in-memory Whisper."""
        is_en = self.is_english_mode
        init_ms = initial_silence_ms if initial_silence_ms is not None else (
            ENGLISH_FOLLOWUP_SILENCE_MS if is_en else FOLLOWUP_INITIAL_SILENCE_MS
        )
        trail_ms = ENGLISH_TRAILING_SILENCE_MS if is_en else TRAILING_SILENCE_MS
        long_trail_ms = ENGLISH_LONG_TRAILING_SILENCE_MS if is_en else LONG_TRAILING_SILENCE_MS

        if set_idle_face:
            await self._set_face("idle")
        await self._set_led(40, 235, 175) if is_en else await self._set_led(0, 140, 255)
        async with httpx.AsyncClient(timeout=40.0) as client:
            r = await client.post(
                VAD_LISTEN_URL,
                json={
                    "initial_silence_ms": init_ms,
                    "trailing_silence_ms": trail_ms,
                    "long_trailing_silence_ms": long_trail_ms,
                    "warmup_ignore_frames": warmup_ignore_frames,
                    "max_duration_ms": 30000,
                },
            )
        if r.status_code != 200:
            raise RuntimeError(f"vad_listen HTTP {r.status_code}: {r.text[:200]}")

        speech_detected = r.headers.get("X-Speech-Detected") == "1"
        meta = {
            "speech_detected": speech_detected,
            "frames": int(r.headers.get("X-Frame-Count", "0")),
            "audio_ms": int(r.headers.get("X-Duration-Ms", "0")),
            "elapsed_ms": int(r.headers.get("X-Elapsed-Ms", "0")),
            "peak_rms": r.headers.get("X-Peak-Rms", "0"),
            "stop_reason": r.headers.get("X-Stop-Reason", ""),
        }
        if not speech_detected or not r.content:
            logger.info("vad_listen: no speech (%s) -> skipped Whisper (0ms)", meta)
            return "", False, meta

        text, stt_ms = await self.transcribe_ogg_bytes(r.content)
        meta["stt_ms"] = stt_ms
        logger.info("vad_listen: text=%r stt_ms=%d meta=%s", text, stt_ms, meta)
        return text, True, meta

    async def perform_gesture(self, gesture: str) -> None:
        """Execute a gentle, gear-safe expressive head gesture."""
        if gesture == "think":
            self._think_side *= -1
            yaw = 14 * self._think_side
            await self._move(yaw, 34, "low")
        elif gesture == "nod":
            await self._move(0, 17, "mid")
            await asyncio.sleep(0.28)
            await self._move(0, 27, "mid")
        elif gesture == "shake":
            await self._move(-14, 24, "mid")
            await asyncio.sleep(0.28)
            await self._move(14, 24, "mid")
            await asyncio.sleep(0.28)
            await self._move(0, 24, "mid")
        elif gesture == "surprised":
            await self._move(0, 34, "mid")
            await asyncio.sleep(0.25)
            await self._move(0, 26, "low")
        elif gesture == "attentive":
            await self._move(0, 26, "mid")
        elif gesture == "center":
            await self._move(0, 22, "low")
        elif gesture == "happy_wiggle":
            await self._move(18, 28, "mid")
            await asyncio.sleep(0.55)
            await self._move(-18, 28, "mid")
            await asyncio.sleep(0.55)
            await self._move(0, 22, "mid")

    def _should_use_homepod(self, *, channel: str) -> bool:
        if channel == "morning":
            return True
        mode = get_audio_output_mode()
        if mode == "homepod":
            return True
        if mode == "hybrid":
            return channel == "english"
        return False

    async def _send_mouth_steps_safe(self, steps: list[dict[str, Any]]) -> None:
        try:
            await asyncio.wait_for(self._call_tool("set_mouth_sequence", {"steps": steps}), timeout=2.5)
        except Exception:
            pass

    async def _stream_say(
        self,
        text: str,
        *,
        lipsync: bool = True,
        rate: str = "+0%",
        speaker_name: str | None = None,
        channel: str = "chat",
    ) -> dict[str, Any]:
        """Play text via HomePod AirPlay (when routed) or gateway pipelined built-in TTS with exact lip-sync."""
        if self._should_use_homepod(channel=channel):
            morning_target = os.getenv("STACKCHAN_MORNING_TARGET", "living").strip() or "living"
            try:
                return await self._homepod.speak(
                    text,
                    speaker_name=speaker_name,
                    rate=rate,
                    target_key=morning_target if channel == "morning" else None,
                    on_mouth_sequence=self._send_mouth_steps_safe if lipsync else None,
                )
            except Exception as exc:
                logger.warning("HomePod playback failed (%s), falling back to StackChan built-in speaker", exc)

        payload: dict[str, Any] = {"text": text, "lipsync": lipsync, "rate": rate}
        if speaker_name:
            payload["speaker_name"] = speaker_name
        try:
            resp = await self._http.post(
                STREAM_SAY_URL,
                json=payload,
                timeout=240.0,
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("ok"):
                    logger.info(
                        "stream_say ok: chunks=%s first_audio_ms=%s audio_ms=%s voice=%s",
                        data.get("chunks"), data.get("first_audio_ms"), data.get("total_duration_ms"),
                        speaker_name or "default",
                    )
                    return data
            logger.warning("stream_say HTTP %d (%s), falling back to MCP say", resp.status_code, resp.text[:200])
        except Exception as exc:
            logger.warning("stream_say error (%s), falling back to MCP say", exc)

        # Fallback: single-shot MCP say
        if lipsync:
            steps = build_lipsync_steps(text, lead_in_ms=1600)
            try:
                await asyncio.wait_for(self._call_tool("set_mouth_sequence", {"steps": steps}), timeout=3.5)
            except Exception:
                pass
        say_args: dict[str, Any] = {"text": text, "voice": TTS_ENGINE}
        if speaker_name:
            say_args["speaker_name"] = speaker_name
        await self._call_tool("say", say_args)
        return {"ok": True, "fallback": True}

    async def speak_with_lipsync(
        self,
        text: str,
        *,
        force_voice: str | None = None,
        force_rate: str | None = None,
        channel: str | None = None,
    ) -> None:
        mood = classify_reply_mood(text)
        if mood == "shake":
            await self._set_face("embarrassed")
            await self._set_led(255, 160, 60)
            await self.perform_gesture("shake")
        elif mood == "surprised":
            await self._set_face("surprised")
            await self._set_led(80, 220, 255)
            await self.perform_gesture("surprised")
        else:
            await self._set_face("happy")
            await self._set_led(40, 220, 160)
            await self.perform_gesture("nod")

        is_en = self.is_english_mode
        voice = force_voice if force_voice is not None else (ENGLISH_VOICE if is_en else None)
        rate = force_rate if force_rate is not None else (ENGLISH_RATE if is_en else "+0%")
        out_channel = channel if channel is not None else ("english" if is_en else "chat")
        await self._stream_say(text, lipsync=True, rate=rate, speaker_name=voice, channel=out_channel)

    async def ask_hermes(self, user_text: str) -> str:
        is_en = self.is_english_mode
        if is_en:
            self._mode_touched_at = time.monotonic()
            session_key = ENGLISH_SESSION_NAME
            session_id = self._english_session_id
            sid_file = ENGLISH_SESSION_ID_FILE
            prompt = (
                "[StackChan Grade-4 American English Speaking Buddy Mode]\n"
                f"The 4th-grade Chinese student said: {user_text}\n\n"
                "Role: You are StackChan, a warm, cheerful American English buddy for a Chinese 4th-grade elementary student (小学四年级，约9-10岁，PEP四年级词汇水平).\n"
                "Rules:\n"
                "1. Speak simple, vivid, natural American English (1 to 3 short sentences, under 40 English words), and usually end with 1 fun, easy question to invite the child to speak.\n"
                "2. Warmly praise effort ('Awesome!', 'Great job!', 'Nice try!'). If the child makes a mistake, gently model the correct natural sentence once without lecturing.\n"
                "3. If the child asks in Chinese how to say a word or gets stuck, give a tiny 1-phrase Chinese+English hint (e.g., 'Dinosaur! 恐龙是 dinosaur.'), then invite them to say a short English sentence.\n"
                "4. Support fun games naturally (word chain 单词接龙, animal/food riddles, roleplay). If they hold up an object or book and ask 'What is this?' or '看看这是什么', call stackchan's take_photo tool, name it in simple English with 1 easy example sentence, and ask them to repeat it.\n"
                "5. Output plain spoken text only — NO Markdown, NO emojis, NO bullet points, and do NOT call the say tool."
            )
        else:
            session_key = SESSION_NAME
            session_id = self._hermes_session_id
            sid_file = SESSION_ID_FILE
            prompt = (
                "[来自桌面机器人 StackChan 的连续实时语音对话]\n"
                f"用户说：{user_text}\n\n"
                "请用简洁自然的中文口语直接回复（1~2 句话，不要输出 Markdown 格式或网址来源）。"
                "系统会自动把你的文字回复通过 StackChan 朗读出来，所以请不要重复调用 say 工具；"
                "但如果用户让你看桌面/转头/变灯/调音量等，可以直接调用 stackchan 的 take_photo、move_head、set_all_leds、set_volume 等工具；"
                "如果用户让你换头像/换表情风格，请通过终端运行 ~/.local/bin/stackchan-theme <neon|cat|cyber|pixel|cream> 切换（neon=霓虹星际，cat=萌宠小猫，cyber=赛博机甲，pixel=复古像素，cream=奶油布丁）；"
                "如果用户让你切换声音输出到客厅/主卧HomePod或自带喇叭，请运行 ~/.local/bin/stackchan-audio <hybrid|homepod|builtin|living|living2|bedroom|bedroom2>（living=客厅1，living2=客厅2，bedroom=主卧1，bedroom2=主卧2）。"
            )

        # Fast path: persistent local Hermes API server (zero CLI cold start!)
        api_url = os.getenv("HERMES_API_URL", HERMES_API_URL).strip()
        api_key = os.getenv("HERMES_API_KEY", HERMES_API_KEY).strip()
        if api_url and api_key:
            t0 = time.monotonic()
            try:
                req_headers = {
                    "Authorization": f"Bearer {api_key}",
                    "X-Hermes-Session-Key": session_key,
                    "Content-Type": "application/json",
                }
                if session_id:
                    req_headers["X-Hermes-Session-Id"] = session_id
                resp = await self._http.post(
                    api_url,
                    headers=req_headers,
                    json={
                        "model": HERMES_API_MODEL,
                        "messages": [{"role": "user", "content": prompt}],
                        "stream": False,
                    },
                    timeout=55.0,
                )
                llm_ms = int((time.monotonic() - t0) * 1000)
                if resp.status_code == 200:
                    returned_sid = resp.headers.get("X-Hermes-Session-Id", "").strip()
                    if returned_sid and returned_sid != session_id:
                        if is_en:
                            self._english_session_id = returned_sid
                        else:
                            self._hermes_session_id = returned_sid
                        try:
                            sid_file.write_text(returned_sid, encoding="utf-8")
                        except Exception:
                            pass
                    data = resp.json()
                    raw_reply = (
                        data.get("choices", [{}])[0]
                        .get("message", {})
                        .get("content", "")
                    )
                    reply = clean_for_tts(str(raw_reply))
                    logger.info("Hermes API replied in %dms (mode=%s sid=%s): %r", llm_ms, self._mode, returned_sid or session_id, reply)
                    if is_en and reply:
                        self._log_english_turn(user_text, reply)
                    return reply or ("Great! Tell me more!" if is_en else "嗯，我收到啦。")
                logger.warning("Hermes API HTTP %d (%s), falling back to CLI", resp.status_code, resp.text[:200])
            except Exception as exc:
                logger.warning("Hermes API call failed (%s), falling back to CLI", exc)

        # Fallback path: Hermes CLI subprocess
        env = os.environ.copy()
        env["PATH"] = "~/.local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        t0 = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            HERMES_BIN, "chat",
            "-Q",
            "--continue", session_key,
            "--create-if-missing",
            "-q", prompt,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=60.0)
        except asyncio.TimeoutError:
            proc.kill()
            return "Oops, I took too long to think. Can you say that again?" if is_en else "抱歉，思考超时了，你再说一遍吧。"

        llm_ms = int((time.monotonic() - t0) * 1000)
        if proc.returncode != 0:
            logger.error("Hermes error rc=%s stderr=%s", proc.returncode, err_b.decode(errors="replace")[:400])
            return "Oops, could you say that one more time?" if is_en else "抱歉，刚才走神了一下，你再说一遍试试。"
        reply = clean_for_tts(out_b.decode("utf-8", errors="replace"))
        logger.info("Hermes CLI replied in %dms (mode=%s): %r", llm_ms, self._mode, reply)
        if is_en and reply:
            self._log_english_turn(user_text, reply)
        return reply or ("Great! Tell me more!" if is_en else "嗯，我收到啦。")

    async def _run_continuous(self, first_utterance: str) -> None:
        utterance = first_utterance
        for turn in range(1, MAX_CONTINUOUS_TURNS + 1):
            # Handle explicit voice mode switches first
            if self.is_english_mode and ENGLISH_EXIT_RE.search(utterance):
                self.set_mode("normal")
                await self.speak_with_lipsync("好哒，已经切回中文模式啦！今天英语表现很棒哦！", force_voice="", force_rate="+0%")
                break

            if not self.is_english_mode and ENGLISH_ENTER_RE.search(utterance):
                self.set_mode("english")
                await self._set_face("happy")
                await self._set_led(40, 235, 175)
                await self.perform_gesture("happy_wiggle")
                if ENGLISH_PURE_ENTER_RE.match(utterance):
                    await self._stream_say(
                        "Hi there! English mode is on! I am your English buddy. What do you want to talk about today, or should we play a word game?",
                        lipsync=True,
                        rate=ENGLISH_RATE,
                        speaker_name=ENGLISH_VOICE,
                        channel="english",
                    )
                    # Stay in loop to immediately listen for the child's first answer
                    await asyncio.sleep(0.95)
                    raw_next, speech_ok, _ = await self.vad_listen(set_idle_face=False, warmup_ignore_frames=16)
                    if not speech_ok:
                        break
                    next_text, _ = strip_wake_prefix(raw_next)
                    if is_noise(next_text, english_mode=True):
                        break
                    utterance = next_text
                    continue

            if is_end_phrase(utterance):
                if self.is_english_mode:
                    await self.speak_with_lipsync("Great job today! See you next time, bye bye!")
                else:
                    await self.speak_with_lipsync("好的，有事再叫我！")
                break

            logger.info("Turn %d/%d mode=%s user=%r", turn, MAX_CONTINUOUS_TURNS, self._mode, utterance)
            await self._set_face("thinking")
            await self._set_led(140, 70, 255)
            await self.perform_gesture("think")
            reply = await self.ask_hermes(utterance)
            await self.speak_with_lipsync(reply)

            if turn >= MAX_CONTINUOUS_TURNS:
                break

            # Let ESP32 speaker buffer finish draining before opening mic (prevents chime/tail self-trigger)
            await asyncio.sleep(0.95)
            raw_next, speech_ok, meta = await self.vad_listen(
                set_idle_face=False,
                warmup_ignore_frames=16,
            )
            # If a stray bump/chime briefly tripped VAD (<2.8s) with empty transcription, retry once!
            if speech_ok and not raw_next and meta.get("audio_ms", 0) < 2800:
                logger.info("Follow-up tripped by transient sound (%s), retrying listen once", meta)
                raw_next, speech_ok, meta = await self.vad_listen(
                    set_idle_face=False,
                    warmup_ignore_frames=12,
                )
            if not speech_ok:
                break

            next_text, _ = strip_wake_prefix(raw_next)
            if self.is_english_mode and ENGLISH_EXIT_RE.search(next_text):
                self.set_mode("normal")
                await self.speak_with_lipsync("好哒，已经切回中文模式啦！今天英语表现很棒哦！", force_voice="", force_rate="+0%")
                break
            if is_end_phrase(next_text):
                if self.is_english_mode:
                    await self.speak_with_lipsync("Great job today! See you next time, bye bye!")
                else:
                    await self.speak_with_lipsync("好的，有事随时叫我！")
                break
            if is_noise(next_text, english_mode=self.is_english_mode):
                break
            utterance = next_text

        await self._set_face("idle")
        await self.perform_gesture("center")
        await self._set_led(clear=True)

    async def handle_wake_audio(self, ogg_bytes: bytes) -> None:
        if self._convo_lock.locked():
            logger.info("Voice conversation already active; ignoring concurrent wake audio")
            return
        async with self._convo_lock:
            try:
                is_en = self.is_english_mode
                raw_heard, stt_ms = await self.transcribe_ogg_bytes(ogg_bytes)
                heard, had_wake = strip_wake_prefix(raw_heard)
                logger.info("Wake audio transcribed in %dms (mode=%s): raw=%r clean=%r had_wake=%s", stt_ms, self._mode, raw_heard, heard, had_wake)

                if is_noise(heard, english_mode=is_en) and had_wake:
                    await self.speak_with_lipsync("Hi! I am listening!" if is_en else "在呢！有什么事呀？")
                    await asyncio.sleep(0.30)
                    follow_raw, speech_ok, _ = await self.vad_listen()
                    if not speech_ok:
                        await self._set_face("idle")
                        await self._set_led(clear=True)
                        return
                    heard, _ = strip_wake_prefix(follow_raw)

                if is_noise(heard, english_mode=is_en):
                    await self._set_face("idle")
                    await self._set_led(clear=True)
                    return

                await self._run_continuous(heard)
            except Exception as exc:
                logger.exception("handle_wake_audio error: %s", exc)
                await self._flash_error()
            finally:
                await self._rearm_wake_word()

    async def handle_tap(self) -> None:
        if self._convo_lock.locked():
            logger.info("Voice conversation already active; ignoring concurrent tap")
            return
        async with self._convo_lock:
            try:
                is_en = self.is_english_mode
                await self._move(0, 25, "mid")
                raw_heard, speech_ok, _ = await self.vad_listen()
                if not speech_ok:
                    await self._set_led(120, 80, 0)
                    await asyncio.sleep(0.4)
                    await self._set_face("idle")
                    await self._set_led(clear=True)
                    return

                heard, _ = strip_wake_prefix(raw_heard)
                if is_noise(heard, english_mode=is_en):
                    await self._set_led(120, 80, 0)
                    await asyncio.sleep(0.4)
                    await self._set_face("idle")
                    await self._set_led(clear=True)
                    return

                await self._run_continuous(heard)
            except Exception as exc:
                logger.exception("handle_tap error: %s", exc)
                await self._flash_error()
            finally:
                await self._rearm_wake_word()

    def _in_quiet_hours(self) -> bool:
        start_h = int(os.getenv("STACKCHAN_QUIET_START_HOUR", "23"))
        end_h = int(os.getenv("STACKCHAN_QUIET_END_HOUR", "8"))
        hour = datetime.now().hour
        if start_h > end_h:
            return hour >= start_h or hour < end_h
        return start_h <= hour < end_h

    def check_notify_guard(self, text: str, *, level: str = "info", force: bool = False) -> str | None:
        if not force and self._in_quiet_hours():
            return "quiet_hours"
        if self._convo_lock.locked():
            return "voice_active"
        key = f"{level}:{clean_for_tts(text, max_chars=900)}"
        last_key, last_ts = self._last_notify
        if key == last_key and (time.monotonic() - last_ts) < 90.0:
            return "duplicate"
        return None

    async def notify(
        self,
        text: str,
        *,
        level: str = "info",
        speak: bool = True,
        force: bool = False,
    ) -> dict[str, Any]:
        """Deliver a physical notification (LED + face + servo gesture + optional speech)."""
        skip = self.check_notify_guard(text, level=level, force=force)
        if skip:
            logger.info("notify skipped (%s): level=%s text=%r", skip, level, text)
            return {"ok": True, "skipped": skip}

        presets = {
            "success":   ((40, 220, 120),  "happy",     "nod",       4.0),
            "error":     ((255, 45, 45),   "sad",       "shake",     6.0),
            "alert":     ((255, 45, 45),   "sad",       "shake",     6.0),
            "attention": ((255, 185, 30),  "surprised", "surprised", 5.0),
            "approval":  ((255, 185, 30),  "surprised", "surprised", 5.0),
            "morning":   ((255, 200, 90),  "happy",     "nod",       5.0),
            "reminder":  ((40, 200, 255),  "happy",     "attentive", 4.0),
            "info":      ((80, 180, 255),  "idle",      "nod",       3.0),
        }
        (r, g, b), face, gesture, hold_s = presets.get(level, presets["info"])
        clean_text = clean_for_tts(text, max_chars=900)
        self._last_notify = (f"{level}:{clean_text}", time.monotonic())

        async with self._convo_lock:
            try:
                await self._set_face(face)
                await self._set_led(r, g, b)
                await self.perform_gesture(gesture)

                stream_meta: dict[str, Any] = {}
                if speak and clean_text:
                    rate = "-6%" if level == "morning" else "+0%"
                    out_channel = "morning" if level == "morning" else "notify"
                    stream_meta = await self._stream_say(clean_text, lipsync=True, rate=rate, channel=out_channel)

                await asyncio.sleep(hold_s)
                await self._set_face("idle")
                await self.perform_gesture("center")
                await self._set_led(clear=True)
                return {
                    "ok": True,
                    "level": level,
                    "spoke": bool(speak and clean_text),
                    "output": stream_meta.get("output", "builtin"),
                    "chunks": stream_meta.get("chunks"),
                    "first_audio_ms": stream_meta.get("first_audio_ms"),
                }
            except Exception as exc:
                logger.exception("notify error: %s", exc)
                await self._flash_error()
                return {"ok": False, "error": str(exc)}

    async def handle_siri_query(
        self,
        query: str,
        *,
        speak_on: str = "siri",
        speak_on_ref: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Handle a voice query forwarded from iPhone/HomePod Siri Shortcuts ('嘿 Siri，问小智').

        - `speak_on="siri"` (default): returns plain-text answer immediately so HomePod/iPhone Siri
          speaks it with zero AirPlay delay, while StackChan animates face, LEDs, nod & lip-sync!
        - `speak_on="homepod"` / `"stackchan"`: plays via HomePod or StackChan TTS in background.
        """
        raw = query.strip()
        if not raw:
            return {"ok": False, "reply": "我没听清，你想问什么呢？", "mode": self._mode}

        heard, _ = strip_wake_prefix(raw)
        utterance = heard or raw

        # Explicit voice mode switching works via Siri too!
        if self.is_english_mode and ENGLISH_EXIT_RE.search(utterance):
            self.set_mode("normal")
            reply = "好哒，已经切回中文模式啦！今天英语表现很棒哦！"
            asyncio.create_task(self._siri_animate_reply(reply, speak_on=speak_on))
            return {"ok": True, "reply": reply, "mode": "normal"}

        if not self.is_english_mode and ENGLISH_ENTER_RE.search(utterance):
            self.set_mode("english")
            if ENGLISH_PURE_ENTER_RE.match(utterance):
                reply = "Hi there! English mode is on! What do you want to talk about today?"
                asyncio.create_task(self._siri_animate_reply(reply, speak_on=speak_on, wiggle=True))
                return {"ok": True, "reply": reply, "mode": "english"}

        # Trigger non-blocking thinking face on StackChan while Hermes thinks
        async def _show_thinking() -> None:
            if self._convo_lock.locked():
                return
            await self._set_face("thinking")
            await self._set_led(140, 70, 255)
            await self.perform_gesture("think")

        asyncio.create_task(_show_thinking())

        t0 = time.monotonic()
        reply = await self.ask_hermes(utterance)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        final_speak_on = (speak_on_ref.get("target") if speak_on_ref else None) or speak_on
        logger.info("Siri query handled in %dms (mode=%s, speak_on=%s): q=%r -> %r", elapsed_ms, self._mode, final_speak_on, utterance, reply)

        asyncio.create_task(self._siri_animate_reply(reply, speak_on=final_speak_on))
        return {
            "ok": True,
            "reply": reply,
            "mode": "english" if self.is_english_mode else "normal",
            "elapsed_ms": elapsed_ms,
        }

    async def _siri_animate_reply(self, reply: str, *, speak_on: str = "siri", wiggle: bool = False) -> None:
        """Animate StackChan physically in sync with a Siri/HomePod answer (never blocks Siri)."""
        if self._convo_lock.locked():
            return
        async with self._convo_lock:
            try:
                async def _apply_mood() -> None:
                    mood = classify_reply_mood(reply)
                    if wiggle:
                        await self._set_face("happy")
                        await self._set_led(40, 235, 175)
                        await self.perform_gesture("happy_wiggle")
                    elif mood == "shake":
                        await self._set_face("embarrassed")
                        await self._set_led(255, 160, 60)
                        await self.perform_gesture("shake")
                    elif mood == "surprised":
                        await self._set_face("surprised")
                        await self._set_led(80, 220, 255)
                        await self.perform_gesture("surprised")
                    else:
                        await self._set_face("happy")
                        await self._set_led(40, 220, 160)
                        await self.perform_gesture("nod")

                # Run face/LED/gesture concurrently with audio synthesis so speech starts ~1.1s faster!
                mood_task = asyncio.create_task(_apply_mood())

                if speak_on == "homepod":
                    is_en = self.is_english_mode
                    try:
                        await self._homepod.speak(
                            reply,
                            speaker_name=ENGLISH_VOICE if is_en else None,
                            rate=ENGLISH_RATE if is_en else "+0%",
                            on_mouth_sequence=self._send_mouth_steps_safe,
                        )
                    except Exception as exc:
                        logger.warning("Siri HomePod playback failed (%s), falling back to StackChan speaker", exc)
                        await self._stream_say(
                            reply,
                            lipsync=True,
                            rate=ENGLISH_RATE if is_en else "+0%",
                            speaker_name=ENGLISH_VOICE if is_en else None,
                            channel="chat",
                        )
                elif speak_on == "stackchan":
                    is_en = self.is_english_mode
                    await self._stream_say(
                        reply,
                        lipsync=True,
                        rate=ENGLISH_RATE if is_en else "+0%",
                        speaker_name=ENGLISH_VOICE if is_en else None,
                        channel="chat",
                    )
                else:
                    # Siri on HomePod/iPhone speaks the text; animate StackChan mouth along!
                    steps = build_lipsync_steps(reply, lead_in_ms=650)
                    await self._send_mouth_steps_safe(steps)
                    est_s = min(18.0, max(2.5, sum(s["duration_ms"] for s in steps) / 1000.0))
                    await asyncio.sleep(est_s)

                if not mood_task.done():
                    try:
                        await asyncio.wait_for(mood_task, timeout=2.0)
                    except Exception:
                        pass

                await self._set_face("idle")
                await self.perform_gesture("center")
                await self._set_led(clear=True)
            except Exception as exc:
                logger.debug("_siri_animate_reply skipped: %s", exc)

    async def handle_stroke(self) -> None:
        if self._convo_lock.locked():
            return
        async with self._convo_lock:
            try:
                await self._set_face("embarrassed")
                await self._set_led(255, 120, 180)
                await self._move(18, 28, "mid")
                await asyncio.sleep(0.55)
                await self._move(-18, 28, "mid")
                await asyncio.sleep(0.55)
                await self._move(0, 22, "mid")
                await asyncio.sleep(0.75)
                await self._set_face("idle")
                await self._set_led(clear=True)
            except Exception as exc:
                logger.exception("handle_stroke error: %s", exc)

    async def _flash_error(self) -> None:
        await self._set_face("sad")
        await self._set_led(255, 40, 40)
        await asyncio.sleep(0.6)
        await self._set_face("idle")
        await self.perform_gesture("center")
        await self._set_led(clear=True)
