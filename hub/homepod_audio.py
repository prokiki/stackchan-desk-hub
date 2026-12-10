"""AirPlay 2 / RAOP audio output to Living Room HomePod mini via `pyatv`.

Used in `hybrid` mode (morning briefings + Grade-4 English buddy -> HomePod;
casual Chinese chat -> StackChan built-in speaker) or `homepod` mode (all speech).
Always supports seamless fallback to StackChan's built-in speaker on any error.
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import struct
import time
import wave
from pathlib import Path
from typing import Any, Awaitable, Callable

import edge_tts
import pyatv
from pyatv.conf import AppleTV, ManualService
from pyatv.const import Protocol

logger = logging.getLogger("homepod_audio")

AUDIO_OUTPUT_FILE = Path(__file__).resolve().parent / ("avatars/audio_output.txt")
HOMEPOD_TARGET_FILE = Path(__file__).resolve().parent / ("avatars/homepod_target.txt")
HOMEPOD_TARGETS = {
    "living":   {"name": "客厅",     "id": "AA:BB:CC:DD:EE:01"},
    "living2":  {"name": "客厅 (2)", "id": "AA:BB:CC:DD:EE:02"},
    "bedroom":  {"name": "主卧",     "id": "AA:BB:CC:DD:EE:03"},
    "bedroom2": {"name": "主卧 (2)", "id": "AA:BB:CC:DD:EE:04"},
}
TARGET_ALIASES = {
    "living": "living", "living1": "living", "客厅": "living", "客厅1": "living", "客厅主": "living",
    "living2": "living2", "客厅2": "living2", "客厅副": "living2", "客厅(2)": "living2",
    "bedroom": "bedroom", "bedroom1": "bedroom", "主卧": "bedroom", "主卧1": "bedroom", "卧室": "bedroom",
    "bedroom2": "bedroom2", "主卧2": "bedroom2", "主卧(2)": "bedroom2",
}
HOMEPOD_IDS = [
    x.strip()
    for x in os.getenv("STACKCHAN_HOMEPOD_IDS", "AA:BB:CC:DD:EE:01,AA:BB:CC:DD:EE:02").split(",")
    if x.strip()
]
HOMEPOD_NAME = os.getenv("STACKCHAN_HOMEPOD_NAME", "客厅").strip()
HOMEPOD_VOLUME = float(os.getenv("STACKCHAN_HOMEPOD_VOLUME", "60"))
HOMEPOD_LIPSYNC_DELAY_S = float(os.getenv("STACKCHAN_HOMEPOD_LIPSYNC_DELAY_S", "1.75"))
SAMPLE_RATE = 44100
CHANNELS = 2
SAMPLE_WIDTH = 2  # 16-bit signed LE

OUTPUT_MODES = {
    "hybrid":  "混合模式（早报+英语+Siri走HomePod，日常闲聊走自带喇叭）",
    "homepod": "全走 HomePod",
    "builtin": "全走 StackChan 自带喇叭",
}
OUTPUT_ALIASES = {
    "hybrid": "hybrid", "mix": "hybrid", "auto": "hybrid", "混合": "hybrid", "混合模式": "hybrid", "自动": "hybrid",
    "homepod": "homepod", "airplay": "homepod", "音箱": "homepod", "全走homepod": "homepod",
    "builtin": "builtin", "local": "builtin", "stackchan": "builtin", "自带": "builtin", "自带喇叭": "builtin", "小喇叭": "builtin",
}

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])|(?<=\.)(?=\s|$)")
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[，,、：:])")
_SECTION_CUE_RE = re.compile(
    r"^(?:AI|人工智能|科技|财经|金融|宏观|股市|教育|育儿|亲子|天气|穿衣|出行|"
    r"接下来|下面|再来看|再说说|另外|此外|最后|第一|第二|第三)",
    re.IGNORECASE,
)


def resolve_output_mode(raw: str) -> str | None:
    key = raw.strip().lower()
    if key in OUTPUT_ALIASES:
        return OUTPUT_ALIASES[key]
    for alias, mode in OUTPUT_ALIASES.items():
        if alias in key:
            return mode
    return None


def get_audio_output_mode() -> str:
    try:
        saved = AUDIO_OUTPUT_FILE.read_text(encoding="utf-8").strip().lower()
        if saved in OUTPUT_MODES:
            return saved
    except Exception:
        pass
    return "hybrid"


def resolve_target(raw: str) -> str | None:
    key = raw.strip().lower().replace(" ", "")
    if key in TARGET_ALIASES:
        return TARGET_ALIASES[key]
    for alias in sorted(TARGET_ALIASES.keys(), key=len, reverse=True):
        if alias in key:
            return TARGET_ALIASES[alias]
    return None


def get_homepod_target() -> str:
    try:
        saved = HOMEPOD_TARGET_FILE.read_text(encoding="utf-8").strip().lower()
        if saved in HOMEPOD_TARGETS:
            return saved
    except Exception:
        pass
    return "living"


def set_homepod_target(target: str) -> dict[str, Any]:
    resolved = resolve_target(target)
    if not resolved:
        raise ValueError(f"Unknown HomePod target: {target!r}")
    HOMEPOD_TARGET_FILE.parent.mkdir(parents=True, exist_ok=True)
    HOMEPOD_TARGET_FILE.write_text(resolved, encoding="utf-8")
    if get_audio_output_mode() == "builtin":
        AUDIO_OUTPUT_FILE.write_text("hybrid", encoding="utf-8")
    return get_audio_output_info()


def set_audio_output_mode(mode: str, *, target: str | None = None) -> dict[str, Any]:
    changed = False
    if target:
        set_homepod_target(target)
        changed = True
    if mode:
        # Allow shorthand like `stackchan-audio bedroom` or `stackchan-audio living2`
        t_res = resolve_target(mode)
        m_res = resolve_output_mode(mode)
        if m_res:
            AUDIO_OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
            AUDIO_OUTPUT_FILE.write_text(m_res, encoding="utf-8")
            changed = True
        elif t_res:
            set_homepod_target(t_res)
            changed = True
        else:
            raise ValueError(f"Unknown audio output or target: {mode!r}")
    if not changed:
        raise ValueError("Missing output or target")
    return get_audio_output_info()


def get_audio_output_info() -> dict[str, Any]:
    mode = get_audio_output_mode()
    tid = get_homepod_target()
    tinfo = HOMEPOD_TARGETS[tid]
    return {
        "output": mode,
        "label": OUTPUT_MODES[mode],
        "target": tid,
        "homepod_name": tinfo["name"],
        "homepod_id": tinfo["id"],
        "targets": [{"id": k, "name": v["name"], "active": k == tid} for k, v in HOMEPOD_TARGETS.items()],
    }


def _split_chunks(text: str, *, min_chunk: int = 10, max_chunk: int = 62) -> list[tuple[str, float]]:
    """Split text into (chunk_text, pause_after_s) matching the gateway breathing cadence."""
    paragraphs = [re.sub(r"[ \t]+", " ", p).strip() for p in re.split(r"\n+", text.strip()) if p.strip()]
    if not paragraphs:
        return []

    chunks: list[tuple[str, float]] = []
    for p_idx, para in enumerate(paragraphs):
        raw_parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(para) if p and p.strip()] or [para]
        expanded: list[tuple[str, float]] = []
        for part in raw_parts:
            if len(part) <= max_chunk:
                expanded.append((part, 0.52))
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
                expanded.append((s_txt, 0.52 if s_idx == len(sub) - 1 else 0.22))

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
            merged[-1] = (last_txt, 1.05)
        chunks.extend(merged)

    for idx in range(len(chunks) - 1):
        txt, pause_s = chunks[idx]
        if _SECTION_CUE_RE.match(chunks[idx + 1][0]) and pause_s < 1.05:
            chunks[idx] = (txt, 1.05)
    if chunks:
        chunks[-1] = (chunks[-1][0], 0.0)
    return chunks


def _trim_stereo_pcm(pcm: bytes, *, threshold: int = 240, keep_head_ms: int = 50, keep_tail_ms: int = 160) -> bytes:
    """Trim dead silence from 44.1 kHz stereo 16-bit PCM while keeping natural breath tail."""
    frame_bytes = CHANNELS * SAMPLE_WIDTH
    n_frames = len(pcm) // frame_bytes
    if n_frames < 1000:
        return pcm
    step_frames = 441  # 10 ms at 44.1 kHz
    first = 0
    for idx in range(0, n_frames, step_frames):
        seg = pcm[idx * frame_bytes : min(n_frames, idx + step_frames) * frame_bytes]
        vals = struct.unpack(f"<{len(seg) // 2}h", seg)
        if vals and max(abs(v) for v in vals) >= threshold:
            first = idx
            break
    last = n_frames
    for idx in range(n_frames, 0, -step_frames):
        seg = pcm[max(0, idx - step_frames) * frame_bytes : idx * frame_bytes]
        vals = struct.unpack(f"<{len(seg) // 2}h", seg)
        if vals and max(abs(v) for v in vals) >= threshold:
            last = idx
            break
    if last <= first:
        return pcm
    pad_head = int(SAMPLE_RATE * keep_head_ms / 1000)
    pad_tail = int(SAMPLE_RATE * keep_tail_ms / 1000)
    start = max(0, first - pad_head)
    end = min(n_frames, last + pad_tail)
    return pcm[start * frame_bytes : end * frame_bytes]


async def _synth_hifi_chunk(text: str, voice: str, rate: str) -> bytes:
    """Synthesize a sentence via Edge TTS -> Hi-Fi 44.1 kHz stereo 16-bit PCM for HomePod."""
    comm = edge_tts.Communicate(text=text, voice=voice, rate=rate or "+0%")
    mp3_buf = bytearray()
    async for ch in comm.stream():
        if ch.get("type") == "audio":
            mp3_buf.extend(ch["data"])
    if not mp3_buf:
        raise RuntimeError("edge_tts returned empty audio for HomePod")

    ffmpeg_bin = "/opt/homebrew/bin/ffmpeg" if Path("/opt/homebrew/bin/ffmpeg").is_file() else "ffmpeg"
    proc = await asyncio.create_subprocess_exec(
        ffmpeg_bin, "-hide_banner", "-loglevel", "error",
        "-f", "mp3", "-i", "pipe:0",
        "-f", "s16le", "-acodec", "pcm_s16le", "-ac", str(CHANNELS), "-ar", str(SAMPLE_RATE),
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    pcm, err = await asyncio.wait_for(proc.communicate(bytes(mp3_buf)), timeout=25.0)
    if proc.returncode != 0 or not pcm:
        raise RuntimeError(f"ffmpeg hifi decode failed rc={proc.returncode}: {err.decode(errors='replace')[:200]}")
    return _trim_stereo_pcm(pcm)


def _build_chunk_lipsync_steps(text: str, duration_ms: int) -> list[dict[str, Any]]:
    usable_ms = max(120, duration_ms - 80)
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
            raw_steps.append((vowel_cycle[idx % len(vowel_cycle)], 175 if ord(ch) > 127 else 95))
            idx += 1
        if len(raw_steps) >= 180:
            break
    if not raw_steps:
        return [{"shape": "closed", "duration_ms": max(80, duration_ms)}]
    raw_total = sum(d for _, d in raw_steps) or 1
    scale = usable_ms / raw_total
    steps = [
        {"shape": shape, "duration_ms": max(60, min(420, int(round(dur * scale))))}
        for shape, dur in raw_steps
    ]
    steps.append({"shape": "closed", "duration_ms": 80})
    return steps


class HomePodStreamer:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._cached_configs: dict[str, tuple[Any, float]] = {}

    @staticmethod
    def _to_raop_config(dev: Any) -> AppleTV:
        """Strip Companion/MRP services to a pure RAOP config (0ms connect & 0ms set_volume)."""
        svc = dev.get_service(Protocol.RAOP) or dev.get_service(Protocol.AirPlay)
        if svc is None:
            return dev
        raop_cfg = AppleTV(dev.address, dev.name)
        raop_cfg.add_service(
            ManualService(
                svc.identifier,
                Protocol.RAOP,
                svc.port,
                properties=dict(svc.properties or {}),
            )
        )
        return raop_cfg

    async def _discover(self, force: bool = False, target_key: str | None = None) -> tuple[Any, str]:
        tid = target_key or get_homepod_target()
        tinfo = HOMEPOD_TARGETS.get(tid, HOMEPOD_TARGETS["living"])
        t_id = tinfo["id"]
        t_name = tinfo["name"]

        cached = self._cached_configs.get(tid)
        if not force and cached is not None and (time.monotonic() - cached[1]) < 300.0:
            return cached[0], t_name

        loop = asyncio.get_running_loop()
        found = await pyatv.scan(loop, identifier=t_id, timeout=3)
        if found:
            cfg = self._to_raop_config(found[0])
            self._cached_configs[tid] = (cfg, time.monotonic())
            logger.info("Discovered HomePod [%s] %s (%s) [pure-RAOP]", tid, found[0].name, found[0].address)
            return cfg, found[0].name

        # Fallback: full scan by room name
        found = await pyatv.scan(loop, timeout=4)
        for dev in found:
            if dev.name == t_name or (t_name and t_name in dev.name):
                cfg = self._to_raop_config(dev)
                self._cached_configs[tid] = (cfg, time.monotonic())
                logger.info("Discovered HomePod by name [%s] %s (%s) [pure-RAOP]", tid, dev.name, dev.address)
                return cfg, dev.name
        raise RuntimeError(f"HomePod '{t_name}' ({tid}) not found on LAN")

    async def speak(
        self,
        text: str,
        *,
        speaker_name: str | None = None,
        rate: str = "+0%",
        target_key: str | None = None,
        on_mouth_sequence: Callable[[list[dict[str, Any]]], Awaitable[Any]] | None = None,
    ) -> dict[str, Any]:
        """Synthesize Hi-Fi audio in parallel with discovery, stream via pure RAOP, and sync StackChan's mouth."""
        voice = (speaker_name or os.getenv("STACKCHAN_EDGE_TTS_DEFAULT_VOICE") or "zh-CN-XiaoxiaoNeural").strip()
        chunks = _split_chunks(text)
        if not chunks:
            return {"ok": True, "output": "homepod", "chunks": 0, "total_duration_ms": 0}

        t0 = time.monotonic()
        sem = asyncio.Semaphore(3)

        async def _guarded(txt: str) -> bytes:
            async with sem:
                return await _synth_hifi_chunk(txt, voice=voice, rate=rate)

        # Overlap HomePod discovery with Edge TTS synthesis (saves cold-discovery time)
        discover_task = asyncio.create_task(self._discover(target_key=target_key))
        pcm_list = await asyncio.gather(*(_guarded(txt) for txt, _ in chunks))

        # Assemble single gapless Hi-Fi WAV + exact lip-sync timeline
        bytes_per_sec = SAMPLE_RATE * CHANNELS * SAMPLE_WIDTH
        wav_pcm = bytearray()
        # Tiny 180ms lead-in silence so HomePod amp wakes cleanly without clipping first syllable
        wav_pcm.extend(b"\x00" * int(bytes_per_sec * 0.18))
        timeline: list[tuple[float, str, int]] = []  # (start_s, chunk_text, dur_ms)
        cursor_s = 0.18

        for (txt, pause_s), pcm in zip(chunks, pcm_list):
            dur_s = len(pcm) / bytes_per_sec
            timeline.append((cursor_s, txt, int(round(dur_s * 1000))))
            wav_pcm.extend(pcm)
            cursor_s += dur_s
            if pause_s > 0:
                wav_pcm.extend(b"\x00" * int(bytes_per_sec * pause_s))
                cursor_s += pause_s

        # 250ms clean trailing silence
        wav_pcm.extend(b"\x00" * int(bytes_per_sec * 0.25))
        total_audio_ms = int(round((len(wav_pcm) / bytes_per_sec) * 1000))

        wav_buf = io.BytesIO()
        with wave.open(wav_buf, "wb") as wf:
            wf.setnchannels(CHANNELS)
            wf.setsampwidth(SAMPLE_WIDTH)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(wav_pcm)
        wav_buf.seek(0)
        synth_ms = int((time.monotonic() - t0) * 1000)

        async def _drive_lipsync(stream_t0: float) -> None:
            if on_mouth_sequence is None:
                return
            for start_s, txt, dur_ms in timeline:
                target_t = stream_t0 + HOMEPOD_LIPSYNC_DELAY_S + start_s
                wait_s = target_t - time.monotonic()
                if wait_s > 0:
                    await asyncio.sleep(wait_s)
                steps = _build_chunk_lipsync_steps(txt, dur_ms)
                try:
                    await on_mouth_sequence(steps)
                except Exception:
                    pass

        async with self._lock:
            atv = None
            lipsync_task: asyncio.Task[Any] | None = None
            dev_name = HOMEPOD_NAME
            try:
                cfg, dev_name = await discover_task
                loop = asyncio.get_running_loop()
                try:
                    atv = await pyatv.connect(cfg, loop)
                except Exception:
                    # Retry once with fresh mDNS scan in case DHCP IP changed
                    cfg, dev_name = await self._discover(force=True, target_key=target_key)
                    atv = await pyatv.connect(cfg, loop)

                # Instant 0ms RAOP volume setting (avoids MRP 5-second timeout!)
                await atv.audio.set_volume(HOMEPOD_VOLUME)

                stream_t0 = time.monotonic()
                if on_mouth_sequence is not None:
                    lipsync_task = asyncio.create_task(_drive_lipsync(stream_t0))
                await atv.stream.stream_file(wav_buf)
            finally:
                if not discover_task.done():
                    discover_task.cancel()
                if lipsync_task is not None and not lipsync_task.done():
                    lipsync_task.cancel()
                    try:
                        await lipsync_task
                    except asyncio.CancelledError:
                        pass
                if atv is not None:
                    try:
                        atv.close()
                    except Exception:
                        pass

        elapsed_ms = int((time.monotonic() - t0) * 1000)
        logger.info(
            "HomePod speak ok: device=%s chunks=%d synth_ms=%d audio_ms=%d elapsed_ms=%d voice=%s",
            dev_name, len(chunks), synth_ms, total_audio_ms, elapsed_ms, voice,
        )
        return {
            "ok": True,
            "output": "homepod",
            "device": dev_name,
            "chunks": len(chunks),
            "synth_ms": synth_ms,
            "total_duration_ms": total_audio_ms,
            "total_elapsed_ms": elapsed_ms,
        }
