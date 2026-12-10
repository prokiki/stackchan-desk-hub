"""REST + WebSocket Event Bridge for StackChan Hub.

Proxies simple HTTP calls (for OpenClaw, shell scripts, webhooks, automations)
to the shared `stackchan-mcp` Streamable HTTP daemon (http://127.0.0.1:8767/mcp),
and streams physical StackChan events (touch tap/stroke) over WebSocket + optional Webhook.
"""

from __future__ import annotations

import asyncio
import base64
import html
import ipaddress
import json
import logging
import os
import re
import secrets
import subprocess
import tempfile
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from aiohttp import web
from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from cluster_monitor import ClusterMonitor
from dashboard_page import render_dashboard_page
from energy_monitor import EnergyMonitor
from energy_page import render_energy_page
from homepod_audio import get_audio_output_info, set_audio_output_mode
from rog_music_manager import RogMusicManager
from rog_vision_manager import RogVisionManager
from siri_page import render_siri_page
from voice_engine import VoiceEngine

load_dotenv(Path(__file__).parent / ".env")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [rest-bridge] %(levelname)s %(message)s")
logger = logging.getLogger("rest_bridge")

MCP_URL = f"http://{os.getenv('MCP_HTTP_HOST', '127.0.0.1')}:{os.getenv('MCP_HTTP_PORT', '8767')}/mcp"
DAEMON_BASE = f"http://{os.getenv('MCP_HTTP_HOST', '127.0.0.1')}:{os.getenv('MCP_HTTP_PORT', '8767')}"
EVENTS_PATH = Path(os.getenv("EVENTS_JSONL_PATH", str(Path(__file__).resolve().parent) + "/logs/events.jsonl"))
WEBHOOK_URL = os.getenv("STACKCHAN_EVENT_WEBHOOK_URL", "").strip()
EVENT_HOOK_SCRIPT = Path(__file__).parent / "on_event.sh"
AVATAR_SET_PATH = os.getenv(
    "STACKCHAN_AVATAR_SET_PATH",
    str(Path(__file__).resolve().parent) + "/avatars/stackchan_matrix.rgb565",
).strip()
AVATAR_SET_MODE = os.getenv("STACKCHAN_AVATAR_SET_MODE", "matrix").strip()
AVATAR_THEMES_DIR = Path(__file__).resolve().parent / ("avatars/themes")
ACTIVE_THEME_FILE = Path(__file__).resolve().parent / ("avatars/active_theme.txt")
SIRI_TOKEN = os.getenv("STACKCHAN_SIRI_TOKEN", "").strip()
VISION_HOST = os.getenv("VISION_HOST", "192.168.1.100").strip()
BRIDGE_PORT = int(os.getenv("REST_BRIDGE_PORT", "8768"))

THEME_CATALOG = {
    "neon":  "霓虹星际",
    "cat":   "萌宠小猫",
    "cyber": "赛博机甲",
    "pixel": "复古像素",
    "cream": "奶油布丁",
}
THEME_ALIASES = {
    "neon": "neon", "霓虹": "neon", "霓虹星际": "neon", "星际": "neon", "默认": "neon", "default": "neon",
    "cat": "cat", "猫": "cat", "小猫": "cat", "猫猫": "cat", "橘猫": "cat", "萌宠小猫": "cat", "猫咪": "cat",
    "cyber": "cyber", "赛博": "cyber", "机甲": "cyber", "赛博机甲": "cyber", "科技": "cyber", "科幻": "cyber",
    "pixel": "pixel", "像素": "pixel", "复古": "pixel", "复古像素": "pixel", "8bit": "pixel", "电子宠物": "pixel",
    "cream": "cream", "奶油": "cream", "布丁": "cream", "奶油布丁": "cream", "日系": "cream", "治愈": "cream", "奶白": "cream",
}


def resolve_theme_id(raw: str) -> str | None:
    key = raw.strip().lower()
    if key in THEME_ALIASES:
        return THEME_ALIASES[key]
    for alias, tid in THEME_ALIASES.items():
        if alias in key:
            return tid
    return None


def get_active_theme() -> str:
    try:
        saved = ACTIVE_THEME_FILE.read_text(encoding="utf-8").strip().lower()
        if saved in THEME_CATALOG and (AVATAR_THEMES_DIR / f"{saved}.rgb565").is_file():
            return saved
    except Exception:
        pass
    return "neon"


def get_active_avatar_path() -> str:
    tid = get_active_theme()
    p = AVATAR_THEMES_DIR / f"{tid}.rgb565"
    if p.is_file():
        return str(p)
    return AVATAR_SET_PATH


