"""Wrapper launching `stackchan-mcp serve --transport streamable-http` with:
  1. Smart 60 ms RMS Energy VAD auto-stop for device-driven wake-word / screen-touch listening.
  2. Loopback-only `POST /vad_listen` endpoint on the capture HTTP server (127.0.0.1:8766)
     so head-tap and continuous follow-up turns also stop ~1.0 s after speech ends instead
     of waiting out a fixed 6 s window.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import struct
import sys
import time
from typing import Any

import aiohttp
from aiohttp import web
import edge_tts
import opuslib

from stackchan_mcp import audio_stream, cli, esp32_client, gateway, wifi_power_save
from stackchan_mcp.audio_input_hook import pack_opus_frames_to_ogg
from stackchan_mcp.tts.audio_utils import (
    DEVICE_FRAME_DURATION_MS,
    DEVICE_SAMPLE_RATE,
    encode_opus_frames,
    resample_pcm16_linear,
)
from stackchan_mcp.tts.orchestrator import TTS_START_TRANSITION_DELAY_S
from stackchan_mcp.tts.voicevox import VoicevoxEngine

logger = logging.getLogger("stackchan_hub.vad")

WAKE_NOTIFY_URL = os.getenv("STACKCHAN_WAKE_NOTIFY_URL", "http://127.0.0.1:8768/hooks/wake")
SAMPLE_RATE = 16000
FRAME_SAMPLES = 960  # 60 ms at 16 kHz

# Energy VAD tuning (16-bit signed PCM RMS) with dual-threshold hysteresis + adaptive pause
SPEECH_START_RMS = float(os.getenv("STACKCHAN_VAD_RMS_THRESHOLD", "155"))
SPEECH_KEEP_RMS = float(os.getenv("STACKCHAN_VAD_KEEP_RMS", "115"))  # sustains soft syllables mid-sentence
WARMUP_IGNORE_FRAMES = 8       # ~480 ms ignore startup popup chime echo on wake-word
VAD_LISTEN_WARMUP_FRAMES = 16  # ~960 ms ignore delayed popup chime / speaker tail on follow-up
MIN_SPEECH_FRAMES = 3          # ~180 ms of active speech frames to confirm speech started
SHORT_TRAILING_SILENCE_FRAMES = 27   # ~1.62 s pause for brief questions (<3.5s spoken)
LONG_TRAILING_SILENCE_FRAMES = 39    # ~2.34 s pause once user is speaking a longer thought (>=3.5s)
LONG_SPEECH_THRESHOLD_FRAMES = 58    # ~3.48 s of speech switches to longer thinking-pause tolerance
INITIAL_SILENCE_FRAMES = 95          # ~5.7 s max wait if user stays silent
MAX_TOTAL_FRAMES = 500               # ~30.0 s hard cap per utterance


class _VadTracker:
    def __init__(
        self,
        session_id: str,
        *,
        on_done: Any = None,
        rms_threshold: float = SPEECH_START_RMS,
        keep_threshold: float = SPEECH_KEEP_RMS,
        warmup_ignore_frames: int = WARMUP_IGNORE_FRAMES,
        trailing_silence_frames: int = SHORT_TRAILING_SILENCE_FRAMES,
        long_trailing_silence_frames: int = LONG_TRAILING_SILENCE_FRAMES,
        initial_silence_frames: int = INITIAL_SILENCE_FRAMES,
        max_total_frames: int = MAX_TOTAL_FRAMES,
    ) -> None:
        self.session_id = session_id
        self.decoder = opuslib.Decoder(SAMPLE_RATE, 1)
        self.rms_threshold = rms_threshold
        self.keep_threshold = min(keep_threshold, rms_threshold)
        self.warmup_ignore_frames = warmup_ignore_frames
        self.short_trailing_limit = trailing_silence_frames
        self.long_trailing_limit = max(long_trailing_silence_frames, trailing_silence_frames)
        self.initial_silence_limit = initial_silence_frames
        self.max_total_limit = max_total_frames
        self.total_frames = 0
        self.active_speech_frames = 0
        self.first_speech_frame = 0
        self.trailing_silence = 0
        self.speech_seen = False
        self.peak_rms = 0.0
        self.stop_reason: str | None = None
        self.done_event = asyncio.Event()
        self._on_done = on_done
        self.started_at = time.monotonic()

    def _frame_rms(self, opus_bytes: bytes) -> float:
        try:
            pcm = self.decoder.decode(opus_bytes, FRAME_SAMPLES)
            count = len(pcm) // 2
            if count == 0:
                return 0.0
            samples = struct.unpack(f"<{count}h", pcm)
            mean_sq = sum(s * s for s in samples) / count
            return math.sqrt(mean_sq)
        except Exception:
            return 0.0

    def on_frame(self, opus_bytes: bytes) -> None:
        if self.done_event.is_set():
            return
        self.total_frames += 1
        # Skip initial frames where the device's own popup chime / speaker tail echoes into mic
        if self.total_frames <= self.warmup_ignore_frames:
            return
        rms = self._frame_rms(opus_bytes)
        if rms > self.peak_rms:
            self.peak_rms = rms

        # Hysteresis: once speech has started, a lower keep_threshold sustains soft mid-sentence syllables
        thresh = self.keep_threshold if self.speech_seen else self.rms_threshold
        if rms >= thresh:
            self.active_speech_frames += 1
            self.trailing_silence = 0
            if not self.speech_seen and self.active_speech_frames >= MIN_SPEECH_FRAMES:
                self.speech_seen = True
                self.first_speech_frame = self.total_frames
        else:
            if self.speech_seen:
                self.trailing_silence += 1

        spoken_span = (self.total_frames - self.first_speech_frame) if self.speech_seen else 0
        trailing_limit = (
            self.long_trailing_limit
            if spoken_span >= LONG_SPEECH_THRESHOLD_FRAMES
            else self.short_trailing_limit
        )

        reason = None
        if self.speech_seen and self.trailing_silence >= trailing_limit:
            reason = "trailing_silence"
        elif not self.speech_seen and self.total_frames >= self.initial_silence_limit:
            reason = "initial_silence"
        elif self.total_frames >= self.max_total_limit:
            reason = "max_duration"

        if reason:
            self._finish(reason)

    def _finish(self, reason: str) -> None:
        if self.done_event.is_set():
            return
        self.stop_reason = reason
        self.done_event.set()
        if self._on_done:
            self._on_done(self, reason)

    async def watchdog(self, timeout_s: float = 6.5) -> None:
        await asyncio.sleep(timeout_s)
        if not self.done_event.is_set() and self.total_frames < 5:
            self._finish("watchdog_no_frames")


async def _notify_wake(session_id: str) -> None:
    if not WAKE_NOTIFY_URL:
        return
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                WAKE_NOTIFY_URL,
                json={"session_id": session_id, "event": "wake"},
                timeout=aiohttp.ClientTimeout(total=2.0),
            ) as _:
                pass
    except Exception:
        pass


def _install_wake_vad_hook() -> None:
    orig_start_recording = esp32_client.start_recording

    def wrapped_start_recording(session_id: str, *args: Any, **kwargs: Any) -> Any:
        if "frame_hook" not in kwargs or kwargs["frame_hook"] is None:
            def _stop_device(tracker: _VadTracker, reason: str) -> None:
                logger.info(
                    "Wake VAD stopping listen: session=%s reason=%s frames=%d speech=%s peak_rms=%.0f",
                    tracker.session_id, reason, tracker.total_frames, tracker.speech_seen, tracker.peak_rms,
                )
                async def _send() -> None:
                    try:
                        await gateway.get_gateway().esp32.send_listen_state("stop")
                    except Exception as exc:
                        logger.warning("Wake VAD failed to send listen.stop: %s", exc)
                asyncio.create_task(_send())

            tracker = _VadTracker(session_id, on_done=_stop_device)
            kwargs["frame_hook"] = tracker.on_frame
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(_notify_wake(session_id))
                loop.create_task(tracker.watchdog(6.5))
            except RuntimeError:
                pass
            logger.info("Wake VAD attached to device-driven listen session=%s", session_id)
        return orig_start_recording(session_id, *args, **kwargs)

    esp32_client.start_recording = wrapped_start_recording


async def _handle_vad_listen(request: web.Request) -> web.Response:
    """Loopback-only fast VAD capture returning Ogg/Opus as soon as speech ends."""
    remote = request.remote or ""
    if remote not in ("127.0.0.1", "::1", "localhost"):
        return web.json_response({"ok": False, "error": "loopback only"}, status=403)

    try:
        body = await request.json() if request.can_read_body else {}
    except Exception:
        body = {}

    max_ms = max(2000, min(32000, int(body.get("max_duration_ms", 30000))))
    initial_ms = max(1500, min(10000, int(body.get("initial_silence_ms", 5700))))
    trailing_ms = max(500, min(4000, int(body.get("trailing_silence_ms", 1620))))
    long_trailing_ms = max(trailing_ms, min(5000, int(body.get("long_trailing_silence_ms", 2340))))
    warmup_frames = max(0, min(30, int(body.get("warmup_ignore_frames", VAD_LISTEN_WARMUP_FRAMES))))
    rms_thresh = float(body.get("rms_threshold", SPEECH_START_RMS))

    gw = gateway.get_gateway()
    conn = gw.esp32.connection
    if conn is None or not conn.connected:
        return web.json_response({"ok": False, "error": "esp32 not connected"}, status=503)

    session_id = getattr(conn, "session_id", "") or ""
    tracker = _VadTracker(
        session_id,
        rms_threshold=rms_thresh,
        warmup_ignore_frames=warmup_frames,
        trailing_silence_frames=max(5, trailing_ms // 60),
        long_trailing_silence_frames=max(5, long_trailing_ms // 60),
        initial_silence_frames=max(15, (initial_ms // 60) + warmup_frames),
        max_total_frames=max(30, max_ms // 60),
    )

    t0 = time.monotonic()
    async with audio_stream.capture_lock():
        async with gw.esp32.listen_lock:
            audio_stream.start_recording(session_id, owner="vad_listen", frame_hook=tracker.on_frame)
            watchdog_task = asyncio.create_task(tracker.watchdog(min(6.5, initial_ms / 1000.0 + 1.5)))
            try:
                await gw.esp32.send_listen_state("start")
                try:
                    await asyncio.wait_for(tracker.done_event.wait(), timeout=(max_ms / 1000.0) + 2.0)
                except asyncio.TimeoutError:
                    tracker.stop_reason = "hard_timeout"
            finally:
                watchdog_task.cancel()
                try:
                    await gw.esp32.send_listen_state("stop")
                except Exception:
                    pass
                frames = audio_stream.stop_recording()

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    ogg = pack_opus_frames_to_ogg(frames) if frames else b""
    logger.info(
        "vad_listen done: frames=%d bytes=%d speech=%s peak_rms=%.0f reason=%s elapsed_ms=%d",
        len(frames), len(ogg), tracker.speech_seen, tracker.peak_rms, tracker.stop_reason, elapsed_ms,
    )
    return web.Response(
        body=ogg,
        content_type="audio/ogg",
        headers={
            "X-Speech-Detected": "1" if tracker.speech_seen else "0",
            "X-Frame-Count": str(len(frames)),
            "X-Duration-Ms": str(len(frames) * 60),
            "X-Elapsed-Ms": str(elapsed_ms),
            "X-Peak-Rms": f"{tracker.peak_rms:.0f}",
            "X-Stop-Reason": tracker.stop_reason or "done",
        },
    )


async def _handle_wifi_ps_none(request: web.Request) -> web.Response:
    """Loopback-only helper to disable ESP32 Wi-Fi power-save for low-latency stability."""
    remote = request.remote or ""
    if remote not in ("127.0.0.1", "::1", "localhost"):
        return web.json_response({"ok": False, "error": "loopback only"}, status=403)
    gw = gateway.get_gateway()
    res = await wifi_power_save.reapply_wifi_power_save(gw.esp32)
    logger.info("Applied Wi-Fi power_save=none: %s", res)
    return web.json_response({"ok": bool(res.get("ok")), "result": res})


async def _handle_reset_audio_session(request: web.Request) -> web.Response:
    """Loopback-only workaround for firmware-v1.18.0 wake-word bug.

    In upstream `application.cc` (`HandleWakeWordDetectedEvent` -> `ContinueWakeWordInvoke`),
    once `audio_channel_open_` becomes true after any voice turn, subsequent wake-word
    triggers silently drop until `IsAudioChannelOpened()` returns false (2-min timeout or
    reconnect). Cleanly closing the WebSocket triggers an automatic ~5s reconnect with
    `arm_audio_channel=false` while keeping the 90-frame PSRAM AvatarSet completely intact!
    """
    remote = request.remote or ""
    if remote not in ("127.0.0.1", "::1", "localhost"):
        return web.json_response({"ok": False, "error": "loopback only"}, status=403)
    gw = gateway.get_gateway()
    conn = gw.esp32.connection
    if conn is None or not conn.connected:
        return web.json_response({"ok": False, "reason": "not_connected"})
    ws = getattr(conn, "_ws", None)
    if ws is None:
        return web.json_response({"ok": False, "reason": "no_ws"})
    logger.info("Closing ESP32 WS to reset audio_channel_open_=false (re-arms wake word in ~5s)")

    async def _fast_close() -> None:
        try:
            await asyncio.wait_for(ws.close(code=1000, reason="rearm_wake"), timeout=1.0)
        except Exception:
            try:
                ws.transport.close()
            except Exception:
                pass

    asyncio.create_task(_fast_close())
    return web.json_response({"ok": True})


# ---------------------------------------------------------------------------
# Pipelined Sentence-by-Sentence Streaming TTS + Exact-Duration Lip-Sync
# ---------------------------------------------------------------------------

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])|(?<=\.)(?=\s|$)")
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[，,、：:])")
_SECTION_CUE_RE = re.compile(
    r"^(?:AI|人工智能|科技|财经|金融|宏观|股市|教育|育儿|亲子|天气|穿衣|出行|"
    r"接下来|下面|再来看|再说说|另外|此外|最后|第一|第二|第三)",
    re.IGNORECASE,
)

PAUSE_COMMA_S = 0.22
PAUSE_SENTENCE_S = 0.52
PAUSE_SECTION_S = 1.05


def split_sentences_for_tts(text: str, *, min_chunk: int = 10, max_chunk: int = 58) -> list[tuple[str, float]]:
    """Split text into (chunk_text, pause_after_s) pairs with natural human breathing cadence.

    - Paragraph breaks (`\\n`) or topic-transition cues get a relaxed ~1.05 s section breath.
    - Normal sentence boundaries (`。！？`) get a natural ~0.52 s breath.
    - Long run-on comma splits get a brief ~0.22 s beat.
    """
    paragraphs = [re.sub(r"[ \t]+", " ", p).strip() for p in re.split(r"\n+", text.strip()) if p.strip()]
    if not paragraphs:
        return []

    chunks: list[tuple[str, float]] = []
    for p_idx, para in enumerate(paragraphs):
        raw_parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(para) if p and p.strip()]
        if not raw_parts:
            raw_parts = [para]

        # Break overly long run-on sentences at natural clause commas
        expanded: list[tuple[str, float]] = []
        for part in raw_parts:
            if len(part) <= max_chunk:
                expanded.append((part, PAUSE_SENTENCE_S))
                continue
            clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(part) if c and c.strip()]
            buf = ""
            sub: list[str] = []
            for cl in clauses:
                if buf and len(buf) + len(cl) > max_chunk:
                    sub.append(buf)
                    buf = cl
                else:
                    buf += cl
            if buf:
                sub.append(buf)
            for s_idx, s_txt in enumerate(sub):
                expanded.append((s_txt, PAUSE_SENTENCE_S if s_idx == len(sub) - 1 else PAUSE_COMMA_S))

        # Merge very short fragments (< min_chunk) within the same paragraph
        merged: list[tuple[str, float]] = []
        i = 0
        while i < len(expanded):
            cur_txt, cur_pause = expanded[i]
            if len(cur_txt) < min_chunk:
                if i + 1 < len(expanded) and len(cur_txt) + len(expanded[i + 1][0]) <= max_chunk + 14:
                    expanded[i + 1] = (cur_txt + expanded[i + 1][0], expanded[i + 1][1])
                elif merged:
                    prev_txt, _ = merged[-1]
                    merged[-1] = (prev_txt + cur_txt, cur_pause)
                else:
                    merged.append((cur_txt, cur_pause))
            else:
                merged.append((cur_txt, cur_pause))
            i += 1

        if merged and p_idx < len(paragraphs) - 1:
            last_txt, _ = merged[-1]
            merged[-1] = (last_txt, PAUSE_SECTION_S)
        chunks.extend(merged)

    # Also upgrade pause before explicit topic-transition cues (e.g. "AI方面", "财经方面", "教育方面")
    for idx in range(len(chunks) - 1):
        txt, pause_s = chunks[idx]
        next_txt = chunks[idx + 1][0]
        if _SECTION_CUE_RE.match(next_txt) and pause_s < PAUSE_SECTION_S:
            chunks[idx] = (txt, PAUSE_SECTION_S)

    if chunks:
        last_txt, _ = chunks[-1]
        chunks[-1] = (last_txt, 0.0)
    return chunks


def _trim_pcm_silence(pcm: bytes, *, threshold: int = 260, keep_head_ms: int = 60, keep_tail_ms: int = 180) -> bytes:
    """Trim excessive leading/trailing silence while preserving natural breath tail."""
    n_samples = len(pcm) // 2
    if n_samples < 320:
        return pcm
    samples = struct.unpack(f"<{n_samples}h", pcm[: n_samples * 2])
    win = 160  # 10 ms window at 16 kHz
    first = 0
    for idx in range(0, n_samples, win):
        chunk = samples[idx : idx + win]
        if chunk and max(abs(s) for s in chunk) >= threshold:
            first = idx
            break
    last = n_samples
    for idx in range(n_samples, 0, -win):
        chunk = samples[max(0, idx - win) : idx]
        if chunk and max(abs(s) for s in chunk) >= threshold:
            last = idx
            break
    if last <= first:
        return pcm
    pad_head = int(DEVICE_SAMPLE_RATE * keep_head_ms / 1000)
    pad_tail = int(DEVICE_SAMPLE_RATE * keep_tail_ms / 1000)
    start = max(0, first - pad_head)
    end = min(n_samples, last + pad_tail)
    return pcm[start * 2 : end * 2]


MICRO_SPEAKER_AF = os.getenv(
    "STACKCHAN_SPEAKER_AF",
    "highpass=f=240,"
    "equalizer=f=1200:t=q:w=1.0:g=1.5,"
    "equalizer=f=2900:t=q:w=1.1:g=4.0,"
    "acompressor=threshold=-18dB:ratio=3:attack=10:release=120:makeup=4.5dB,"
    "alimiter=limit=0.92:attack=5:release=50",
).strip()


async def _synthesize_chunk_opus(
    text: str,
    speaker_name: str | None = None,
    rate: str = "+0%",
) -> list[bytes]:
    """Synthesize a single sentence directly in-process via edge_tts -> ffmpeg (vocal EQ) -> Opus frames."""
    voice = (speaker_name or os.getenv("STACKCHAN_EDGE_TTS_DEFAULT_VOICE") or "zh-CN-XiaoxiaoNeural").strip()
    try:
        comm = edge_tts.Communicate(text=text, voice=voice, rate=rate or "+0%")
        mp3_buf = bytearray()
        async for chunk in comm.stream():
            if chunk.get("type") == "audio":
                mp3_buf.extend(chunk["data"])
        if not mp3_buf:
            raise RuntimeError("edge_tts returned empty audio stream")

        ff_args = [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-f", "mp3", "-i", "pipe:0",
        ]
        if MICRO_SPEAKER_AF:
            ff_args.extend(["-af", MICRO_SPEAKER_AF])
        ff_args.extend([
            "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "1", "-ar", str(DEVICE_SAMPLE_RATE),
            "pipe:1",
        ])
        proc = await asyncio.create_subprocess_exec(
            *ff_args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        pcm, err = await asyncio.wait_for(proc.communicate(bytes(mp3_buf)), timeout=20.0)
        if proc.returncode != 0 or not pcm:
            raise RuntimeError(f"ffmpeg rc={proc.returncode}: {err.decode(errors='replace')[:200]}")
        pcm = _trim_pcm_silence(pcm)
        return list(encode_opus_frames(pcm))
    except Exception as exc:
        logger.warning("In-process Edge TTS failed (%s), falling back to local VOICEVOX/macOS TTS", exc)
        vv = VoicevoxEngine()
        pcm = await vv.synthesize(text)
        if vv.sample_rate != DEVICE_SAMPLE_RATE:
            pcm = resample_pcm16_linear(pcm, vv.sample_rate, DEVICE_SAMPLE_RATE)
        pcm = _trim_pcm_silence(pcm)
        return list(encode_opus_frames(pcm))


def _build_exact_lipsync_steps(text: str, duration_ms: int, lead_in_ms: int = 120) -> list[dict[str, Any]]:
    """Build mouth animation steps scaled to the EXACT audio duration of a sentence."""
    usable_ms = max(120, duration_ms - lead_in_ms - 80)
    raw_steps: list[tuple[str, int]] = []
    vowel_cycle = ("half", "open", "e", "half", "u", "open")
    idx = 0
    for ch in text:
        if ch in "，,、；;：:":
            raw_steps.append(("closed", 160))
        elif ch in "。！？!?.…":
            raw_steps.append(("closed", 180))
        elif ch.isspace():
            continue
        else:
            shape = vowel_cycle[idx % len(vowel_cycle)]
            idx += 1
            raw_steps.append((shape, 175 if ord(ch) > 127 else 95))
        if len(raw_steps) >= 180:
            break

    if not raw_steps:
        return [{"shape": "closed", "duration_ms": max(80, duration_ms)}]

    raw_total = sum(d for _, d in raw_steps) or 1
    scale = usable_ms / raw_total

    steps: list[dict[str, Any]] = []
    if lead_in_ms >= 20:
        steps.append({"shape": "closed", "duration_ms": lead_in_ms})
    for shape, dur in raw_steps:
        scaled_dur = max(60, min(420, int(round(dur * scale))))
        steps.append({"shape": shape, "duration_ms": scaled_dur})
    steps.append({"shape": "closed", "duration_ms": 80})
    return steps


async def _handle_stream_say(request: web.Request) -> web.Response:
    """Loopback-only pipelined sentence-by-sentence TTS playback with exact lip-sync."""
    remote = request.remote or ""
    if remote not in ("127.0.0.1", "::1", "localhost"):
        return web.json_response({"ok": False, "error": "loopback only"}, status=403)

    try:
        body = await request.json() if request.can_read_body else {}
    except Exception:
        body = {}

    text = str(body.get("text", "")).strip()
    if not text:
        return web.json_response({"ok": False, "error": "empty text"}, status=400)
    speaker_name = body.get("speaker_name")
    rate = str(body.get("rate", "+0%") or "+0%").strip()
    lipsync = bool(body.get("lipsync", True))

    gw = gateway.get_gateway()
    if not gw.esp32.device_connected:
        return web.json_response({"ok": False, "error": "esp32 not connected"}, status=503)

    sentences = split_sentences_for_tts(text)
    t0 = time.monotonic()
    queue: asyncio.Queue[tuple[str, float, list[bytes]] | Exception | None] = asyncio.Queue(maxsize=2)

    async def _producer() -> None:
        try:
            for sent, pause_after_s in sentences:
                frames = await _synthesize_chunk_opus(sent, speaker_name=speaker_name, rate=rate)
                if frames:
                    await queue.put((sent, pause_after_s, frames))
            await queue.put(None)
        except Exception as exc:
            await queue.put(exc)

    prod_task = asyncio.create_task(_producer())

    # Wait for first sentence BEFORE opening TTS speaking state on ESP32
    first_item = await queue.get()
    if isinstance(first_item, Exception):
        prod_task.cancel()
        return web.json_response({"ok": False, "error": str(first_item)}, status=500)
    if first_item is None:
        return web.json_response({"ok": True, "chunks": 0, "total_duration_ms": 0})

    first_audio_ms = int((time.monotonic() - t0) * 1000)
    frame_period_s = DEVICE_FRAME_DURATION_MS / 1000.0
    total_frames = 0
    chunks_played = 0
    push_error: Exception | None = None

    tts_lock = gw.esp32.tts_lock
    async with tts_lock:
        try:
            await gw.esp32.send_tts_state("start")
            await asyncio.sleep(TTS_START_TRANSITION_DELAY_S)

            item: tuple[str, float, list[bytes]] | Exception | None = first_item
            loop = asyncio.get_running_loop()

            while item is not None:
                if isinstance(item, Exception):
                    push_error = item
                    break
                sent_text, pause_after_s, frames = item
                chunk_ms = len(frames) * DEVICE_FRAME_DURATION_MS
                if lipsync:
                    steps = _build_exact_lipsync_steps(sent_text, chunk_ms, lead_in_ms=120)
                    try:
                        await asyncio.wait_for(
                            gw.esp32.call_tool(
                                "self.display.set_mouth_sequence",
                                {"steps_json": json.dumps(steps)},
                            ),
                            timeout=1.5,
                        )
                    except Exception:
                        pass

                next_send_time = loop.time()
                for frame in frames:
                    now = loop.time()
                    if now < next_send_time:
                        await asyncio.sleep(next_send_time - now)
                    await gw.esp32.send_audio_frame(frame)
                    total_frames += 1
                    next_send_time += frame_period_s

                chunks_played += 1
                next_item = await queue.get()
                if next_item is not None and not isinstance(next_item, Exception) and pause_after_s > 0:
                    # Natural human breathing pause (0.22s clause / 0.52s sentence / 1.05s section)
                    await asyncio.sleep(pause_after_s)
                item = next_item
        except Exception as exc:
            push_error = exc
        finally:
            if not prod_task.done():
                prod_task.cancel()
            try:
                await gw.esp32.send_tts_state("stop")
            except Exception:
                pass

    total_elapsed_ms = int((time.monotonic() - t0) * 1000)
    total_duration_ms = total_frames * DEVICE_FRAME_DURATION_MS
    logger.info(
        "stream_say done: chunks=%d/%d first_audio_ms=%d audio_ms=%d elapsed_ms=%d err=%s",
        chunks_played, len(sentences), first_audio_ms, total_duration_ms, total_elapsed_ms, push_error,
    )
    if push_error is not None:
        return web.json_response({"ok": False, "error": str(push_error), "chunks": chunks_played}, status=502)
    return web.json_response({
        "ok": True,
        "chunks": chunks_played,
        "sentences": len(sentences),
        "first_audio_ms": first_audio_ms,
        "total_duration_ms": total_duration_ms,
        "total_elapsed_ms": total_elapsed_ms,
    })


def _install_vad_listen_route() -> None:
    orig_create_capture_app = gateway.create_capture_app

    def wrapped_create_capture_app(*args: Any, **kwargs: Any) -> web.Application:
        app = orig_create_capture_app(*args, **kwargs)
        app.router.add_post("/vad_listen", _handle_vad_listen)
        app.router.add_post("/internal/wifi_ps_none", _handle_wifi_ps_none)
        app.router.add_post("/internal/reset_audio_session", _handle_reset_audio_session)
        app.router.add_post("/internal/stream_say", _handle_stream_say)
        logger.info("Registered loopback /vad_listen, /internal/wifi_ps_none, /internal/reset_audio_session, /internal/stream_say")
        return app

    gateway.create_capture_app = wrapped_create_capture_app


def main() -> None:
    _install_wake_vad_hook()
    _install_vad_listen_route()
    sys.argv = ["stackchan-mcp", "serve", "--transport", "streamable-http"]
    cli.main()


if __name__ == "__main__":
    main()
