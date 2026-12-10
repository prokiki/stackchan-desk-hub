"""ROG Eye (GC21) vision manager for StackChan Hub.

Connects to the native Apple Vision ANE agent (`RogVisionAgent.app`, default http://192.168.1.101:8771
on Mac mini M5 where ROG Eye is plugged in) over LAN SSE + HTTP:
  1. Real-time face tracking (10 Hz ANE face detection -> smooth StackChan head servo tracking)
  2. Presence-based welcome greeting (detects arrival after absence, avoids DND 23:00-07:00 & voice convo)
  3. Zero-conflict 1080p JPEG snapshots (uses live stream buffer when tracking, or on-demand capture)
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

logger = logging.getLogger("rog_vision")

HUB_DIR = Path(str(Path(__file__).resolve().parent))
DEFAULT_PHOTO_PATH = HUB_DIR / "logs" / "rog_latest.jpg"
DEFAULT_AGENT_URL = os.getenv("ROG_VISION_AGENT_URL", "http://192.168.1.101:8771").rstrip("/")

CallToolFn = Callable[[str, dict[str, Any] | None], Awaitable[dict[str, Any]]]
BusyFn = Callable[[], bool]


def _clamp(val: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, val))


def _in_quiet_hours() -> bool:
    hour = datetime.now().hour
    return hour >= 23 or hour < 7


def _greeting_text() -> str:
    hour = datetime.now().hour
    if 7 <= hour < 12:
        return "早上好呀，欢迎回到桌前！"
    if 12 <= hour < 14:
        return "中午好，准备继续忙啦？"
    if 14 <= hour < 18:
        return "下午好，我一直都在看着你哦。"
    return "晚上好，欢迎回来！"


class RogVisionManager:
    def __init__(
        self,
        call_tool: CallToolFn,
        is_voice_busy: BusyFn | None = None,
        agent_url: str | None = None,
    ) -> None:
        self._call_tool = call_tool
        self._is_voice_busy = is_voice_busy or (lambda: False)
        self.agent_url = (agent_url or DEFAULT_AGENT_URL).rstrip("/")

        self._sse_task: asyncio.Task[Any] | None = None
        self._move_task: asyncio.Task[Any] | None = None
        self._greet_task: asyncio.Task[Any] | None = None
        self._health_task: asyncio.Task[Any] | None = None
        self._pending_move: dict[str, Any] | None = None

        # Configurable tracking & greeting parameters
        self.flip_yaw: bool = False
        self.flip_pitch: bool = True
        self.yaw_offset: int = 0
        self.yaw_span: float = 80.0
        self.yaw_limit: int = 60
        self.pitch_center: int = 28
        self.pitch_span: float = 32.0
        self.pitch_min: int = 12
        self.pitch_max: int = 50
        self.ema_alpha: float = 0.35
        self.deadzone_deg: int = 3
        self.min_move_interval_s: float = 0.14
        self.servo_speed: int = 90
        self.recenter_after_s: float = 8.0

        self.greet_enabled: bool = True
        self.greet_on_start: bool = False
        self.absence_for_greet_s: float = 180.0
        self.greet_cooldown_s: float = 600.0
        self.presence_confirm_s: float = 0.9

        # Health guardian: sedentary & too-close posture alerts
        self.sedentary_enabled: bool = True
        self.sedentary_limit_s: float = 30.0 * 60.0       # 30 minutes continuous sitting
        self.sedentary_repeat_s: float = 15.0 * 60.0      # repeat every 15 min if still sitting
        self.break_reset_s: float = 120.0                 # 2 min away resets sitting timer

        self.posture_enabled: bool = True
        self.too_close_face_h: float = 0.72               # normalized face height >= 72% of 1080p frame
        self.baseline_face_h: float | None = None
        self.too_close_hold_s: float = 6.0                # must stay too close for 6s continuously
        self.too_close_cooldown_s: float = 300.0          # 5 min cooldown between posture alerts

        # Live runtime state
        self._running: bool = False
        self._camera_info: dict[str, Any] = {}
        self._smooth_cx: float | None = None
        self._smooth_cy: float | None = None
        self._smooth_face_h: float | None = None
        self._last_sent_yaw: int | None = None
        self._last_sent_pitch: int | None = None
        self._last_move_ts: float = 0.0
        self._last_face_ts: float = 0.0
        self._last_frame_ts: float = 0.0
        self._first_face_streak_ts: float | None = None
        self._absent_since_ts: float | None = None
        self._centered: bool = True
        self._was_absent_long: bool = False
        self._last_greet_ts: float = 0.0
        self._greet_count: int = 0
        self._faces_count: int = 0
        self._last_error: str | None = None
        self._started_at: float | None = None

        # Health tracking runtime state
        self._seated_seconds: float = 0.0
        self._today_seated_seconds: float = 0.0
        self._today_date: str = datetime.now().strftime("%Y-%m-%d")
        self._last_sedentary_alert_ts: float = 0.0
        self._sedentary_alert_count: int = 0
        self._too_close_since_ts: float | None = None
        self._last_posture_alert_ts: float = 0.0
        self._posture_alert_count: int = 0

    @property
    def running(self) -> bool:
        return self._running and self._sse_task is not None and not self._sse_task.done()

    def status(self) -> dict[str, Any]:
        now = time.time()
        return {
            "ok": True,
            "running": self.running,
            "agent_url": self.agent_url,
            "camera": self._camera_info or {"preferred": "GC21 (Mac mini M5)"},
            "faces": self._faces_count if self.running else 0,
            "face_center": (
                {"cx": round(self._smooth_cx, 4), "cy": round(self._smooth_cy, 4)}
                if (self.running and self._faces_count > 0 and self._smooth_cx is not None and self._smooth_cy is not None)
                else None
            ),
            "target_angles": (
                {"yaw": self._last_sent_yaw, "pitch": self._last_sent_pitch}
                if self._last_sent_yaw is not None
                else None
            ),
            "config": {
                "flip_yaw": self.flip_yaw,
                "flip_pitch": self.flip_pitch,
                "yaw_offset": self.yaw_offset,
                "yaw_limit": self.yaw_limit,
                "pitch_center": self.pitch_center,
                "pitch_range": [self.pitch_min, self.pitch_max],
                "deadzone_deg": self.deadzone_deg,
                "servo_speed": self.servo_speed,
                "greet_enabled": self.greet_enabled,
                "absence_for_greet_s": self.absence_for_greet_s,
                "greet_cooldown_s": self.greet_cooldown_s,
            },
            "greet": {
                "count": self._greet_count,
                "last_greet_ago_s": round(now - self._last_greet_ts, 1) if self._last_greet_ts > 0 else None,
                "quiet_hours": _in_quiet_hours(),
            },
            "health": {
                "sedentary_enabled": self.sedentary_enabled,
                "seated_minutes": round(self._seated_seconds / 60.0, 1),
                "limit_minutes": round(self.sedentary_limit_s / 60.0, 1),
                "break_reset_s": self.break_reset_s,
                "today_seated_minutes": round(self._today_seated_seconds / 60.0, 1),
                "sedentary_alerts": self._sedentary_alert_count,
                "posture_enabled": self.posture_enabled,
                "current_face_h": round(self._smooth_face_h, 4) if (self.running and self._faces_count > 0 and self._smooth_face_h is not None) else None,
                "baseline_face_h": round(self.baseline_face_h, 4) if self.baseline_face_h is not None else None,
                "too_close_threshold": round(self.too_close_face_h, 4),
                "too_close_hold_s": self.too_close_hold_s,
                "is_too_close": bool(self._too_close_since_ts is not None),
                "posture_alerts": self._posture_alert_count,
            },
            "uptime_s": round(now - self._started_at, 1) if (self.running and self._started_at) else 0.0,
            "last_error": self._last_error,
        }

    def _apply_config(self, opts: dict[str, Any]) -> None:
        if "agent_url" in opts and opts["agent_url"]:
            self.agent_url = str(opts["agent_url"]).rstrip("/")
        if "flip_yaw" in opts:
            self.flip_yaw = bool(opts["flip_yaw"])
        if "flip_pitch" in opts:
            self.flip_pitch = bool(opts["flip_pitch"])
        if "yaw_offset" in opts:
            self.yaw_offset = _clamp(int(opts["yaw_offset"]), -60, 60)
        if "yaw_span" in opts:
            self.yaw_span = max(20.0, min(140.0, float(opts["yaw_span"])))
        if "yaw_limit" in opts:
            self.yaw_limit = _clamp(int(opts["yaw_limit"]), 15, 85)
        if "pitch_center" in opts:
            self.pitch_center = _clamp(int(opts["pitch_center"]), 15, 65)
        if "pitch_span" in opts:
            self.pitch_span = max(10.0, min(60.0, float(opts["pitch_span"])))
        if "deadzone_deg" in opts:
            self.deadzone_deg = _clamp(int(opts["deadzone_deg"]), 1, 15)
        if "servo_speed" in opts:
            self.servo_speed = _clamp(int(opts["servo_speed"]), 30, 200)
        if "greet_enabled" in opts:
            self.greet_enabled = bool(opts["greet_enabled"])
        elif "greet" in opts:
            self.greet_enabled = bool(opts["greet"])
        if "greet_on_start" in opts:
            self.greet_on_start = bool(opts["greet_on_start"])
        if "absence_for_greet_s" in opts:
            self.absence_for_greet_s = max(5.0, float(opts["absence_for_greet_s"]))
        if "greet_cooldown_s" in opts:
            self.greet_cooldown_s = max(10.0, float(opts["greet_cooldown_s"]))
        if "sedentary_enabled" in opts:
            self.sedentary_enabled = bool(opts["sedentary_enabled"])
        if "sedentary_limit_min" in opts:
            self.sedentary_limit_s = max(1.0, float(opts["sedentary_limit_min"])) * 60.0
        if "sedentary_repeat_min" in opts:
            self.sedentary_repeat_s = max(1.0, float(opts["sedentary_repeat_min"])) * 60.0
        if "break_reset_s" in opts:
            self.break_reset_s = max(10.0, float(opts["break_reset_s"]))
        if "posture_enabled" in opts:
            self.posture_enabled = bool(opts["posture_enabled"])
        if "too_close_face_h" in opts:
            self.too_close_face_h = max(0.18, min(0.92, float(opts["too_close_face_h"])))
        if "too_close_hold_s" in opts:
            self.too_close_hold_s = max(1.5, min(30.0, float(opts["too_close_hold_s"])))
        if "too_close_cooldown_s" in opts:
            self.too_close_cooldown_s = max(15.0, float(opts["too_close_cooldown_s"]))

    def update_config(self, opts: dict[str, Any]) -> dict[str, Any]:
        self._apply_config(opts)
        # Reset last sent angles so next frame immediately applies new offset/flip
        self._last_sent_yaw = None
        self._last_sent_pitch = None
        return self.status()

    async def start(self, opts: dict[str, Any] | None = None) -> dict[str, Any]:
        opts = opts or {}
        self._apply_config(opts)

        if self.running:
            if opts.get("greet_on_start"):
                self._was_absent_long = True
            return {"ok": True, "already_running": True, **self.status()}

        self._last_error = None
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.post(f"{self.agent_url}/start")
                data = r.json()
        except Exception as exc:
            self._last_error = f"Cannot reach RogVisionAgent at {self.agent_url}: {exc}"
            return {"ok": False, "error": self._last_error}

        if not data.get("ok"):
            self._last_error = str(data.get("error", "Remote camera start failed"))
            return {"ok": False, "error": self._last_error, "remote": data}

        self._camera_info = {
            "name": data.get("camera", "GC21 Video"),
            "width": data.get("width", 1920),
            "height": data.get("height", 1080),
            "auth": data.get("auth", "authorized"),
            "host": self.agent_url,
        }
        self._smooth_cx = None
        self._smooth_cy = None
        self._smooth_face_h = None
        self._faces_count = 0
        self._last_frame_ts = time.time()
        self._too_close_since_ts = None
        self._first_face_streak_ts = None
        self._absent_since_ts = time.time()
        self._was_absent_long = bool(self.greet_on_start)
        self._centered = True
        self._running = True
        self._started_at = time.time()

        self._sse_task = asyncio.create_task(self._sse_loop())
        logger.info("ROG Eye vision tracking started via %s (%s)", self.agent_url, self._camera_info)
        return self.status()

    async def stop(self, recenter: bool = True) -> dict[str, Any]:
        was_running = self.running
        self._running = False

        for task in (self._sse_task, self._move_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._sse_task = None
        self._move_task = None

        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                await client.post(f"{self.agent_url}/stop")
        except Exception:
            pass

        if was_running and recenter and not self._is_voice_busy():
            try:
                await self._call_tool("move_head", {"yaw": 0, "pitch": self.pitch_center, "speed": 60})
            except Exception:
                pass

        self._faces_count = 0
        logger.info("ROG Eye vision tracking stopped")
        return self.status()

    async def _sse_loop(self) -> None:
        while self._running:
            try:
                timeout = httpx.Timeout(connect=5.0, read=None, write=5.0, pool=5.0)
                async with httpx.AsyncClient(timeout=timeout) as client:
                    async with client.stream("GET", f"{self.agent_url}/events") as resp:
                        if resp.status_code != 200:
                            self._last_error = f"SSE HTTP {resp.status_code}"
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
                            self._on_frame(msg)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = f"SSE stream reconnecting: {exc}"
                logger.warning("ROG vision SSE interrupted: %s", exc)
                await asyncio.sleep(2.0)

    def _is_alert_busy(self) -> bool:
        return (
            self._is_voice_busy()
            or (self._greet_task is not None and not self._greet_task.done())
            or (self._health_task is not None and not self._health_task.done())
        )

    def _on_frame(self, msg: dict[str, Any]) -> None:
        now = time.time()
        dt = max(0.0, min(1.5, now - self._last_frame_ts)) if self._last_frame_ts > 0 else 0.1
        self._last_frame_ts = now

        today = datetime.now().strftime("%Y-%m-%d")
        if today != self._today_date:
            self._today_date = today
            self._today_seated_seconds = 0.0

        faces = int(msg.get("faces", 0))
        self._faces_count = faces

        if faces <= 0:
            self._first_face_streak_ts = None
            self._too_close_since_ts = None
            if self._absent_since_ts is None:
                self._absent_since_ts = now
            absent_dur = now - self._absent_since_ts
            if absent_dur >= self.break_reset_s and self._seated_seconds > 0:
                logger.info("User took a break (%.0fs away); resetting sedentary timer", absent_dur)
                self._seated_seconds = 0.0
                self._last_sedentary_alert_ts = 0.0
            if absent_dur >= self.absence_for_greet_s:
                self._was_absent_long = True
            if (
                not self._centered
                and self._last_face_ts > 0
                and (now - self._last_face_ts) >= self.recenter_after_s
                and not self._is_alert_busy()
            ):
                self._centered = True
                self._last_sent_yaw = 0
                self._last_sent_pitch = self.pitch_center
                self._queue_move({"yaw": 0, "pitch": self.pitch_center, "speed": 45})
            return

        cx = float(msg.get("cx", 0.5))
        cy = float(msg.get("cy", 0.5))
        face_h = float(msg.get("h", 0.0))
        self._last_face_ts = now
        self._absent_since_ts = None
        self._centered = False

        if self._smooth_cx is None or self._smooth_cy is None or self._smooth_face_h is None:
            self._smooth_cx = cx
            self._smooth_cy = cy
            self._smooth_face_h = face_h
        else:
            a = self.ema_alpha
            self._smooth_cx = a * cx + (1.0 - a) * self._smooth_cx
            self._smooth_cy = a * cy + (1.0 - a) * self._smooth_cy
            if face_h > 0:
                self._smooth_face_h = 0.25 * face_h + 0.75 * self._smooth_face_h

        # Accumulate seated time
        self._seated_seconds += dt
        self._today_seated_seconds += dt

        # 1) Welcome greeting on arrival after long absence
        if self._first_face_streak_ts is None:
            self._first_face_streak_ts = now
        elif (
            self.greet_enabled
            and self._was_absent_long
            and (now - self._first_face_streak_ts) >= self.presence_confirm_s
        ):
            self._was_absent_long = False
            if (now - self._last_greet_ts) >= self.greet_cooldown_s and not _in_quiet_hours():
                if not self._is_alert_busy():
                    self._last_greet_ts = now
                    self._greet_task = asyncio.create_task(self._run_greeting())

        # 2) Sedentary reminder (45 min continuous sitting)
        if (
            self.sedentary_enabled
            and self._seated_seconds >= self.sedentary_limit_s
            and not _in_quiet_hours()
            and not self._is_alert_busy()
        ):
            since_last = now - self._last_sedentary_alert_ts
            if self._last_sedentary_alert_ts == 0.0 or since_last >= self.sedentary_repeat_s:
                self._last_sedentary_alert_ts = now
                mins = int(round(self._seated_seconds / 60.0))
                self._health_task = asyncio.create_task(self._run_sedentary_alert(mins))

        # 3) Too-close / posture eye-care reminder
        if self.posture_enabled and self._smooth_face_h is not None and self._smooth_face_h >= self.too_close_face_h:
            if self._too_close_since_ts is None:
                self._too_close_since_ts = now
            elif (
                (now - self._too_close_since_ts) >= self.too_close_hold_s
                and (now - self._last_posture_alert_ts) >= self.too_close_cooldown_s
                and not _in_quiet_hours()
                and not self._is_alert_busy()
            ):
                self._last_posture_alert_ts = now
                self._too_close_since_ts = None
                self._health_task = asyncio.create_task(self._run_posture_alert())
        else:
            self._too_close_since_ts = None

        if self._is_alert_busy():
            return

        yaw_sign = -1.0 if self.flip_yaw else 1.0
        pitch_sign = -1.0 if self.flip_pitch else 1.0
        target_yaw = _clamp(
            int(round(self.yaw_offset + (self._smooth_cx - 0.5) * self.yaw_span * yaw_sign)),
            -self.yaw_limit,
            self.yaw_limit,
        )
        target_pitch = _clamp(
            int(round(self.pitch_center - (self._smooth_cy - 0.5) * self.pitch_span * pitch_sign)),
            self.pitch_min,
            self.pitch_max,
        )

        if self._last_sent_yaw is not None and self._last_sent_pitch is not None:
            if (
                abs(target_yaw - self._last_sent_yaw) < self.deadzone_deg
                and abs(target_pitch - self._last_sent_pitch) < self.deadzone_deg
            ):
                return

        if (now - self._last_move_ts) < self.min_move_interval_s:
            return

        self._last_sent_yaw = target_yaw
        self._last_sent_pitch = target_pitch
        self._last_move_ts = now
        self._queue_move({"yaw": target_yaw, "pitch": target_pitch, "speed": self.servo_speed})

    def _queue_move(self, payload: dict[str, Any]) -> None:
        self._pending_move = payload
        if self._move_task is None or self._move_task.done():
            self._move_task = asyncio.create_task(self._drain_moves())

    async def _drain_moves(self) -> None:
        while self._pending_move is not None:
            payload = self._pending_move
            self._pending_move = None
            try:
                await self._call_tool("move_head", payload)
            except Exception as exc:
                logger.debug("ROG vision move_head error: %s", exc)

    async def trigger_greet_now(self, text: str | None = None) -> dict[str, Any]:
        if self._is_voice_busy():
            return {"ok": False, "error": "Voice conversation in progress"}
        self._last_greet_ts = time.time()
        await self._run_greeting(custom_text=text)
        return {"ok": True, "greet_count": self._greet_count}

    async def _run_greeting(self, custom_text: str | None = None) -> None:
        self._greet_count += 1
        yaw = self._last_sent_yaw if self._last_sent_yaw is not None else 0
        greet_pitch = max(self.pitch_min, min(26, self.pitch_center - 8))
        text = custom_text or _greeting_text()
        logger.info("Triggering ROG Eye arrival greeting: %s", text)
        try:
            await self._call_tool("set_all_leds", {"r": 0, "g": 210, "b": 255})
            await self._call_tool("move_head", {"yaw": yaw, "pitch": greet_pitch, "speed": 120})
            await self._call_tool("say", {"text": text})
            await asyncio.sleep(0.6)
            await self._call_tool("clear_leds", {})
        except Exception as exc:
            logger.warning("Greeting error: %s", exc)

    def calibrate_posture(self, margin_ratio: float = 1.25) -> dict[str, Any]:
        if not self.running or self._faces_count <= 0 or not self._smooth_face_h:
            return {
                "ok": False,
                "error": "No face currently detected. Sit normally in front of ROG Eye while tracking is running.",
            }
        self.baseline_face_h = self._smooth_face_h
        self.too_close_face_h = max(0.25, min(0.92, self.baseline_face_h * margin_ratio))
        logger.info(
            "Calibrated posture baseline face_h=%.4f -> too_close_threshold=%.4f",
            self.baseline_face_h,
            self.too_close_face_h,
        )
        return {
            "ok": True,
            "baseline_face_h": round(self.baseline_face_h, 4),
            "too_close_threshold": round(self.too_close_face_h, 4),
        }

    async def test_health_alert(self, kind: str = "sedentary") -> dict[str, Any]:
        if self._is_voice_busy():
            return {"ok": False, "error": "Voice conversation in progress"}
        if kind == "posture":
            await self._run_posture_alert()
            return {"ok": True, "kind": "posture", "alerts": self._posture_alert_count}
        mins = max(1, int(round(self._seated_seconds / 60.0))) if self._seated_seconds >= 60 else 45
        await self._run_sedentary_alert(mins)
        return {"ok": True, "kind": "sedentary", "alerts": self._sedentary_alert_count}

    async def _run_sedentary_alert(self, seated_minutes: int) -> None:
        self._sedentary_alert_count += 1
        yaw = self._last_sent_yaw if self._last_sent_yaw is not None else 0
        lines = [
            f"已经连续坐了{seated_minutes}分钟啦，起来伸个懒腰、喝口水吧！",
            f"专注了{seated_minutes}分钟辛苦啦，站起来活动两分钟再继续吧。",
            f"久坐提醒时间到，已经坐满{seated_minutes}分钟了，记得远眺放松一下眼睛哦。",
        ]
        text = lines[(self._sedentary_alert_count - 1) % len(lines)]
        logger.info("Triggering sedentary alert (%d min): %s", seated_minutes, text)
        try:
            # Warm amber LED + gentle curious head tilt + reminder voice
            await self._call_tool("set_all_leds", {"r": 255, "g": 150, "b": 0})
            await self._call_tool("move_head", {"yaw": _clamp(yaw + 12, -60, 60), "pitch": 52, "speed": 100})
            await self._call_tool("say", {"text": text})
            await self._call_tool("move_head", {"yaw": yaw, "pitch": self.pitch_center, "speed": 90})
            await asyncio.sleep(0.6)
            await self._call_tool("clear_leds", {})
        except Exception as exc:
            logger.warning("Sedentary alert error: %s", exc)

    async def _run_posture_alert(self) -> None:
        self._posture_alert_count += 1
        yaw = self._last_sent_yaw if self._last_sent_yaw is not None else 0
        lines = [
            "离屏幕有点近啦，稍微往后靠一点保护眼睛哦！",
            "贴屏提醒：坐直稍微离远一点，对眼睛和颈椎更好呀。",
        ]
        text = lines[(self._posture_alert_count - 1) % len(lines)]
        logger.info("Triggering too-close posture alert: %s", text)
        try:
            # Soft sky-green eye-care LED + gentle nod + reminder voice
            await self._call_tool("set_all_leds", {"r": 60, "g": 220, "b": 140})
            await self._call_tool("move_head", {"yaw": yaw, "pitch": 34, "speed": 110})
            await self._call_tool("move_head", {"yaw": yaw, "pitch": 48, "speed": 110})
            await self._call_tool("say", {"text": text})
            await asyncio.sleep(0.5)
            await self._call_tool("clear_leds", {})
        except Exception as exc:
            logger.warning("Posture alert error: %s", exc)

    async def take_photo(
        self,
        output_path: str | Path | None = None,
        include_base64: bool = False,
    ) -> dict[str, Any]:
        path = Path(output_path) if output_path else DEFAULT_PHOTO_PATH
        path.parent.mkdir(parents=True, exist_ok=True)

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.get(f"{self.agent_url}/snapshot")
        except Exception as exc:
            return {"ok": False, "error": f"Cannot reach RogVisionAgent at {self.agent_url}: {exc}"}

        if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image/"):
            try:
                err_obj = r.json()
                return {"ok": False, "error": err_obj.get("error", f"HTTP {r.status_code}")}
            except Exception:
                return {"ok": False, "error": f"HTTP {r.status_code}"}

        data = r.content
        path.write_bytes(data)

        out: dict[str, Any] = {
            "ok": True,
            "source": "rog_eye",
            "camera": self._camera_info.get("name", "GC21 Video"),
            "agent_url": self.agent_url,
            "path": str(path),
            "width": self._camera_info.get("width", 1920),
            "height": self._camera_info.get("height", 1080),
            "size_bytes": len(data),
        }
        if include_base64:
            out["mimeType"] = "image/jpeg"
            out["data_base64"] = base64.b64encode(data).decode("ascii")
        return out