class EventHub:
    def __init__(self, maxlen: int = 100) -> None:
        self.recent: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self.clients: set[web.WebSocketResponse] = set()

    async def broadcast(self, event: dict[str, Any]) -> None:
        self.recent.append(event)
        payload = json.dumps(event, ensure_ascii=False)
        dead: list[web.WebSocketResponse] = []
        for ws in list(self.clients):
            try:
                await ws.send_str(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

        if WEBHOOK_URL:
            asyncio.create_task(self._post_webhook(event))
        if EVENT_HOOK_SCRIPT.is_file() and os.access(EVENT_HOOK_SCRIPT, os.X_OK):
            asyncio.create_task(self._run_hook_script(payload))

        # Handle built-in low-latency in-process voice / stroke interactions
        if event.get("event_type") == "touch" and voice_engine is not None:
            subtype = event.get("subtype")
            if subtype == "tap":
                asyncio.create_task(voice_engine.handle_tap())
            elif subtype == "stroke":
                asyncio.create_task(voice_engine.handle_stroke())

    async def _post_webhook(self, event: dict[str, Any]) -> None:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(WEBHOOK_URL, json=event)
        except Exception as exc:
            logger.warning("Webhook POST failed: %s", exc)

    async def _run_hook_script(self, payload: str) -> None:
        try:
            proc = await asyncio.create_subprocess_exec(
                str(EVENT_HOOK_SCRIPT),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await asyncio.wait_for(proc.communicate(payload.encode("utf-8")), timeout=15.0)
        except Exception as exc:
            logger.warning("on_event.sh failed: %s", exc)


event_hub = EventHub()
voice_engine: VoiceEngine | None = None
_skip_avatar_reload_until: float = 0.0
_avatar_loaded_once: bool = False
_weather_cache: dict[str, Any] = {"temp": 0, "tmin": 0, "tmax": 0, "hum": 0, "cond": "Syncing", "icon": "cloud", "ts": 0.0}
_sc_batt_cache: dict[str, Any] = {"online": False, "batt": -1, "ts": 0.0}
_last_stick_alert: dict[str, Any] = {"text": "", "level": "", "ts": 0.0}

_WMO_MAP = {
    0: ("Clear", "sun"),
    1: ("Sunny", "sun"),
    2: ("Cloudy", "cloud"),
    3: ("Overcast", "cloud"),
    45: ("Fog", "cloud"),
    48: ("Fog", "cloud"),
    51: ("Drizzle", "rain"),
    53: ("Drizzle", "rain"),
    55: ("Drizzle", "rain"),
    61: ("Rain", "rain"),
    63: ("Rain", "rain"),
    65: ("HeavyRain", "rain"),
    80: ("Showers", "rain"),
    81: ("Showers", "rain"),
    82: ("Showers", "rain"),
    71: ("Snow", "snow"),
    73: ("Snow", "snow"),
    75: ("Snow", "snow"),
    95: ("Storm", "storm"),
    96: ("Storm", "storm"),
    99: ("Storm", "storm"),
}


async def _refresh_ningbo_weather() -> dict[str, Any]:
    now = time.monotonic()
    if _weather_cache["ts"] and (now - _weather_cache["ts"]) < 1200.0:
        return _weather_cache
    url = (
        "https://api.open-meteo.com/v1/forecast"
        "?latitude=29.8683&longitude=121.5440"
        "&current=temperature_2m,relative_humidity_2m,weather_code"
        "&daily=temperature_2m_max,temperature_2m_min"
        "&forecast_days=1&timezone=Asia%2FShanghai"
    )
    try:
        async with httpx.AsyncClient(timeout=4.5) as client:
            r = await client.get(url)
            if r.status_code == 200:
                d = r.json()
                cur = d.get("current", {})
                daily = d.get("daily", {})
                code = int(cur.get("weather_code", 3))
                cond, icon = _WMO_MAP.get(code, ("Cloudy", "cloud"))
                _weather_cache.update({
                    "temp": int(round(float(cur.get("temperature_2m", 0)))),
                    "hum": int(round(float(cur.get("relative_humidity_2m", 0)))),
                    "tmin": int(round(float((daily.get("temperature_2m_min") or [0])[0]))),
                    "tmax": int(round(float((daily.get("temperature_2m_max") or [0])[0]))),
                    "cond": cond,
                    "icon": icon,
                    "ts": now,
                })
    except Exception as exc:
        logger.debug("Weather refresh skipped: %s", exc)
    return _weather_cache


async def _refresh_stackchan_battery() -> dict[str, Any]:
    now = time.monotonic()
    if _sc_batt_cache["ts"] and (now - _sc_batt_cache["ts"]) < 45.0:
        return _sc_batt_cache
    try:
        async with httpx.AsyncClient(timeout=2.5) as client:
            st = (await client.get(f"{DAEMON_BASE}/status")).json()
        online = bool(st.get("connected") and st.get("initialized"))
        batt = _sc_batt_cache["batt"]
        if online:
            info = await asyncio.wait_for(call_mcp_tool("get_device_info", {}), timeout=3.5)
            for item in info.get("content", []):
                if item.get("type") == "json":
                    b = item.get("data", {}).get("battery", {}).get("level")
                    if isinstance(b, (int, float)):
                        batt = int(b)
        _sc_batt_cache.update({"online": online, "batt": batt, "ts": now})
    except Exception as exc:
        logger.debug("StackChan battery poll skipped: %s", exc)
    return _sc_batt_cache


def mark_intentional_ws_reset(window_s: float = 45.0) -> None:
    """Skip redundant 3.45 MB avatar re-upload on intentional rearm_wake WS reconnects."""
    global _skip_avatar_reload_until
    _skip_avatar_reload_until = time.monotonic() + window_s


async def tail_events_jsonl(app: web.Application) -> None:
    EVENTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    EVENTS_PATH.touch(exist_ok=True)

    # Preload last 20 events for GET /api/events
    try:
        lines = EVENTS_PATH.read_text(encoding="utf-8").splitlines()[-20:]
        for line in lines:
            if line.strip():
                event_hub.recent.append(json.loads(line))
    except Exception:
        pass

    pos = EVENTS_PATH.stat().st_size
    while True:
        try:
            size = EVENTS_PATH.stat().st_size
            if size < pos:
                pos = 0
            if size > pos:
                with EVENTS_PATH.open("r", encoding="utf-8") as f:
                    f.seek(pos)
                    chunk = f.read()
                    pos = f.tell()
                for line in chunk.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                        logger.info("Event: %s", ev)
                        await event_hub.broadcast(ev)
                    except json.JSONDecodeError:
                        pass
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Event tail error: %s", exc)
        await asyncio.sleep(0.25)


async def call_mcp_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    async with streamable_http_client(MCP_URL) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(name, arguments or {})
            items: list[dict[str, Any]] = []
            for block in result.content:
                btype = getattr(block, "type", "unknown")
                if btype == "text":
                    text = getattr(block, "text", "")
                    try:
                        items.append({"type": "json", "data": json.loads(text)})
                    except Exception:
                        items.append({"type": "text", "text": text})
                elif btype == "image":
                    items.append({
                        "type": "image",
                        "mimeType": getattr(block, "mimeType", "image/jpeg"),
                        "data_base64": getattr(block, "data", ""),
                    })
                else:
                    items.append({"type": btype, "raw": str(block)})
            return {"ok": not result.isError, "isError": bool(result.isError), "content": items}


async def list_mcp_tools() -> list[dict[str, Any]]:
    async with streamable_http_client(MCP_URL) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            res = await session.list_tools()
            return [
                {"name": t.name, "description": t.description, "inputSchema": t.inputSchema}
                for t in res.tools
            ]


async def read_json(request: web.Request) -> dict[str, Any]:
    if not request.can_read_body:
        return {}
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


async def handle_health(request: web.Request) -> web.Response:
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            r = await client.get(f"{DAEMON_BASE}/healthz")
            daemon = r.json()
    except Exception as exc:
        daemon = {"ok": False, "error": str(exc)}
    return web.json_response({"ok": bool(daemon.get("ok")), "daemon": daemon, "mcp_url": MCP_URL})


async def handle_status(request: web.Request) -> web.Response:
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            r = await client.get(f"{DAEMON_BASE}/status")
            return web.json_response(r.json(), status=r.status_code)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)


async def handle_tools(request: web.Request) -> web.Response:
    try:
        tools = await list_mcp_tools()
        return web.json_response({"ok": True, "count": len(tools), "tools": tools})
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)


async def handle_generic_tool(request: web.Request) -> web.Response:
    name = request.match_info["name"]
    args = await read_json(request)
    try:
        res = await call_mcp_tool(name, args)
        return web.json_response(res, status=200 if res["ok"] else 400)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)


async def handle_say(request: web.Request) -> web.Response:
    args = await read_json(request)
    if "text" not in args:
        return web.json_response({"ok": False, "error": "missing 'text'"}, status=400)
    res = await call_mcp_tool("say", args)
    return web.json_response(res, status=200 if res["ok"] else 400)


_pending_move: dict[str, Any] | None = None
_move_worker_task: asyncio.Task[Any] | None = None


async def _drain_async_moves() -> None:
    """Coalesce rapid joystick head moves so StackChan always tracks the latest angle with minimal lag."""
    global _pending_move
    while _pending_move is not None:
        payload = _pending_move
        _pending_move = None
        try:
            await call_mcp_tool("move_head", payload)
        except Exception as exc:
            logger.debug("Async move_head error: %s", exc)


async def handle_move(request: web.Request) -> web.Response:
    global _pending_move, _move_worker_task
    args = await read_json(request)
    payload = {
        "yaw": int(args.get("yaw", 0)),
        "pitch": int(args.get("pitch", 45)),
    }
    if "speed" in args:
        payload["speed"] = int(args["speed"])
    if bool(args.get("async", False)):
        _pending_move = payload
        if _move_worker_task is None or _move_worker_task.done():
            _move_worker_task = asyncio.create_task(_drain_async_moves())
        return web.json_response({"ok": True, "queued": True, "payload": payload})
    res = await call_mcp_tool("move_head", payload)
    return web.json_response(res, status=200 if res["ok"] else 400)


async def handle_led(request: web.Request) -> web.Response:
    args = await read_json(request)
    if args.get("clear"):
        res = await call_mcp_tool("clear_leds", {})
    elif "colors" in args:
        res = await call_mcp_tool("set_leds", {"colors": args["colors"]})
    elif "index" in args:
        res = await call_mcp_tool("set_led", {
            "index": int(args["index"]),
            "r": int(args.get("r", 0)),
            "g": int(args.get("g", 0)),
            "b": int(args.get("b", 0)),
        })
    else:
        res = await call_mcp_tool("set_all_leds", {
            "r": int(args.get("r", 0)),
            "g": int(args.get("g", 0)),
            "b": int(args.get("b", 0)),
        })
    return web.json_response(res, status=200 if res["ok"] else 400)


