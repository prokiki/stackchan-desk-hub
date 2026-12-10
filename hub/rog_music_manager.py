"""ROG Eye (GC21-Audio) music beat lighting & optional sway engine for StackChan Hub.

Subscribes to the 20 Hz 3-band FFT + beat onset SSE stream from RogVisionAgent on Mac mini M5
(`http://192.168.1.101:8771/audio/events`) and drives StackChan's 12-LED RGB base ring via
single-shot `set_leds` calls (~12 Hz max) without blocking StackChan's onboard mic!
"""

from __future__ import annotations

import asyncio
import colorsys
import json
import logging
import math
import os
import time
from typing import Any, Awaitable, Callable

import httpx

logger = logging.getLogger("rog_music")

DEFAULT_AGENT_URL = os.getenv("ROG_VISION_AGENT_URL", "http://192.168.1.101:8771").rstrip("/")
NUM_LEDS = 12

CallToolFn = Callable[[str, dict[str, Any] | None], Awaitable[dict[str, Any]]]
BusyFn = Callable[[], bool]


def _hsv_rgb(h: float, s: float, v: float) -> list[int]:
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, max(0.0, min(1.0, s)), max(0.0, min(1.0, v)))
    return [int(round(r * 255)), int(round(g * 255)), int(round(b * 255))]


