"""Homelab & Desk Energy Monitor for StackChan Hub.

Estimates real-time power draw (Watts), accumulates daily/monthly kWh & electricity cost,
and maintains a 24-hour rolling curve using cached telemetry from `ClusterMonitor` +
ROG/StackChan desk state (zero extra SSH overhead!).

Per-device idle/max watt profiles and electricity unit price (CNY/kWh) are configurable
via `/api/energy/config` and persisted under `logs/energy_config.json`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("energy_monitor")

LOGS_DIR = Path(__file__).resolve().parent / ("logs")
CONFIG_PATH = LOGS_DIR / "energy_config.json"
HISTORY_PATH = LOGS_DIR / "energy_history.json"

DEFAULT_PROFILES: dict[str, dict[str, Any]] = {
    "M4":   {"label": "Mac mini M4",     "idle_w": 5.0,  "max_w": 38.0, "color": "#2cc8ff"},
    "M5":   {"label": "Mac mini M5 Pro", "idle_w": 7.5,  "max_w": 62.0, "color": "#a78bfa"},
    "M2":   {"label": "Mac mini M2",     "idle_w": 5.5,  "max_w": 34.0, "color": "#38bdf8"},
    "UBU":  {"label": "Ubuntu OpenClaw", "idle_w": 14.0, "max_w": 55.0, "color": "#f59e0b"},
    "NAS":  {"label": "SynologyNAS 群晖",    "idle_w": 24.0, "max_w": 48.0, "color": "#34d399"},
    "DESK": {"label": "桌面机器人/外设", "idle_w": 4.5,  "max_w": 10.5, "color": "#fb7185"},
}

DEFAULT_FLAT_PRICE = 0.538       # Ningbo residential flat tier-1 CNY/kWh
DEFAULT_PEAK_PRICE = 0.568       # Ningbo residential TOU tier-1 peak (08:00-22:00)
DEFAULT_VALLEY_PRICE = 0.288     # Ningbo residential TOU tier-1 valley (22:00-08:00)
DEFAULT_PEAK_START_HOUR = 8
DEFAULT_PEAK_END_HOUR = 22

TOU_PRESETS: dict[str, dict[str, Any]] = {
    "nb_t1": {
        "label": "宁波一档峰谷",
        "peak_price": 0.568,
        "valley_price": 0.288,
        "peak_start_hour": 8,
        "peak_end_hour": 22,
    },
    "nb_t2": {
        "label": "宁波二档峰谷",
        "peak_price": 0.618,
        "valley_price": 0.338,
        "peak_start_hour": 8,
        "peak_end_hour": 22,
    },
    "nb_t3": {
        "label": "宁波三档峰谷",
        "peak_price": 0.868,
        "valley_price": 0.588,
        "peak_start_hour": 8,
        "peak_end_hour": 22,
    },
}


class EnergyMonitor:
    def __init__(
        self,
        get_cluster_fn: Callable[[], dict[str, Any]],
        get_desk_load_fn: Callable[[], float] | None = None,
        sample_interval_s: float = 15.0,
    ) -> None:
        self._get_cluster = get_cluster_fn
        self._get_desk_load = get_desk_load_fn or (lambda: 0.25)
        self.sample_interval_s = sample_interval_s

        self.pricing_mode: str = "tou"
        self.tou_preset: str = "nb_t1"
        self.price_per_kwh: float = DEFAULT_FLAT_PRICE
        self.peak_price: float = DEFAULT_PEAK_PRICE
        self.valley_price: float = DEFAULT_VALLEY_PRICE
        self.peak_start_hour: int = DEFAULT_PEAK_START_HOUR
        self.peak_end_hour: int = DEFAULT_PEAK_END_HOUR
        self.profiles: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in DEFAULT_PROFILES.items()
        }

        # Persisted state
        self._today_date: str = datetime.now().strftime("%Y-%m-%d")
        self._today_kwh: float = 0.0
        self._today_peak_kwh: float = 0.0
        self._today_valley_kwh: float = 0.0
        self._today_device_kwh: dict[str, float] = {}
        self._daily_kwh: dict[str, float] = {}   # YYYY-MM-DD -> kWh (last 35 days)
        self._daily_cost: dict[str, float] = {}  # YYYY-MM-DD -> CNY cost (last 35 days)
        self._series: list[dict[str, Any]] = []  # Rolling 24h points (~every 2 min, max 720 pts)

        # Live snapshot
        self._last_sample_ts: float = 0.0
        self._last_series_ts: float = 0.0
        self._last_save_ts: float = 0.0
        self._current_total_w: float = 0.0
        self._current_devices: list[dict[str, Any]] = []

        self._load_config()
        self._load_history()

    def is_peak_hour(self, hour: int | None = None) -> bool:
        h = datetime.now().hour if hour is None else int(hour) % 24
        s = self.peak_start_hour % 24
        e = self.peak_end_hour % 24
        if s == e:
            return True
        if s < e:
            return s <= h < e
        return h >= s or h < e

    def peak_hours_per_day(self) -> int:
        diff = (self.peak_end_hour - self.peak_start_hour) % 24
        return 24 if diff == 0 else diff

    def current_period(self, hour: int | None = None) -> str:
        if self.pricing_mode != "tou":
            return "flat"
        return "peak" if self.is_peak_hour(hour) else "valley"

    def current_unit_price(self, hour: int | None = None) -> float:
        if self.pricing_mode != "tou":
            return self.price_per_kwh
        return self.peak_price if self.is_peak_hour(hour) else self.valley_price

    def weighted_avg_price(self) -> float:
        if self.pricing_mode != "tou":
            return self.price_per_kwh
        pk_h = self.peak_hours_per_day()
        return (pk_h * self.peak_price + (24 - pk_h) * self.valley_price) / 24.0

    def compute_today_cost(self) -> tuple[float, float, float]:
        if self.pricing_mode == "tou":
            pk_c = self._today_peak_kwh * self.peak_price
            vl_c = self._today_valley_kwh * self.valley_price
            return pk_c + vl_c, pk_c, vl_c
        return self._today_kwh * self.price_per_kwh, 0.0, 0.0

    def _load_config(self) -> None:
        try:
            if CONFIG_PATH.exists():
                raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if raw.get("pricing_mode") in ("tou", "flat"):
                    self.pricing_mode = str(raw["pricing_mode"])
                if isinstance(raw.get("tou_preset"), str) and raw["tou_preset"]:
                    self.tou_preset = raw["tou_preset"]
                if "price_per_kwh" in raw:
                    self.price_per_kwh = max(0.05, min(5.0, float(raw["price_per_kwh"])))
                if "peak_price" in raw:
                    self.peak_price = max(0.05, min(5.0, float(raw["peak_price"])))
                if "valley_price" in raw:
                    self.valley_price = max(0.05, min(5.0, float(raw["valley_price"])))
                if "peak_start_hour" in raw:
                    self.peak_start_hour = max(0, min(23, int(raw["peak_start_hour"])))
                if "peak_end_hour" in raw:
                    self.peak_end_hour = max(0, min(23, int(raw["peak_end_hour"])))
                if isinstance(raw.get("profiles"), dict):
                    for k, prof in raw["profiles"].items():
                        if k in self.profiles and isinstance(prof, dict):
                            if "idle_w" in prof:
                                self.profiles[k]["idle_w"] = max(0.0, min(500.0, float(prof["idle_w"])))
                            if "max_w" in prof:
                                self.profiles[k]["max_w"] = max(0.0, min(1500.0, float(prof["max_w"])))
        except Exception as exc:
            logger.warning("Failed to load energy_config.json: %s", exc)

    def _save_config(self) -> None:
        try:
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            payload = {
                "pricing_mode": self.pricing_mode,
                "tou_preset": self.tou_preset,
                "price_per_kwh": round(self.price_per_kwh, 4),
                "peak_price": round(self.peak_price, 4),
                "valley_price": round(self.valley_price, 4),
                "peak_start_hour": int(self.peak_start_hour),
                "peak_end_hour": int(self.peak_end_hour),
                "profiles": self.profiles,
            }
            CONFIG_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to save energy_config.json: %s", exc)

    def _load_history(self) -> None:
        try:
            if HISTORY_PATH.exists():
                raw = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
                saved_date = str(raw.get("today_date", ""))
                if saved_date == self._today_date:
                    self._today_kwh = float(raw.get("today_kwh", 0.0))
                    self._today_peak_kwh = float(raw.get("today_peak_kwh", 0.0))
                    self._today_valley_kwh = float(raw.get("today_valley_kwh", 0.0))
                    if self._today_kwh > 0.0 and self._today_peak_kwh == 0.0 and self._today_valley_kwh == 0.0:
                        if self.is_peak_hour():
                            self._today_peak_kwh = self._today_kwh
                        else:
                            self._today_valley_kwh = self._today_kwh
                    if isinstance(raw.get("today_device_kwh"), dict):
                        self._today_device_kwh = {
                            str(k): float(v) for k, v in raw["today_device_kwh"].items()
                        }
                if isinstance(raw.get("daily_kwh"), dict):
                    self._daily_kwh = {str(k): float(v) for k, v in raw["daily_kwh"].items()}
                if isinstance(raw.get("daily_cost"), dict):
                    self._daily_cost = {str(k): float(v) for k, v in raw["daily_cost"].items()}
                if isinstance(raw.get("series"), list):
                    cutoff = time.time() - 86400.0
                    self._series = [
                        pt for pt in raw["series"]
                        if isinstance(pt, dict) and float(pt.get("ts", 0)) >= cutoff
                    ][-720:]
        except Exception as exc:
            logger.warning("Failed to load energy_history.json: %s", exc)

    def _save_history(self) -> None:
        try:
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            self._daily_kwh[self._today_date] = round(self._today_kwh, 5)
            self._daily_cost[self._today_date] = round(self.compute_today_cost()[0], 4)
            # Keep last 35 days
            sorted_days = sorted(self._daily_kwh.keys())[-35:]
            trimmed_daily = {d: self._daily_kwh[d] for d in sorted_days}
            trimmed_cost = {d: self._daily_cost[d] for d in sorted_days if d in self._daily_cost}
            self._daily_kwh = trimmed_daily
            self._daily_cost = trimmed_cost
            payload = {
                "today_date": self._today_date,
                "today_kwh": round(self._today_kwh, 6),
                "today_peak_kwh": round(self._today_peak_kwh, 6),
                "today_valley_kwh": round(self._today_valley_kwh, 6),
                "today_device_kwh": {k: round(v, 6) for k, v in self._today_device_kwh.items()},
                "daily_kwh": trimmed_daily,
                "daily_cost": trimmed_cost,
                "series": self._series[-720:],
            }
            tmp = HISTORY_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(HISTORY_PATH)
        except Exception as exc:
            logger.warning("Failed to save energy_history.json: %s", exc)

    def _estimate_node_watts(self, node_id: str, up: bool, cpu: int, task: str) -> float:
        prof = self.profiles.get(node_id, {"idle_w": 8.0, "max_w": 35.0})
        if not up:
            return 0.0
        idle_w = float(prof["idle_w"])
        max_w = max(idle_w, float(prof["max_w"]))
        if cpu < 0:
            # Reachable via TCP only (no SSH CPU metric) -> slight above idle
            return round(idle_w + (max_w - idle_w) * 0.12, 1)
        # Non-linear power curve: Apple Silicon & modern CPUs ramp gently at low load
        load_frac = max(0.0, min(1.0, cpu / 100.0))
        curved = load_frac ** 0.85
        # Extra GPU/ANE bump when running local LLM/Vision/Build tasks
        task_u = (task or "").upper()
        bump = 0.0
        if task_u in ("LLM", "CODEX", "HERM", "GPT"):
            bump = (max_w - idle_w) * 0.12
        w = min(max_w, idle_w + (max_w - idle_w) * curved + bump)
        return round(w, 1)

    def sample_once(self) -> None:
        now = time.time()
        today = datetime.now().strftime("%Y-%m-%d")
        if today != self._today_date:
            self._daily_kwh[self._today_date] = round(self._today_kwh, 5)
            self._daily_cost[self._today_date] = round(self.compute_today_cost()[0], 4)
            self._today_date = today
            self._today_kwh = 0.0
            self._today_peak_kwh = 0.0
            self._today_valley_kwh = 0.0
            self._today_device_kwh = {}

        dt = max(0.0, min(120.0, now - self._last_sample_ts)) if self._last_sample_ts > 0 else self.sample_interval_s
        self._last_sample_ts = now

        cluster = self._get_cluster() or {}
        nodes = cluster.get("nodes", [])
        devices: list[dict[str, Any]] = []
        total_w = 0.0

        for nd in nodes:
            nid = str(nd.get("n", ""))
            if nid not in self.profiles:
                continue
            up = bool(nd.get("up", 0))
            cpu = int(nd.get("c", -1))
            ram = int(nd.get("r", -1))
            task = str(nd.get("t", ""))
            w = self._estimate_node_watts(nid, up, cpu, task)
            total_w += w
            inc_kwh = (w / 1000.0) * (dt / 3600.0)
            self._today_device_kwh[nid] = self._today_device_kwh.get(nid, 0.0) + inc_kwh
            prof = self.profiles[nid]
            devices.append({
                "id": nid,
                "label": prof["label"],
                "color": prof["color"],
                "up": up,
                "cpu": cpu,
                "ram": ram,
                "task": task,
                "watts": w,
                "idle_w": prof["idle_w"],
                "max_w": prof["max_w"],
                "today_kwh": round(self._today_device_kwh.get(nid, 0.0), 4),
            })

        # Add Desk Peripherals (StackChan + M5StickC Plus + ROG Eye)
        desk_prof = self.profiles["DESK"]
        desk_frac = max(0.0, min(1.0, float(self._get_desk_load())))
        desk_w = round(desk_prof["idle_w"] + (desk_prof["max_w"] - desk_prof["idle_w"]) * desk_frac, 1)
        total_w += desk_w
        desk_inc = (desk_w / 1000.0) * (dt / 3600.0)
        self._today_device_kwh["DESK"] = self._today_device_kwh.get("DESK", 0.0) + desk_inc
        devices.append({
            "id": "DESK",
            "label": desk_prof["label"],
            "color": desk_prof["color"],
            "up": True,
            "cpu": int(round(desk_frac * 100)),
            "ram": -1,
            "task": "ACTIVE" if desk_frac > 0.4 else "IDLE",
            "watts": desk_w,
            "idle_w": desk_prof["idle_w"],
            "max_w": desk_prof["max_w"],
            "today_kwh": round(self._today_device_kwh.get("DESK", 0.0), 4),
        })

        total_w = round(total_w, 1)
        self._current_total_w = total_w
        self._current_devices = devices
        inc_total_kwh = (total_w / 1000.0) * (dt / 3600.0)
        self._today_kwh += inc_total_kwh
        if self.is_peak_hour():
            self._today_peak_kwh += inc_total_kwh
        else:
            self._today_valley_kwh += inc_total_kwh

        # Record a 24h series point every 120s (or immediately if empty)
        if not self._series or (now - self._last_series_ts) >= 120.0:
            self._last_series_ts = now
            self._series.append({
                "ts": int(now),
                "t": datetime.now().strftime("%H:%M"),
                "w": total_w,
            })
            cutoff = now - 86400.0
            self._series = [pt for pt in self._series if pt["ts"] >= cutoff][-720:]

        if (now - self._last_save_ts) >= 60.0:
            self._last_save_ts = now
            self._save_history()

    async def run_loop(self) -> None:
        # Initial quick sample after cluster monitor warms up slightly
        await asyncio.sleep(2.5)
        while True:
            try:
                self.sample_once()
            except Exception as exc:
                logger.warning("Energy sample error: %s", exc)
            await asyncio.sleep(self.sample_interval_s)

    def update_config(self, opts: dict[str, Any]) -> dict[str, Any]:
        if opts.get("pricing_mode") in ("tou", "flat"):
            self.pricing_mode = str(opts["pricing_mode"])
        if isinstance(opts.get("tou_preset"), str) and opts["tou_preset"]:
            preset_id = opts["tou_preset"]
            self.tou_preset = preset_id
            if preset_id in TOU_PRESETS:
                p = TOU_PRESETS[preset_id]
                self.peak_price = float(p["peak_price"])
                self.valley_price = float(p["valley_price"])
                self.peak_start_hour = int(p["peak_start_hour"])
                self.peak_end_hour = int(p["peak_end_hour"])
        if "price_per_kwh" in opts:
            self.price_per_kwh = max(0.05, min(5.0, float(opts["price_per_kwh"])))
        if "peak_price" in opts:
            self.peak_price = max(0.05, min(5.0, float(opts["peak_price"])))
        if "valley_price" in opts:
            self.valley_price = max(0.05, min(5.0, float(opts["valley_price"])))
        if "peak_start_hour" in opts:
            self.peak_start_hour = max(0, min(23, int(opts["peak_start_hour"])))
        if "peak_end_hour" in opts:
            self.peak_end_hour = max(0, min(23, int(opts["peak_end_hour"])))
        if isinstance(opts.get("profiles"), dict):
            for k, prof in opts["profiles"].items():
                if k in self.profiles and isinstance(prof, dict):
                    if "idle_w" in prof:
                        self.profiles[k]["idle_w"] = round(max(0.0, min(500.0, float(prof["idle_w"]))), 1)
                    if "max_w" in prof:
                        self.profiles[k]["max_w"] = round(max(0.0, min(1500.0, float(prof["max_w"]))), 1)
        self._save_config()
        self.sample_once()
        return self.snapshot()

    def get_stick_summary(self) -> dict[str, Any]:
        """Compact payload (<120 bytes) for M5StickC Plus ENERGY page."""
        if not self._current_devices:
            self.sample_once()
        today_cost, _, _ = self.compute_today_cost()
        est_month_kwh = (self._current_total_w / 1000.0) * 24.0 * 30.0
        est_month_cny = est_month_kwh * self.weighted_avg_price()
        top3 = sorted(self._current_devices, key=lambda d: d["watts"], reverse=True)[:3]
        return {
            "w": round(self._current_total_w, 1),
            "kwh": round(self._today_kwh, 2),
            "day": round(today_cost, 2),
            "mon": round(est_month_cny, 1),
            "per": self.current_period(),
            "pr": round(self.current_unit_price(), 3),
            "top": [[d["id"], int(round(d["watts"]))] for d in top3],
        }

    def snapshot(self) -> dict[str, Any]:
        if not self._current_devices:
            self.sample_once()
        today_cost, peak_cost, valley_cost = self.compute_today_cost()
        avg_price = self.weighted_avg_price()
        est_daily_kwh = (self._current_total_w / 1000.0) * 24.0
        est_monthly_kwh = est_daily_kwh * 30.0
        month_prefix = self._today_date[:7]
        month_recorded_kwh = sum(
            v for d, v in self._daily_kwh.items() if d.startswith(month_prefix) and d != self._today_date
        ) + self._today_kwh

        daily_hist: list[dict[str, Any]] = []
        for d, v in sorted(self._daily_kwh.items())[-14:]:
            if d == self._today_date:
                c = today_cost
            elif d in self._daily_cost:
                c = self._daily_cost[d]
            else:
                c = v * avg_price
            daily_hist.append({"date": d, "kwh": round(v, 3), "cost": round(c, 2)})

        return {
            "ok": True,
            "updated_at": datetime.now().strftime("%H:%M:%S"),
            "total_watts": self._current_total_w,
            "today_kwh": round(self._today_kwh, 4),
            "today_cost": round(today_cost, 2),
            "today_peak_kwh": round(self._today_peak_kwh, 4),
            "today_valley_kwh": round(self._today_valley_kwh, 4),
            "today_peak_cost": round(peak_cost, 2),
            "today_valley_cost": round(valley_cost, 2),
            "month_recorded_kwh": round(month_recorded_kwh, 3),
            "est_daily_kwh": round(est_daily_kwh, 2),
            "est_monthly_kwh": round(est_monthly_kwh, 1),
            "est_monthly_cost": round(est_monthly_kwh * avg_price, 1),
            "pricing_mode": self.pricing_mode,
            "tou_preset": self.tou_preset,
            "current_period": self.current_period(),
            "current_price": round(self.current_unit_price(), 4),
            "price_per_kwh": round(self.price_per_kwh, 4),
            "peak_price": round(self.peak_price, 4),
            "valley_price": round(self.valley_price, 4),
            "peak_start_hour": int(self.peak_start_hour),
            "peak_end_hour": int(self.peak_end_hour),
            "weighted_avg_price": round(avg_price, 4),
            "devices": self._current_devices,
            "series": self._series[-120:],  # Last 4 hours (or up to 24h)
            "daily_history": daily_hist,
        }