async def handle_avatar(request: web.Request) -> web.Response:
    args = await read_json(request)
    res = await call_mcp_tool("set_avatar", {"face": str(args.get("face", "idle"))})
    return web.json_response(res, status=200 if res["ok"] else 400)


async def handle_list_themes(request: web.Request) -> web.Response:
    active = get_active_theme()
    themes = [
        {
            "id": tid,
            "name": name,
            "available": (AVATAR_THEMES_DIR / f"{tid}.rgb565").is_file(),
            "active": tid == active,
        }
        for tid, name in THEME_CATALOG.items()
    ]
    return web.json_response({"ok": True, "active": active, "active_name": THEME_CATALOG.get(active, active), "themes": themes})


async def handle_switch_theme(request: web.Request) -> web.Response:
    global _avatar_loaded_once
    args = await read_json(request)
    raw = str(args.get("theme", "")).strip()
    tid = resolve_theme_id(raw)
    if not tid:
        return web.json_response(
            {"ok": False, "error": f"unknown theme: {raw!r}", "available": list(THEME_CATALOG.keys())},
            status=400,
        )
    archive = AVATAR_THEMES_DIR / f"{tid}.rgb565"
    if not archive.is_file():
        return web.json_response({"ok": False, "error": f"theme file missing: {archive}"}, status=404)

    ACTIVE_THEME_FILE.parent.mkdir(parents=True, exist_ok=True)
    ACTIVE_THEME_FILE.write_text(tid, encoding="utf-8")

    async def _apply_theme_bg() -> dict[str, Any]:
        global _avatar_loaded_once
        res = await call_mcp_tool(
            "load_avatar_set",
            {"archive_path": str(archive), "mode": AVATAR_SET_MODE, "timeout": 60},
        )
        if not res.get("ok"):
            return {"ok": False, "theme": tid, "detail": res}
        await call_mcp_tool("set_avatar", {"face": "idle"})
        await call_mcp_tool("set_blink", {"enabled": True})
        _avatar_loaded_once = True
        logger.info("Switched active avatar theme to %s (%s)", tid, THEME_CATALOG[tid])
        return {"ok": True, "theme": tid, "name": THEME_CATALOG[tid]}

    if bool(args.get("async", False)):
        async def _runner() -> None:
            try:
                await _apply_theme_bg()
            except Exception as exc:
                logger.exception("Async theme switch error: %s", exc)
        asyncio.create_task(_runner())
        return web.json_response({"ok": True, "theme": tid, "name": THEME_CATALOG[tid], "queued": True})

    try:
        out = await _apply_theme_bg()
        return web.json_response(out, status=200 if out.get("ok") else 502)
    except Exception as exc:
        logger.exception("Theme switch error: %s", exc)
        return web.json_response({"ok": False, "theme": tid, "error": str(exc)}, status=502)


async def handle_photo(request: web.Request) -> web.Response:
    args = await read_json(request)
    source = str(args.get("source") or request.query.get("source") or "").strip().lower()
    if source in ("rog", "rog_eye", "gc21", "desktop"):
        return await handle_vision_photo(request, preloaded_args=args)
    args.setdefault("question", "Describe what you see")
    res = await call_mcp_tool("take_photo", args)
    if request.query.get("raw") == "1" and res["ok"]:
        for item in res["content"]:
            if item.get("type") == "image" and item.get("data_base64"):
                return web.Response(
                    body=base64.b64decode(item["data_base64"]),
                    content_type=item.get("mimeType", "image/jpeg"),
                )
    return web.json_response(res, status=200 if res["ok"] else 400)


async def handle_vision_status(request: web.Request) -> web.Response:
    assert rog_vision is not None
    return web.json_response(rog_vision.status())


async def handle_vision_config(request: web.Request) -> web.Response:
    assert rog_vision is not None
    args = await read_json(request)
    return web.json_response(rog_vision.update_config(args))


async def handle_vision_start(request: web.Request) -> web.Response:
    assert rog_vision is not None
    args = await read_json(request)
    res = await rog_vision.start(args)
    return web.json_response(res, status=200 if res.get("ok") else 400)


async def handle_vision_stop(request: web.Request) -> web.Response:
    assert rog_vision is not None
    args = await read_json(request)
    recenter = bool(args.get("recenter", True))
    res = await rog_vision.stop(recenter=recenter)
    return web.json_response(res)


async def handle_vision_greet(request: web.Request) -> web.Response:
    assert rog_vision is not None
    args = await read_json(request)
    text = str(args.get("text", "")).strip() or None
    res = await rog_vision.trigger_greet_now(text=text)
    return web.json_response(res, status=200 if res.get("ok") else 409)


async def handle_vision_health_calibrate(request: web.Request) -> web.Response:
    assert rog_vision is not None
    args = await read_json(request)
    ratio = float(args.get("margin_ratio", 1.25))
    res = rog_vision.calibrate_posture(margin_ratio=ratio)
    return web.json_response(res, status=200 if res.get("ok") else 400)


async def handle_vision_health_test(request: web.Request) -> web.Response:
    assert rog_vision is not None
    args = await read_json(request)
    kind = str(args.get("kind", "sedentary")).strip().lower()
    res = await rog_vision.test_health_alert(kind=kind)
    return web.json_response(res, status=200 if res.get("ok") else 409)


async def handle_music_status(request: web.Request) -> web.Response:
    assert rog_music is not None
    return web.json_response(rog_music.status())


async def handle_music_start(request: web.Request) -> web.Response:
    assert rog_music is not None
    args = await read_json(request)
    res = await rog_music.start(args)
    return web.json_response(res, status=200 if res.get("ok") else 400)


async def handle_music_stop(request: web.Request) -> web.Response:
    assert rog_music is not None
    res = await rog_music.stop()
    return web.json_response(res)


async def handle_music_config(request: web.Request) -> web.Response:
    assert rog_music is not None
    args = await read_json(request)
    return web.json_response(rog_music.update_config(args))


async def handle_vision_photo(
    request: web.Request,
    preloaded_args: dict[str, Any] | None = None,
) -> web.Response:
    assert rog_vision is not None
    args = preloaded_args if preloaded_args is not None else (await read_json(request) if request.method == "POST" else {})
    want_raw = request.query.get("raw") == "1" or bool(args.get("raw", False))
    want_b64 = bool(args.get("base64", False))
    out_path = args.get("path")
    res = await rog_vision.take_photo(output_path=out_path, include_base64=want_b64)
    if not res.get("ok"):
        return web.json_response(res, status=500)
    if want_raw:
        return web.Response(
            body=Path(res["path"]).read_bytes(),
            content_type="image/jpeg",
        )
    return web.json_response(res)


async def handle_listen(request: web.Request) -> web.Response:
    args = await read_json(request)
    res = await call_mcp_tool("listen", args)
    return web.json_response(res, status=200 if res["ok"] else 400)


async def handle_vad_listen_api(request: web.Request) -> web.Response:
    """Fast VAD-stopped listen + in-memory Whisper transcription for scripts/OpenClaw."""
    assert voice_engine is not None
    args = await read_json(request)
    initial_ms = int(args.get("initial_silence_ms", 4800))
    try:
        text, speech_ok, meta = await voice_engine.vad_listen(initial_silence_ms=initial_ms)
        await voice_engine._set_led(clear=True)
        return web.json_response({"ok": True, "speech_detected": speech_ok, "text": text, "meta": meta})
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)


async def handle_gesture_api(request: web.Request) -> web.Response:
    """Trigger an expressive servo gesture: think, nod, shake, surprised, attentive, center, happy_wiggle."""
    assert voice_engine is not None
    args = await read_json(request)
    name = str(args.get("gesture", "nod"))
    await voice_engine.perform_gesture(name)
    return web.json_response({"ok": True, "gesture": name})