class RogMusicManager:
    def __init__(
        self,
        call_tool: CallToolFn,
        is_busy: BusyFn | None = None,
        agent_url: str | None = None,
    ) -> None:
        self._call_tool = call_tool
        self._is_busy = is_busy or (lambda: False)
        self.agent_url = (agent_url or DEFAULT_AGENT_URL).rstrip("/")

        self._sse_task: asyncio.Task[Any] | None = None
        self._led_task: asyncio.Task[Any] | None = None
        self._pending_colors: list[list[int]] | None = None

        # Configurable parameters
        self.mode: str = "neon"          # neon | cyber | vu | warm
        self.brightness: float = 0.85    # 0.1 .. 1.0
        self.sensitivity: float = 1.0    # 0.3 .. 3.0
        self.noise_floor: float = 0.004  # RMS below this counts as silence
        self.min_led_interval_s: float = 0.085  # ~12 Hz LED refresh cap
        self.silence_off_s: float = 2.5

        # Live runtime state
        self._running: bool = False
        self._started_at: float | None = None
        self._last_error: str | None = None
        self._mic_info: dict[str, Any] = {}
        self._phase: float = 0.0
        self._beat_flash: float = 0.0
        self._peak_env: float = 0.03
        self._last_sound_ts: float = 0.0
        self._last_led_ts: float = 0.0
        self._is_dark: bool = True
        self._beat_count: int = 0
        self._latest_audio: dict[str, Any] = {"rms": 0.0, "bass": 0.0, "mid": 0.0, "high": 0.0, "beat": False}

    @property
    def running(self) -> bool:
        return self._running and self._sse_task is not None and not self._sse_task.done()

    def status(self) -> dict[str, Any]:
        now = time.time()
        return {
            "ok": True,
            "running": self.running,
            "agent_url": self.agent_url,
            "mic": self._mic_info or {"preferred": "GC21-Audio (Mac mini M5)"},
            "config": {
                "mode": self.mode,
                "brightness": round(self.brightness, 2),
                "sensitivity": round(self.sensitivity, 2),
                "noise_floor": self.noise_floor,
            },
            "live": {
                **self._latest_audio,
                "beat_count": self._beat_count,
                "peak_env": round(self._peak_env, 4),
                "active_light": not self._is_dark,
            },
            "uptime_s": round(now - self._started_at, 1) if (self.running and self._started_at) else 0.0,
            "last_error": self._last_error,
        }

    def _apply_config(self, opts: dict[str, Any]) -> None:
        if "agent_url" in opts and opts["agent_url"]:
            self.agent_url = str(opts["agent_url"]).rstrip("/")
        if "mode" in opts and str(opts["mode"]).strip().lower() in ("neon", "cyber", "vu", "warm"):
            self.mode = str(opts["mode"]).strip().lower()
        if "brightness" in opts:
            self.brightness = max(0.1, min(1.0, float(opts["brightness"])))
        if "sensitivity" in opts:
            self.sensitivity = max(0.3, min(3.0, float(opts["sensitivity"])))
        if "noise_floor" in opts:
            self.noise_floor = max(0.0005, min(0.05, float(opts["noise_floor"])))

    def update_config(self, opts: dict[str, Any]) -> dict[str, Any]:
        self._apply_config(opts)
        return self.status()

    async def start(self, opts: dict[str, Any] | None = None) -> dict[str, Any]:
        opts = opts or {}
        self._apply_config(opts)

        if self.running:
            return {"ok": True, "already_running": True, **self.status()}

        self._last_error = None
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.post(f"{self.agent_url}/audio/start")
                data = r.json()
        except Exception as exc:
            self._last_error = f"Cannot reach RogVisionAgent audio at {self.agent_url}: {exc}"
            return {"ok": False, "error": self._last_error}

        if not data.get("ok"):
            self._last_error = str(data.get("error", "Remote audio start failed"))
            return {"ok": False, "error": self._last_error, "remote": data}

        self._mic_info = {
            "name": data.get("mic", "GC21-Audio"),
            "sample_rate": data.get("sample_rate", 48000),
            "auth": data.get("auth", "authorized"),
            "host": self.agent_url,
        }
        self._running = True
        self._started_at = time.time()
        self._beat_count = 0
        self._peak_env = 0.03
        self._beat_flash = 0.0
        self._is_dark = False
        self._sse_task = asyncio.create_task(self._sse_loop())
        logger.info("ROG Eye music beat lights started (mode=%s, mic=%s)", self.mode, self._mic_info)
        return self.status()

    async def stop(self) -> dict[str, Any]:
        self._running = False
        for task in (self._sse_task, self._led_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._sse_task = None
        self._led_task = None
        self._pending_colors = None

        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                await client.post(f"{self.agent_url}/audio/stop")
        except Exception:
            pass

        try:
            await self._call_tool("clear_leds", {})
        except Exception:
            pass
        self._is_dark = True
        logger.info("ROG Eye music beat lights stopped")
        return self.status()

    async def _sse_loop(self) -> None:
        while self._running:
            try:
                timeout = httpx.Timeout(connect=5.0, read=None, write=5.0, pool=5.0)
                async with httpx.AsyncClient(timeout=timeout) as client:
                    async with client.stream("GET", f"{self.agent_url}/audio/events") as resp:
                        if resp.status_code != 200:
                            self._last_error = f"Audio SSE HTTP {resp.status_code}"
                            await asyncio.sleep(2.0)
                            continue
                        self._last_error = None
                        async for line in resp.aiter_lines():
                            if not self._running:
                                break
                            if not line.startswith("data: "):
                                continue
                            try:
                                msg = json.loads(line[6:])
                            except json.JSONDecodeError:
                                continue
                            self._on_audio(msg)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = f"Audio SSE reconnecting: {exc}"
                logger.warning("ROG music SSE interrupted: %s", exc)
                await asyncio.sleep(2.0)

    def _on_audio(self, msg: dict[str, Any]) -> None:
        now = time.time()
        rms = float(msg.get("rms", 0.0)) * self.sensitivity
        bass = float(msg.get("bass", 0.0)) * self.sensitivity
        mid = float(msg.get("mid", 0.0)) * self.sensitivity
        high = float(msg.get("high", 0.0)) * self.sensitivity
        is_beat = bool(msg.get("beat", False))

        self._latest_audio = {
            "rms": round(rms, 4),
            "bass": round(bass, 4),
            "mid": round(mid, 4),
            "high": round(high, 4),
            "beat": is_beat,
        }

        if is_beat and rms >= self.noise_floor:
            self._beat_count += 1
            self._beat_flash = 1.0
            self._phase = (self._phase + 0.14) % 1.0
        else:
            self._beat_flash *= 0.72

        if rms >= self.noise_floor:
            self._last_sound_ts = now
            self._peak_env = max(rms, self._peak_env * 0.985, 0.02)
        else:
            self._peak_env = max(self._peak_env * 0.99, 0.02)

        if self._is_busy():
            return

        if (now - self._last_led_ts) < self.min_led_interval_s:
            return
        self._last_led_ts = now

        # Auto-dim to off after silence
        if self._last_sound_ts == 0.0 or (now - self._last_sound_ts) > self.silence_off_s:
            if not self._is_dark:
                self._is_dark = True
                self._queue_leds([[0, 0, 0]] * NUM_LEDS)
            return

        self._is_dark = False
        level = min(1.0, rms / max(self._peak_env, 0.02))
        bass_n = min(1.0, bass / max(self._peak_env * 0.85, 0.015))
        high_n = min(1.0, high / max(self._peak_env * 0.45, 0.01))

        # Advance ring flow phase with music energy
        self._phase = (self._phase + 0.018 + 0.055 * level) % 1.0
        colors = self._render_ring(level, bass_n, high_n)
        self._queue_leds(colors)

    def _render_ring(self, level: float, bass_n: float, high_n: float) -> list[list[int]]:
        br = self.brightness
        flash = self._beat_flash
        colors: list[list[int]] = []

        if self.mode == "vu":
            # Symmetric 6-pair level meter around the 12-LED base ring
            lit_pairs = int(round(max(1.0, min(6.0, (level * 0.75 + flash * 0.35) * 6.0))))
            colors = [[0, 0, 0]] * NUM_LEDS
            for step in range(lit_pairs):
                # Green -> Cyan -> Gold -> Magenta as level climbs
                hue = (0.38 - step * 0.075) % 1.0
                val = br * (0.45 + 0.55 * min(1.0, level + flash * 0.4))
                rgb = _hsv_rgb(hue, 0.95, val)
                colors[step] = rgb
                colors[(NUM_LEDS - 1 - step) % NUM_LEDS] = rgb
            return colors

        if self.mode == "cyber":
            for i in range(NUM_LEDS):
                wave = 0.5 + 0.5 * math.sin(2.0 * math.pi * (i / NUM_LEDS + self._phase))
                # Cyan base (0.53) shifting to electric magenta (0.86) on bass/beat
                blend = min(1.0, bass_n * 0.65 + flash * 0.7)
                hue = 0.53 + (0.86 - 0.53) * blend * wave
                val = br * (0.14 + 0.46 * level * wave + 0.40 * flash)
                colors.append(_hsv_rgb(hue, 0.95, min(1.0, val)))
            return colors

        if self.mode == "warm":
            for i in range(NUM_LEDS):
                wave = 0.5 + 0.5 * math.sin(2.0 * math.pi * (i / NUM_LEDS + self._phase * 0.6))
                hue = 0.04 + 0.07 * wave + 0.03 * high_n  # warm coral -> amber gold
                val = br * (0.12 + 0.50 * level * (0.5 + 0.5 * wave) + 0.38 * flash)
                colors.append(_hsv_rgb(hue, 0.90, min(1.0, val)))
            return colors

        # Default: "neon" flowing spectrum ring with crisp beat punch
        for i in range(NUM_LEDS):
            hue = (self._phase + i / NUM_LEDS) % 1.0
            sat = max(0.65, 1.0 - 0.30 * flash)
            val = br * (0.14 + 0.48 * level + 0.38 * flash)
            colors.append(_hsv_rgb(hue, sat, min(1.0, val)))
        return colors

    def _queue_leds(self, colors: list[list[int]]) -> None:
        self._pending_colors = colors
        if self._led_task is None or self._led_task.done():
            self._led_task = asyncio.create_task(self._drain_leds())

    async def _drain_leds(self) -> None:
        while self._pending_colors is not None:
            colors = self._pending_colors
            self._pending_colors = None
            try:
                await self._call_tool("set_leds", {"colors": colors})
            except Exception as exc:
                logger.debug("ROG music set_leds error: %s", exc)