async def handle_get_mode(request: web.Request) -> web.Response:
    assert voice_engine is not None
    return web.json_response({"ok": True, **voice_engine.get_mode_info()})


async def handle_set_mode(request: web.Request) -> web.Response:
    assert voice_engine is not None
    args = await read_json(request)
    raw = str(args.get("mode", "normal")).strip()
    announce = bool(args.get("announce", False))
    info = voice_engine.set_mode(raw)
    if announce and not voice_engine._convo_lock.locked():
        async def _announce() -> None:
            async with voice_engine._convo_lock:
                if info["mode"] == "english":
                    await voice_engine._set_face("happy")
                    await voice_engine._set_led(40, 235, 175)
                    await voice_engine.perform_gesture("happy_wiggle")
                    await voice_engine._stream_say(
                        "Hi there! English mode is on! Tap my head or call me when you are ready to practice!",
                        lipsync=True,
                        rate=info["rate"],
                        speaker_name=info["voice"],
                        channel="english",
                    )
                else:
                    await voice_engine.speak_with_lipsync("好哒，已经切回中文模式啦！", force_voice="", force_rate="+0%")
                await asyncio.sleep(1.5)
                await voice_engine._set_face("idle")
                await voice_engine.perform_gesture("center")
                await voice_engine._set_led(clear=True)
        asyncio.create_task(_announce())
    return web.json_response({"ok": True, **info})


async def handle_get_audio_output(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, **get_audio_output_info()})


async def handle_set_audio_output(request: web.Request) -> web.Response:
    args = await read_json(request)
    raw = str(args.get("output", "")).strip()
    target = str(args.get("target", "")).strip() or None
    try:
        info = set_audio_output_mode(raw, target=target)
        logger.info("Audio output switched -> output=%s target=%s (%s)", info["output"], info["target"], info["homepod_name"])
        return web.json_response({"ok": True, **info})
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)


async def handle_notify_api(request: web.Request) -> web.Response:
    """Smart physical notification (LED + face + gesture + speech) with quiet-hours & dedup guard."""
    assert voice_engine is not None
    args = await read_json(request)
    text = str(args.get("text", "")).strip()
    level = str(args.get("level", "info")).strip().lower()
    speak = bool(args.get("speak", True))
    force = bool(args.get("force", False))
    wait = bool(args.get("wait", False))
    if text:
        _last_stick_alert.update({"text": text[:60], "level": level, "ts": time.monotonic()})
    if not wait:
        skip = voice_engine.check_notify_guard(text, level=level, force=force)
        if skip:
            return web.json_response({"ok": True, "skipped": skip})
        asyncio.create_task(voice_engine.notify(text, level=level, speak=speak, force=force))
        return web.json_response({"ok": True, "queued": True, "level": level, "spoke": bool(speak and text)})
    res = await voice_engine.notify(text, level=level, speak=speak, force=force)
    return web.json_response(res, status=200 if res.get("ok") else 500)


async def handle_events(request: web.Request) -> web.Response:
    limit = int(request.query.get("limit", "20"))
    return web.json_response({"ok": True, "events": list(event_hub.recent)[-limit:]})


async def handle_ws_events(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=30)
    await ws.prepare(request)
    event_hub.clients.add(ws)
    try:
        async for _ in ws:
            pass
    finally:
        event_hub.clients.discard(ws)
    return ws


async def handle_wake_notify(request: web.Request) -> web.Response:
    """Called when ESP32 enters hands-free wake-word listening mode."""
    logger.info("Wake word triggered on StackChan — lighting listening blue LEDs")
    asyncio.create_task(_light_wake_blue())
    return web.json_response({"ok": True})


async def _light_wake_blue() -> None:
    try:
        await asyncio.wait_for(call_mcp_tool("set_all_leds", {"r": 0, "g": 140, "b": 255}), timeout=3.0)
        await asyncio.wait_for(call_mcp_tool("move_head", {"yaw": 0, "pitch": 26, "speed": "mid"}), timeout=3.0)
    except Exception as exc:
        logger.debug("Wake LED/head feedback failed: %s", exc)


async def handle_audio_hook(request: web.Request) -> web.Response:
    """Receive Ogg/Opus capture POSTed by `stackchan-mcp` STACKCHAN_AUDIO_HOOK_URL."""
    body = await request.read()
    session_id = request.headers.get("X-StackChan-Session", "")
    if not body:
        return web.json_response({"ok": False, "error": "empty audio"}, status=400)

    logger.info("Received wake audio hook: %d bytes (session=%s) -> in-process VoiceEngine", len(body), session_id)
    assert voice_engine is not None
    asyncio.create_task(voice_engine.handle_wake_audio(body))
    return web.json_response({"ok": True, "bytes": len(body), "queued": True})


async def watch_and_autoload_avatar(app: web.Application) -> None:
    """Automatically push the active 90-frame AvatarSet to PSRAM whenever ESP32 boots/connects."""
    global _avatar_loaded_once
    loaded_session: str | None = None
    while True:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                r = await client.get(f"{DAEMON_BASE}/status")
                status = r.json()
            sid = status.get("session_id") if (status.get("connected") and status.get("initialized")) else None
            if sid and sid != loaded_session:
                skip_upload = _avatar_loaded_once and time.monotonic() < _skip_avatar_reload_until
                active_path = get_active_avatar_path()
                active_name = get_active_theme()
                logger.info(
                    "New ESP32 session %s detected — Wi-Fi PS=none (theme=%s, skip_avatar_upload=%s)",
                    sid, active_name, skip_upload,
                )
                try:
                    async with httpx.AsyncClient(timeout=5.0) as client:
                        await client.post(f"http://127.0.0.1:{os.getenv('CAPTURE_PORT', '8766')}/internal/wifi_ps_none")
                except Exception as exc:
                    logger.debug("wifi_ps_none call failed: %s", exc)

                if skip_upload:
                    await call_mcp_tool("set_avatar", {"face": "idle"})
                    await call_mcp_tool("set_blink", {"enabled": True})
                    loaded_session = sid
                    logger.info("Fast-restored session %s (PSRAM avatar preserved, wake word armed)", sid)
                elif active_path and Path(active_path).is_file():
                    res = await call_mcp_tool(
                        "load_avatar_set",
                        {"archive_path": active_path, "mode": AVATAR_SET_MODE, "timeout": 60},
                    )
                    if res.get("ok"):
                        await call_mcp_tool("set_avatar", {"face": "idle"})
                        await call_mcp_tool("set_blink", {"enabled": True})
                        loaded_session = sid
                        _avatar_loaded_once = True
                        logger.info("Auto-loaded avatar theme '%s' onto session %s", active_name, sid)
                    else:
                        logger.warning("Avatar auto-load failed: %s", res)
            elif not sid:
                loaded_session = None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Avatar watcher poll error: %s", exc)
        await asyncio.sleep(2.5)


cluster_monitor: ClusterMonitor | None = None
energy_monitor: EnergyMonitor | None = None
rog_vision: RogVisionManager | None = None
rog_music: RogMusicManager | None = None


async def on_startup(app: web.Application) -> None:
    global voice_engine, cluster_monitor, energy_monitor, rog_vision, rog_music
    voice_engine = VoiceEngine(call_mcp_tool, on_before_ws_reset=mark_intentional_ws_reset)
    rog_vision = RogVisionManager(
        call_tool=call_mcp_tool,
        is_voice_busy=lambda: bool(voice_engine and voice_engine._convo_lock.locked()),
    )
    rog_music = RogMusicManager(
        call_tool=call_mcp_tool,
        is_busy=lambda: bool(
            (voice_engine and voice_engine._convo_lock.locked())
            or (rog_vision and rog_vision._is_alert_busy())
        ),
    )
    cluster_monitor = ClusterMonitor(
        voice_state_fn=lambda: "VOICE" if (voice_engine and voice_engine._convo_lock.locked()) else "",
        refresh_s=15.0,
    )
    energy_monitor = EnergyMonitor(
        get_cluster_fn=lambda: cluster_monitor.get_full_cached() if cluster_monitor else {},
        get_desk_load_fn=lambda: (
            0.25
            + (0.35 if (rog_vision and rog_vision.running) else 0.0)
            + (0.35 if (rog_music and rog_music.running) else 0.0)
        ),
        sample_interval_s=15.0,
    )
    app["tail_task"] = asyncio.create_task(tail_events_jsonl(app))
    app["avatar_task"] = asyncio.create_task(watch_and_autoload_avatar(app))
    app["whisper_warmup_task"] = asyncio.create_task(voice_engine.warmup())
    app["cluster_init_task"] = asyncio.create_task(cluster_monitor.refresh())
    app["energy_task"] = asyncio.create_task(energy_monitor.run_loop())


async def on_cleanup(app: web.Application) -> None:
    if rog_music is not None:
        await rog_music.stop()
    if rog_vision is not None:
        await rog_vision.stop(recenter=False)
    for key in ("tail_task", "avatar_task", "whisper_warmup_task", "energy_task"):
        task = app.get(key)
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


def _parse_ip(remote: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        ip = ipaddress.ip_address(remote)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            return ip.ipv4_mapped
        return ip
    except ValueError:
        return None


def _is_loopback(remote: str) -> bool:
    if remote in ("127.0.0.1", "::1", "localhost", ""):
        return True
    ip = _parse_ip(remote)
    return bool(ip and ip.is_loopback)


def _is_private_lan(remote: str) -> bool:
    if _is_loopback(remote):
        return True
    ip = _parse_ip(remote)
    return bool(ip and (ip.is_private or ip.is_link_local))


@web.middleware
async def lan_auth_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    remote = request.remote or ""
    if _is_loopback(remote):
        return await handler(request)
    if not _is_private_lan(remote):
        return web.json_response({"ok": False, "error": "LAN only"}, status=403)

    # Allow mobile setup/dashboard/energy pages and health check on private LAN without typing token
    if request.path in ("/", "/siri-setup", "/dashboard", "/energy", "/health"):
        return await handler(request)

    if not SIRI_TOKEN:
        return web.json_response({"ok": False, "error": "LAN token not configured"}, status=403)

    provided = (
        request.query.get("token", "").strip()
        or request.headers.get("X-StackChan-Token", "").strip()
    )
    if not provided:
        auth = request.headers.get("Authorization", "").strip()
        if auth.lower().startswith("bearer "):
            provided = auth[7:].strip()

    if provided and secrets.compare_digest(provided, SIRI_TOKEN):
        return await handler(request)

    return web.json_response({"ok": False, "error": "unauthorized: invalid token"}, status=401)


SIGNED_SHORTCUTS_DIR = Path(__file__).parent / "shortcuts_signed"
_SIRI_EXIT_RE = re.compile(
    r"^(结束|退出|好了|没事了|不用了|算了|拜拜|再见|先这样|就这样|没有了|没问题了|谢谢|谢谢小智|不聊了|bye|exit|quit|stop|done)[。！!~～，,.\s]*$",
    re.IGNORECASE,
)


def _format_cluster_speech() -> str:
    """Build a crisp, natural spoken Chinese summary of the 5-node Homelab cluster (<5ms)."""
    if cluster_monitor is None:
        return "集群监控正在初始化，请稍后再试。"
    data = cluster_monitor.get_full_cached()
    nodes = data.get("nodes") or []
    if not nodes:
        return "暂时没有检测到主机节点。"

    total = len(nodes)
    up_nodes = [n for n in nodes if n.get("up")]
    down_nodes = [n for n in nodes if not n.get("up")]
    busy_parts: list[str] = []
    nas_part = ""

    for n in up_nodes:
        nid = str(n.get("n", ""))
        cpu = int(n.get("c", -1) or -1)
        tag = str(n.get("t", "") or "")
        if nid.upper() == "NAS":
            # Tag looks like 'D56%'
            if tag.startswith("D") and tag.endswith("%"):
                nas_part = f"群晖磁盘已用百分之{tag[1:-1]}"
            else:
                nas_part = "群晖在线"
        else:
            if cpu >= 75:
                busy_parts.append(f"{nid}负载较高百分之{cpu}")
            elif tag in ("CODEX", "GPT", "CLAW", "CLAW!", "HERM"):
                busy_parts.append(f"{nid}正在运行任务")

    if down_nodes:
        names = "、".join(str(n.get("n", "")) for n in down_nodes)
        head = f"注意，{total}台主机中有{len(down_nodes)}台离线：{names}。"
    else:
        head = f"全部{total}台主机都在线。"

    mid = ("目前" + "，".join(busy_parts) + "。") if busy_parts else "各节点负载都很平稳。"
    tail = (nas_part + "。") if nas_part else ""
    return f"{head}{mid}{tail}"


async def _run_siri_goodnight_bg() -> None:
    try:
        if rog_music is not None:
            await rog_music.stop()
        if rog_vision is not None:
            await rog_vision.stop(recenter=False)
        await call_mcp_tool("clear_leds", {})
        await call_mcp_tool("move_head", {"yaw": 0, "pitch": 12, "speed": 50})
    except Exception as exc:
        logger.debug("Siri goodnight bg skipped: %s", exc)


async def _run_siri_focus_bg() -> None:
    try:
        if rog_music is not None:
            await rog_music.stop()
        if rog_vision is not None:
            await rog_vision.start({"sedentary_enabled": True, "posture_enabled": True, "greet": False})
        await call_mcp_tool("set_all_leds", {"r": 0, "g": 150, "b": 255})
        await call_mcp_tool("move_head", {"yaw": 0, "pitch": 28, "speed": 100})
        await asyncio.sleep(1.2)
        await call_mcp_tool("clear_leds", {})
    except Exception as exc:
        logger.debug("Siri focus bg skipped: %s", exc)


async def _try_siri_fast_path(query: str) -> str | None:
    """Zero-LLM (<20ms) instant local handlers for high-frequency Siri voice commands."""
    q = query.strip()
    if not q:
        return None

    # 1. Homelab 5-node cluster check
    if re.search(r"(巡检|集群|主机状态|服务器怎么样|电脑状态|nas怎么样|群晖怎么样|五台主机)", q, re.IGNORECASE):
        return _format_cluster_speech()

    # 2. Goodnight / sleep mode
    if re.search(r"^(晚安|睡前模式|晚安小智|我睡了|去睡觉了|睡觉了)", q):
        asyncio.create_task(_run_siri_goodnight_bg())
        summary = _format_cluster_speech()
        return f"晚安，已关闭桌面灯光和摄像头。{summary}祝你好梦。"

    # 3. Focus mode
    if re.search(r"^(开启|进入|打开)?专注模式", q):
        asyncio.create_task(_run_siri_focus_bg())
        return "好的，已开启专注模式，久坐和坐姿护眼提醒已就绪。"

    # 4. Avatar theme quick switch
    if re.search(r"(换|切换|改成).*(头像|主题|皮肤)", q) or re.search(r"^(换|切)(霓虹|小猫|猫咪|赛博|机甲|像素|奶油|布丁)", q):
        tid = resolve_theme_id(q)
        if tid:
            ACTIVE_THEME_FILE.parent.mkdir(parents=True, exist_ok=True)
            ACTIVE_THEME_FILE.write_text(tid, encoding="utf-8")
            asyncio.create_task(_upload_theme_async(tid))
            return f"好哒，正在给小智换上{THEME_CATALOG[tid]}头像。"

    # 5. Speaker target / audio output quick switch
    if re.search(r"(切到|切换到|用)(客厅|主卧|卧室|自带喇叭)", q):
        if "自带喇叭" in q:
            set_audio_output_mode(output="builtin")
            return "好的，已经切回小智自带喇叭发声。"
        if "主卧" in q or "卧室" in q:
            target = "bedroom2" if ("2" in q or "二" in q) else "bedroom"
            set_audio_output_mode(output="hybrid", target=target)
            return f"好的，发声设备已切换到主卧 HomePod {'2' if target == 'bedroom2' else '1'}。"
        if "客厅" in q:
            target = "living2" if ("2" in q or "二" in q) else "living"
            set_audio_output_mode(output="hybrid", target=target)
            return f"好的，发声设备已切换到客厅 HomePod {'2' if target == 'living2' else '1'}。"

    return None


async def _upload_theme_async(tid: str) -> None:
    try:
        avatar_path = str(AVATAR_THEMES_DIR / f"{tid}.rgb565")
        await call_mcp_tool("upload_avatar_set", {"path": avatar_path, "mode": AVATAR_SET_MODE})
    except Exception as exc:
        logger.warning("Async theme upload %s failed: %s", tid, exc)


async def handle_siri_api(request: web.Request) -> web.Response:
    """Siri Shortcuts / HomePod endpoint ('嘿 Siri，找小智聊' / '问小智').

    Upgraded for zero-friction Siri UX:
    - Defaults to `speak_on="siri"` so whichever iPhone/HomePod you spoke to answers directly
      with ZERO AirPlay collision, while StackChan animates face/LEDs/lip-sync silently.
    - Instant (<20ms) local fast-path for cluster check, goodnight, focus, theme, speaker switch.
    - Supports multi-turn continuous conversation (`loop=1`): detects exit words and returns `__DONE__`.
    - Built-in 7.5s anti-timeout shield: if Hermes needs slow tools (>7.5s), Siri gets an immediate
      HTTP 200 handoff message instead of timing out, and the full answer plays on HomePod once ready!
    """
    assert voice_engine is not None
    body: dict[str, Any] = {}
    if request.method == "POST":
        ctype = (request.content_type or "").lower()
        if "json" in ctype:
            body = await read_json(request)
        elif "form" in ctype:
            form = await request.post()
            body = {k: str(v) for k, v in form.items()}
        else:
            raw_text = (await request.text()).strip()
            if raw_text:
                try:
                    parsed = json.loads(raw_text)
                    body = parsed if isinstance(parsed, dict) else {"q": raw_text}
                except Exception:
                    body = {"q": raw_text}

    query = (
        str(body.get("q") or body.get("text") or body.get("query") or "").strip()
        or request.query.get("q", "").strip()
        or request.query.get("text", "").strip()
    )
    explicit_speak_on = str(body.get("speak_on") or request.query.get("speak_on") or "").strip().lower()
    # Default to native Siri voice on the exact device the user spoke to (no AirPlay collision!)
    speak_on = explicit_speak_on or "siri"
    fmt = str(body.get("format") or request.query.get("format") or "text").strip().lower()
    loop_mode = str(body.get("loop") or request.query.get("loop") or "").strip().lower() in ("1", "true", "yes")
    try:
        timeout_s = float(body.get("timeout") or request.query.get("timeout") or (30.0 if fmt == "json" else 22.0))
    except ValueError:
        timeout_s = 22.0

    if not query:
        if loop_mode and fmt != "json":
            return web.Response(text="__DONE__", content_type="text/plain", charset="utf-8")
        msg = "我没听清，你想问什么呢？"
        if fmt == "json":
            return web.json_response({"ok": False, "reply": msg}, status=400)
        return web.Response(text=msg, content_type="text/plain", charset="utf-8")

    # Multi-turn continuous chat exit detection
    if loop_mode and _SIRI_EXIT_RE.match(query):
        if fmt == "json":
            return web.json_response({"ok": True, "done": True, "reply": "好哒，有事随时叫我。"})
        return web.Response(text="__DONE__", content_type="text/plain", charset="utf-8")

    # Instant (<20ms) local fast-path for high-frequency commands
    fast_reply = await _try_siri_fast_path(query)
    if fast_reply is not None:
        asyncio.create_task(voice_engine._siri_animate_reply(fast_reply, speak_on=speak_on))
        if fmt == "json":
            return web.json_response({"ok": True, "reply": fast_reply, "fast_path": True, "elapsed_ms": 5})
        if speak_on in ("homepod", "stackchan"):
            return web.Response(text="好的", content_type="text/plain", charset="utf-8")
        return web.Response(text=fast_reply, content_type="text/plain", charset="utf-8")

    # Hermes query with anti-timeout shield so HomePod/iPhone Siri NEVER throws a timeout error
    speak_ref = {"target": speak_on}
    task = asyncio.create_task(voice_engine.handle_siri_query(query, speak_on=speak_on, speak_on_ref=speak_ref))
    try:
        res = await asyncio.wait_for(asyncio.shield(task), timeout=timeout_s)
    except asyncio.TimeoutError:
        logger.info("Siri query exceeded %.1fs timeout shield; handing off late reply to speaker: %r", timeout_s, query)
        if speak_on == "siri":
            # Switch the in-flight task's output target so when Hermes finishes, it speaks directly with zero lock race
            out_mode = get_audio_output_info()["output"]
            speak_ref["target"] = "stackchan" if out_mode == "builtin" else "homepod"
        handoff = "小智还在查资料，查好马上从音箱告诉你。"
        if fmt == "json":
            return web.json_response({"ok": True, "reply": handoff, "deferred": True})
        return web.Response(text=handoff, content_type="text/plain", charset="utf-8")

    reply_text = str(res.get("reply", "")).strip() or "嗯，我收到啦。"
    if fmt == "json":
        return web.json_response(res)
    if speak_on in ("homepod", "stackchan"):
        # Return brief ack so Siri won't double-read while HomePod/StackChan speaks in Hi-Fi voice
        return web.Response(text="好的", content_type="text/plain", charset="utf-8")
    return web.Response(text=reply_text, content_type="text/plain", charset="utf-8")


async def handle_siri_scene(request: web.Request) -> web.Response:
    """Zero-input instant (<20ms) Siri scene endpoint for 1-sentence voice commands."""
    assert voice_engine is not None
    scene = request.match_info.get("name", "").strip().lower()
    fmt = request.query.get("format", "text").strip().lower()

    if scene == "cluster":
        reply = _format_cluster_speech()
        asyncio.create_task(voice_engine._siri_animate_reply(reply, speak_on="siri"))
    elif scene in ("goodnight", "sleep"):
        asyncio.create_task(_run_siri_goodnight_bg())
        reply = f"晚安，已关闭桌面灯光和摄像头。{_format_cluster_speech()}祝你好梦。"
    elif scene == "english":
        if voice_engine.is_english_mode:
            voice_engine.set_mode("normal")
            reply = "已切回中文日常模式啦。"
        else:
            voice_engine.set_mode("english")
            reply = "English mode is on! Let's practice together."
        asyncio.create_task(voice_engine._siri_animate_reply(reply, speak_on="siri", wiggle=True))
    elif scene == "focus":
        asyncio.create_task(_run_siri_focus_bg())
        reply = "已进入专注模式，久坐和坐姿护眼已开启。"
    elif scene == "meeting":
        if rog_music is not None:
            asyncio.create_task(rog_music.stop())
        if rog_vision is not None:
            asyncio.create_task(rog_vision.stop(recenter=True))
        asyncio.create_task(call_mcp_tool("set_all_leds", {"r": 255, "g": 20, "b": 30}))
        reply = "已开启开会防打扰，摄像头已关闭，底座红灯已亮起。"
    else:
        reply = f"未找到场景 {scene}。"
        if fmt == "json":
            return web.json_response({"ok": False, "reply": reply}, status=404)
        return web.Response(text=reply, content_type="text/plain", charset="utf-8", status=404)

    if fmt == "json":
        return web.json_response({"ok": True, "scene": scene, "reply": reply})
    return web.Response(text=reply, content_type="text/plain", charset="utf-8")


SHORTCUT_DOWNLOAD_NAMES = {
    "chat": "找小智.shortcut",
    "cluster": "巡检主机.shortcut",
    "goodnight": "晚安小智.shortcut",
    "english": "切换英语.shortcut",
    "focus": "专注模式.shortcut",
}
SHORTCUT_ALIAS_TO_SLUG = {
    **{k: k for k in SHORTCUT_DOWNLOAD_NAMES},
    **{v[:-9]: k for k, v in SHORTCUT_DOWNLOAD_NAMES.items()},
}


async def handle_siri_shortcut_download(request: web.Request) -> web.Response:
    """Serve Apple-signed .shortcut files for 1-tap iPhone/HomePod import."""
    raw_slug = request.match_info.get("slug", "").strip()
    if raw_slug.lower().endswith(".shortcut"):
        raw_slug = raw_slug[:-9]
    slug = SHORTCUT_ALIAS_TO_SLUG.get(raw_slug) or SHORTCUT_ALIAS_TO_SLUG.get(raw_slug.lower())
    if not slug:
        return web.json_response({"ok": False, "error": "shortcut not found"}, status=404)
    path = SIGNED_SHORTCUTS_DIR / f"{slug}.shortcut"
    if not path.is_file():
        return web.json_response({"ok": False, "error": "signed shortcut not built yet"}, status=404)
    fname = SHORTCUT_DOWNLOAD_NAMES[slug]
    return web.Response(
        body=path.read_bytes(),
        content_type="application/x-apple-shortcut",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}",
            "Cache-Control": "no-cache",
        },
    )


async def handle_siri_setup(request: web.Request) -> web.Response:
    """Modern unified Siri & HomePod setup page for iPhone, iPad, and Desktop."""
    host = request.host or f"{VISION_HOST}:{BRIDGE_PORT}"
    siri_url = f"http://{host}/api/siri?token={SIRI_TOKEN}"
    return web.Response(text=render_siri_page(siri_url, SIRI_TOKEN), content_type="text/html", charset="utf-8")


_weather_refresh_task: asyncio.Task[Any] | None = None
_sc_batt_refresh_task: asyncio.Task[Any] | None = None


def _kick_stick_background_refresh() -> None:
    """Refresh weather & StackChan battery asynchronously so /api/stick/status ALWAYS responds in <5ms."""
    global _weather_refresh_task, _sc_batt_refresh_task
    now = time.monotonic()
    if (not _weather_cache["ts"] or (now - _weather_cache["ts"]) >= 1200.0) and (
        _weather_refresh_task is None or _weather_refresh_task.done()
    ):
        _weather_refresh_task = asyncio.create_task(_refresh_ningbo_weather())
    if (not _sc_batt_cache["ts"] or (now - _sc_batt_cache["ts"]) >= 45.0) and (
        _sc_batt_refresh_task is None or _sc_batt_refresh_task.done()
    ):
        _sc_batt_refresh_task = asyncio.create_task(_refresh_stackchan_battery())


async def handle_stick_status(request: web.Request) -> web.Response:
    """Instant (<5ms) cached status payload for M5StickC Plus mini desk dashboard."""
    assert voice_engine is not None
    _kick_stick_background_refresh()
    weather = _weather_cache
    sc = _sc_batt_cache
    now = datetime.now()
    weekdays = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    alert_lvl = _last_stick_alert["level"] if (time.monotonic() - _last_stick_alert["ts"]) < 90.0 else ""
    aud_info = get_audio_output_info()
    return web.json_response({
        "ok": True,
        "time": now.strftime("%H:%M"),
        "sec": now.second,
        "date": f"{now.strftime('%m-%d')} {weekdays[now.weekday()]}",
        "temp": weather["temp"],
        "tmin": weather["tmin"],
        "tmax": weather["tmax"],
        "hum": weather["hum"],
        "cond": weather["cond"],
        "icon": weather["icon"],
        "mode": "en" if voice_engine.is_english_mode else "cn",
        "theme": get_active_theme(),
        "audio": aud_info["output"],
        "target": aud_info["target"],
        "sc_ok": sc["online"],
        "sc_batt": sc["batt"],
        "alert": alert_lvl,
        "cl": cluster_monitor.get_cached() if cluster_monitor else [],
        "rog": {
            "v": bool(rog_vision and rog_vision.running),
            "f": int(rog_vision._faces_count) if (rog_vision and rog_vision.running) else 0,
            "sit": int(round(rog_vision._seated_seconds / 60.0)) if rog_vision else 0,
            "lim": int(round(rog_vision.sedentary_limit_s / 60.0)) if rog_vision else 30,
            "tod": int(round(rog_vision._today_seated_seconds / 60.0)) if rog_vision else 0,
            "cls": bool(rog_vision and rog_vision._too_close_since_ts is not None),
            "m": (rog_music.mode if (rog_music and rog_music.running) else "off"),
            "b": min(100, int(round((rog_music._latest_audio.get("bass", 0.0) if (rog_music and rog_music.running) else 0.0) * 800))),
            "md": min(100, int(round((rog_music._latest_audio.get("mid", 0.0) if (rog_music and rog_music.running) else 0.0) * 1400))),
            "hi": min(100, int(round((rog_music._latest_audio.get("high", 0.0) if (rog_music and rog_music.running) else 0.0) * 2400))),
        },
        "pwr": energy_monitor.get_stick_summary() if energy_monitor else None,
    })


async def handle_dashboard_page(request: web.Request) -> web.Response:
    return web.Response(text=render_dashboard_page(SIRI_TOKEN), content_type="text/html", charset="utf-8")


async def handle_scene_macro(request: web.Request) -> web.Response:
    assert rog_vision is not None and rog_music is not None
    scene = request.match_info.get("name", "").strip().lower()
    args = await read_json(request)
    hour = datetime.now().hour
    quiet = (hour >= 23 or hour < 7) and not bool(args.get("announce", False))

    if scene == "focus":
        await rog_music.stop()
        await rog_vision.start({"sedentary_enabled": True, "posture_enabled": True, "greet": False})
        try:
            await call_mcp_tool("set_all_leds", {"r": 0, "g": 150, "b": 255})
            await call_mcp_tool("move_head", {"yaw": 0, "pitch": 28, "speed": 100})
            if not quiet:
                await call_mcp_tool("say", {"text": "已进入专注模式，麦克风已关闭，30分钟久坐护眼已开启。"})
            else:
                await asyncio.sleep(1.2)
            await call_mcp_tool("clear_leds", {})
        except Exception as exc:
            logger.warning("Focus scene error: %s", exc)
        return web.json_response({"ok": True, "scene": "focus", "label": "专注工作", "summary": "追踪/护眼开 · 麦克风关"})

    if scene == "music":
        mode = str(args.get("mode", "cyber")).strip().lower()
        res = await rog_music.start({"mode": mode})
        if res.get("ok"):
            rog_music.update_config({"mode": mode})
        return web.json_response({
            "ok": bool(res.get("ok")),
            "scene": "music",
            "label": "听歌氛围",
            "summary": f"12 灯 {mode.upper()} 声控已开启",
            "error": res.get("error"),
        }, status=200 if res.get("ok") else 400)

    if scene == "meeting":
        await rog_music.stop()
        await rog_vision.stop(recenter=True)
        try:
            await call_mcp_tool("set_all_leds", {"r": 255, "g": 20, "b": 30})
            await call_mcp_tool("move_head", {"yaw": 0, "pitch": 34, "speed": 90})
        except Exception as exc:
            logger.warning("Meeting scene error: %s", exc)
        return web.json_response({"ok": True, "scene": "meeting", "label": "开会防打扰", "summary": "ROG 镜头与麦已释放 · 底座红灯勿扰"})

    if scene in ("goodnight", "sleep", "off"):
        await rog_music.stop()
        await rog_vision.stop(recenter=False)
        try:
            await call_mcp_tool("clear_leds", {})
            await call_mcp_tool("move_head", {"yaw": 0, "pitch": 12, "speed": 50})
            if not quiet:
                await call_mcp_tool("say", {"text": "晚安，已关闭摄像头和灯光，明天见！"})
        except Exception as exc:
            logger.warning("Goodnight scene error: %s", exc)
        return web.json_response({"ok": True, "scene": "goodnight", "label": "晚安离席", "summary": "摄/麦/灯全关 · 机器人低头休眠"})

    return web.json_response({"ok": False, "error": f"Unknown scene: {scene}"}, status=400)


async def handle_energy_page(request: web.Request) -> web.Response:
    return web.Response(text=render_energy_page(SIRI_TOKEN), content_type="text/html", charset="utf-8")


async def handle_energy_api(request: web.Request) -> web.Response:
    assert energy_monitor is not None
    return web.json_response(energy_monitor.snapshot())


async def handle_energy_config(request: web.Request) -> web.Response:
    assert energy_monitor is not None
    args = await read_json(request)
    return web.json_response(energy_monitor.update_config(args))


async def handle_cluster_api(request: web.Request) -> web.Response:
    """Homelab cluster telemetry endpoint (M4, M5 Pro, M2, Ubuntu, NAS)."""
    assert cluster_monitor is not None
    if request.query.get("refresh") == "1":
        await cluster_monitor.refresh()
    return web.json_response(cluster_monitor.get_full_cached())


async def handle_stick_voice(request: web.Request) -> web.Response:
    """Streamed 16 kHz s16le mono PCM Push-to-Talk endpoint for M5StickC Plus walkie-talkie."""
    assert voice_engine is not None
    max_bytes = 1_200_000  # ~37 seconds at 16 kHz 16-bit mono
    buf = bytearray()
    async for chunk in request.content.iter_chunked(4096):
        buf.extend(chunk)
        if len(buf) >= max_bytes:
            break

    pcm_bytes = bytes(buf)
    audio_ms = int(len(pcm_bytes) / 32)  # 32 bytes per ms at 16 kHz s16le mono
    logger.info("StickC PTT voice received: %d bytes (%dms)", len(pcm_bytes), audio_ms)
    if len(pcm_bytes) < 4800:
        return web.json_response({"ok": False, "error": "too_short", "heard": ""})

    heard, stt_ms = await voice_engine.transcribe_pcm16_bytes(pcm_bytes, sample_rate=16000)
    logger.info("StickC PTT transcribed in %dms (mode=%s): %r", stt_ms, voice_engine._mode, heard)
    if not heard or len(heard.strip()) <= 1:
        return web.json_response({"ok": False, "error": "no_speech", "heard": "", "stt_ms": stt_ms})

    # StickC has no speaker: answer via Living Room HomePod by default (or StackChan if audio=builtin)
    out_mode = get_audio_output_info()["output"]
    speak_on = "stackchan" if out_mode == "builtin" else "homepod"
    res = await voice_engine.handle_siri_query(heard, speak_on=speak_on)
    reply_s = str(res.get("reply", ""))
    est_speak_ms = min(14000, max(2500, int(len(reply_s) * 230)))
    return web.json_response({
        "ok": bool(res.get("ok")),
        "mode": "en" if voice_engine.is_english_mode else "cn",
        "theme": get_active_theme(),
        "heard": heard[:80],
        "reply": reply_s[:120],
        "est_speak_ms": est_speak_ms,
        "stt_ms": stt_ms,
        "elapsed_ms": res.get("elapsed_ms", 0),
    })


def create_app() -> web.Application:
    app = web.Application(middlewares=[lan_auth_middleware])
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    app.router.add_get("/", handle_siri_setup)
    app.router.add_get("/siri-setup", handle_siri_setup)
    app.router.add_get("/dashboard", handle_dashboard_page)
    app.router.add_post("/api/scene/{name}", handle_scene_macro)
    app.router.add_get("/energy", handle_energy_page)
    app.router.add_get("/api/energy", handle_energy_api)
    app.router.add_post("/api/energy/config", handle_energy_config)
    app.router.add_get("/health", handle_health)
    app.router.add_get("/api/siri", handle_siri_api)
    app.router.add_post("/api/siri", handle_siri_api)
    app.router.add_get("/api/siri/scene/{name}", handle_siri_scene)
    app.router.add_post("/api/siri/scene/{name}", handle_siri_scene)
    app.router.add_get("/siri/download/{slug}", handle_siri_shortcut_download)
    app.router.add_get("/api/stick/status", handle_stick_status)
    app.router.add_post("/api/stick/voice", handle_stick_voice)
    app.router.add_get("/api/cluster", handle_cluster_api)
    app.router.add_get("/api/status", handle_status)
    app.router.add_get("/api/tools", handle_tools)
    app.router.add_post("/api/tool/{name}", handle_generic_tool)
    app.router.add_post("/api/say", handle_say)
    app.router.add_post("/api/move", handle_move)
    app.router.add_post("/api/led", handle_led)
    app.router.add_post("/api/avatar", handle_avatar)
    app.router.add_get("/api/themes", handle_list_themes)
    app.router.add_post("/api/theme", handle_switch_theme)
    app.router.add_get("/api/mode", handle_get_mode)
    app.router.add_post("/api/mode", handle_set_mode)
    app.router.add_get("/api/audio_output", handle_get_audio_output)
    app.router.add_post("/api/audio_output", handle_set_audio_output)
    app.router.add_post("/api/photo", handle_photo)
    app.router.add_get("/api/vision/status", handle_vision_status)
    app.router.add_post("/api/vision/config", handle_vision_config)
    app.router.add_post("/api/vision/start", handle_vision_start)
    app.router.add_post("/api/vision/stop", handle_vision_stop)
    app.router.add_post("/api/vision/greet", handle_vision_greet)
    app.router.add_post("/api/vision/health/calibrate", handle_vision_health_calibrate)
    app.router.add_post("/api/vision/health/test", handle_vision_health_test)
    app.router.add_get("/api/vision/photo", handle_vision_photo)
    app.router.add_post("/api/vision/photo", handle_vision_photo)
    app.router.add_get("/api/music/status", handle_music_status)
    app.router.add_post("/api/music/start", handle_music_start)
    app.router.add_post("/api/music/stop", handle_music_stop)
    app.router.add_post("/api/music/config", handle_music_config)
    app.router.add_post("/api/listen", handle_listen)
    app.router.add_post("/api/vad_listen", handle_vad_listen_api)
    app.router.add_post("/api/gesture", handle_gesture_api)
    app.router.add_post("/api/notify", handle_notify_api)
    app.router.add_get("/api/events", handle_events)
    app.router.add_get("/ws/events", handle_ws_events)
    app.router.add_post("/hooks/wake", handle_wake_notify)
    app.router.add_post("/hooks/audio", handle_audio_hook)
    return app


def main() -> None:
    host = os.getenv("REST_BRIDGE_HOST", "127.0.0.1")
    port = int(os.getenv("REST_BRIDGE_PORT", "8768"))
    logger.info("Starting StackChan REST/Event bridge on http://%s:%d -> %s", host, port, MCP_URL)
    web.run_app(create_app(), host=host, port=port, print=lambda *_: None)


if __name__ == "__main__":
    main()
