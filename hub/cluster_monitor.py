"""Lightweight asynchronous Homelab cluster monitor for StackChan Hub + M5StickC Plus.

Monitors:
  - M4  (local Mac mini M4)       : CPU%, RAM%, active AI task
  - M5  (Mac mini M5 Pro via SSH) : CPU%, RAM%, active AI task
  - M2  (Mac mini M2 via SSH/TCP) : full CPU%/RAM%/task once SSH key added; TCP online+ms fallback
  - UBU (Ubuntu OpenClaw via SSH) : CPU%, RAM%, active task
  - NAS (SynologyNAS via TCP/SMB)     : TCP online+ms (or SSH full metrics if enabled)

All collection runs asynchronously in the background so `/api/stick/status` stays <5 ms.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("cluster_monitor")

SSH_BIN = "/usr/bin/ssh"
CONFIG_FILE = Path(__file__).resolve().parent / ("avatars/cluster_hosts.json")

DEFAULT_NODES: list[dict[str, Any]] = [
    {"id": "M4",  "label": "Mac mini M4",     "kind": "local_mac", "host": "127.0.0.1"},
    {"id": "M5",  "label": "Mac mini M5 Pro", "kind": "ssh_mac",   "host": "192.168.1.101",  "user": "your-mac-user", "port": 22},
    {"id": "M2",  "label": "Mac mini M2",     "kind": "ssh_mac",   "host": "192.168.1.102", "user": "your-gateway-user", "port": 22},
    {"id": "UBU", "label": "Ubuntu OpenClaw", "kind": "ssh_linux", "host": "192.168.1.103", "ssh_target": "ubuntu-openclaw", "port": 22},
    {"id": "NAS", "label": "SynologyNAS",         "kind": "ssh_synology", "host": "192.168.1.104", "user": "your-nas-user", "port": 22},
]

MAC_REMOTE_PY = r"""
import os, re, subprocess
my_pid = os.getpid()
l = os.getloadavg()[0]
n = os.cpu_count() or 8
vm = subprocess.check_output(["vm_stat"], text=True)
ps = int(re.search(r"page size of (\d+)", vm).group(1))
def g(k):
    m = re.search(k + r":\s+(\d+)", vm)
    return int(m.group(1)) if m else 0
used = (g("Pages active") + g("Pages wired down") + g("Pages occupied by compressor")) * ps
tot = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip())
cpu = min(100, int(l / n * 100))
ram = min(100, int(used / tot * 100))
busy = "IDLE"
try:
    p = subprocess.check_output(["ps", "-Ao", "pid,%cpu,comm"], text=True)
    for ln in p.splitlines()[1:]:
        sp = ln.strip().split(None, 2)
        if len(sp) == 3:
            pid = int(sp[0])
            if pid == my_pid:
                continue
            cval = float(sp[1])
            nm = sp[2].lower()
            if cval >= 10.0 and ("codex" in nm or "cua_node" in nm or "skycomputeruse" in nm):
                busy = "CODEX"; break
            if cval >= 12.0 and "chatgpt" in nm:
                busy = "GPT"; break
            if cval >= 12.0 and "hermes" in nm:
                busy = "HERM"; break
            if cval >= 15.0 and ("ollama" in nm or "mlx" in nm or "llama" in nm):
                busy = "LLM"; break
            if cval >= 28.0 and ("xcode" in nm or "clang" in nm or "swift" in nm or "python" in nm or "node" in nm):
                busy = "BUSY"
except Exception:
    pass
print(f"{cpu} {ram} {busy}")
""".strip()

LINUX_REMOTE_PY = r"""
import os, subprocess
my_pid = os.getpid()
l = os.getloadavg()[0]
n = os.cpu_count() or 4
mi = {}
with open("/proc/meminfo") as f:
    for ln in f:
        p = ln.split()
        if len(p) >= 2:
            mi[p[0].rstrip(":")] = int(p[1])
tot = mi.get("MemTotal", 1)
avail = mi.get("MemAvailable", tot)
cpu = min(100, int(l / n * 100))
ram = min(100, max(0, int((tot - avail) / tot * 100)))
claw_alive = False
busy = "IDLE"
try:
    p = subprocess.check_output(["ps", "-eo", "pid,%cpu,comm,args", "--no-headers"], text=True)
    for ln in p.splitlines():
        sp = ln.strip().split(None, 3)
        if len(sp) >= 3:
            pid = int(sp[0])
            if pid == my_pid:
                continue
            cval = float(sp[1])
            full = (sp[2] + " " + (sp[3] if len(sp) > 3 else "")).lower()
            if "openclaw" in full:
                claw_alive = True
                if cval >= 8.0:
                    busy = "CLAW!"
                    break
            elif cval >= 15.0 and ("ollama" in full or "vllm" in full):
                busy = "LLM"
            elif cval >= 25.0 and ("python" in full or "node" in full):
                busy = "BUSY"
except Exception:
    pass
if busy == "IDLE":
    busy = "CLAW" if claw_alive else "IDLE"
print(f"{cpu} {ram} {busy}")
""".strip()


def _load_nodes_config() -> list[dict[str, Any]]:
    if CONFIG_FILE.is_file():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                return data
        except Exception as exc:
            logger.warning("Invalid cluster_hosts.json (%s), using defaults", exc)
    return DEFAULT_NODES


async def _tcp_probe(host: str, port: int, timeout_s: float = 1.8) -> tuple[bool, int]:
    t0 = time.monotonic()
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout_s)
        ms = max(1, int((time.monotonic() - t0) * 1000))
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return True, ms
    except Exception:
        return False, -1


async def _ssh_run_py(target: str, py_code: str, timeout_s: float = 4.5) -> tuple[bool, str]:
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            SSH_BIN,
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=3",
            "-o", "StrictHostKeyChecking=accept-new",
            target,
            "python3", "-",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, _ = await asyncio.wait_for(proc.communicate(py_code.encode("utf-8")), timeout=timeout_s)
        if proc.returncode == 0:
            return True, out.decode("utf-8", errors="replace").strip()
        return False, ""
    except Exception:
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass
        return False, ""


async def _collect_local_mac(node: dict[str, Any], voice_state_fn: Callable[[], str] | None = None) -> dict[str, Any]:
    def _read_sync() -> tuple[int, int, float, str]:
        import subprocess
        load1 = os.getloadavg()[0]
        ncpu = os.cpu_count() or 10
        cpu = min(100, int(load1 / ncpu * 100))
        vm = subprocess.check_output(["vm_stat"], text=True)
        ps = int(re.search(r"page size of (\d+)", vm).group(1))
        def g(k: str) -> int:
            m = re.search(rf"{k}:\s+(\d+)", vm)
            return int(m.group(1)) if m else 0
        used = (g("Pages active") + g("Pages wired down") + g("Pages occupied by compressor")) * ps
        tot = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip())
        ram = min(100, int(used / tot * 100))
        disk_gb = round(shutil.disk_usage("/").free / (1024 ** 3), 1)
        task = "IDLE"
        try:
            ps_out = subprocess.check_output(["ps", "-Ao", "%cpu,comm"], text=True)
            for ln in ps_out.splitlines()[1:]:
                sp = ln.strip().split(None, 1)
                if len(sp) == 2:
                    cval = float(sp[0])
                    nm = sp[1].lower()
                    if cval >= 15.0:
                        if "codex" in nm:
                            task = "CODEX"
                            break
                        if "hermes" in nm:
                            task = "HERM"
                            break
        except Exception:
            pass
        return cpu, ram, disk_gb, task

    cpu, ram, disk_gb, task = await asyncio.to_thread(_read_sync)
    if voice_state_fn is not None:
        vstate = voice_state_fn()
        if vstate:
            task = vstate
    return {
        "n": node["id"],
        "label": node.get("label", node["id"]),
        "host": node.get("host", "127.0.0.1"),
        "up": 1,
        "c": cpu,
        "r": ram,
        "t": task,
        "disk_gb": disk_gb,
    }


async def _collect_ssh_node(node: dict[str, Any], remote_py: str) -> dict[str, Any]:
    host = node["host"]
    port = int(node.get("port", 22))
    target = node.get("ssh_target") or f"{node.get('user', 'user')}@{host}"

    ok, out = await _ssh_run_py(target, remote_py)
    if ok and out:
        parts = out.splitlines()[-1].strip().split()
        if len(parts) >= 3:
            try:
                cpu = max(0, min(100, int(parts[0])))
                ram = max(0, min(100, int(parts[1])))
                task = parts[2][:6].upper()
                return {
                    "n": node["id"],
                    "label": node.get("label", node["id"]),
                    "host": host,
                    "up": 1,
                    "c": cpu,
                    "r": ram,
                    "t": task,
                }
            except Exception:
                pass

    # Fallback: TCP port reachability + latency ms (works before SSH key is deployed!)
    up, ms = await _tcp_probe(host, port)
    return {
        "n": node["id"],
        "label": node.get("label", node["id"]),
        "host": host,
        "up": 1 if up else 0,
        "c": -1,
        "r": -1,
        "t": f"{ms}ms" if up else "OFF",
    }


async def _collect_synology_node(node: dict[str, Any]) -> dict[str, Any]:
    """Read Synology DSM CPU%, RAM%, and /volume1 disk usage over pure POSIX sh (no Python needed on NAS)."""
    host = node["host"]
    port = int(node.get("port", 22))
    target = node.get("ssh_target") or f"{node.get('user', 'admin')}@{host}"
    sh_cmd = "cat /proc/loadavg; nproc; head -n 5 /proc/meminfo; df -h /volume1 2>/dev/null | tail -n 1"
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            SSH_BIN,
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=3",
            "-o", "StrictHostKeyChecking=accept-new",
            target,
            sh_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=4.5)
        if proc.returncode == 0:
            lines = [ln.strip() for ln in out_b.decode("utf-8", errors="replace").splitlines() if ln.strip()]
            if len(lines) >= 6:
                load1 = float(lines[0].split()[0])
                ncpu = max(1, int(lines[1]))
                cpu = min(100, int(load1 / ncpu * 100))
                mem_tot = 1
                mem_avail = 1
                for ln in lines[2:]:
                    if ln.startswith("MemTotal:"):
                        mem_tot = max(1, int(ln.split()[1]))
                    elif ln.startswith("MemAvailable:"):
                        mem_avail = int(ln.split()[1])
                ram = min(100, max(0, int((mem_tot - mem_avail) / mem_tot * 100)))
                disk_badge = "NAS"
                disk_detail = ""
                df_line = lines[-1].split()
                # /dev/mapper/... 21T 12T 9.4T 56% /volume1
                if len(df_line) >= 5 and df_line[4].endswith("%"):
                    disk_badge = f"D{df_line[4]}"  # e.g. D56%
                    disk_detail = f"{df_line[3]} free ({df_line[4]})"
                return {
                    "n": node["id"],
                    "label": node.get("label", node["id"]),
                    "host": host,
                    "up": 1,
                    "c": cpu,
                    "r": ram,
                    "t": disk_badge,
                    "disk": disk_detail,
                }
    except Exception:
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass

    up, ms = await _tcp_probe(host, 445)
    return {
        "n": node["id"],
        "label": node.get("label", node["id"]),
        "host": host,
        "up": 1 if up else 0,
        "c": -1,
        "r": -1,
        "t": f"{ms}ms" if up else "OFF",
    }


async def _collect_tcp_node(node: dict[str, Any]) -> dict[str, Any]:
    host = node["host"]
    port = int(node.get("port", 445))
    up, ms = await _tcp_probe(host, port)
    tag = node.get("tag", "ON")
    return {
        "n": node["id"],
        "label": node.get("label", node["id"]),
        "host": host,
        "up": 1 if up else 0,
        "c": -1,
        "r": -1,
        "t": f"{ms}ms" if up else "OFF",
        "tag": tag,
    }


class ClusterMonitor:
    def __init__(self, voice_state_fn: Callable[[], str] | None = None, refresh_s: float = 15.0) -> None:
        self._voice_state_fn = voice_state_fn
        self._refresh_s = refresh_s
        self._cache: list[dict[str, Any]] = [
            {"n": n["id"], "label": n.get("label", n["id"]), "host": n.get("host", ""), "up": 0, "c": -1, "r": -1, "t": "..."}
            for n in _load_nodes_config()
        ]
        self._updated_at: float = 0.0
        self._refresh_task: asyncio.Task[Any] | None = None

    def get_cached(self) -> list[dict[str, Any]]:
        """Instant (<1 ms) compact cluster snapshot; triggers background refresh if stale."""
        now = time.monotonic()
        if (now - self._updated_at) >= self._refresh_s and (
            self._refresh_task is None or self._refresh_task.done()
        ):
            self._refresh_task = asyncio.create_task(self.refresh())
        return [
            {"n": x["n"], "up": x["up"], "c": x["c"], "r": x["r"], "t": x["t"]}
            for x in self._cache
        ]

    def get_full_cached(self) -> dict[str, Any]:
        self.get_cached()
        return {
            "ok": True,
            "age_s": round(time.monotonic() - self._updated_at, 1) if self._updated_at else -1,
            "nodes": self._cache,
        }

    async def refresh(self) -> list[dict[str, Any]]:
        nodes = _load_nodes_config()

        async def _one(n: dict[str, Any]) -> dict[str, Any]:
            kind = n.get("kind", "tcp")
            if kind == "local_mac":
                return await _collect_local_mac(n, self._voice_state_fn)
            if kind == "ssh_mac":
                return await _collect_ssh_node(n, MAC_REMOTE_PY)
            if kind == "ssh_linux":
                return await _collect_ssh_node(n, LINUX_REMOTE_PY)
            if kind == "ssh_synology":
                return await _collect_synology_node(n)
            return await _collect_tcp_node(n)

        results = await asyncio.gather(*(_one(n) for n in nodes), return_exceptions=True)
        cleaned: list[dict[str, Any]] = []
        for n, r in zip(nodes, results):
            if isinstance(r, dict):
                cleaned.append(r)
            else:
                cleaned.append({"n": n["id"], "label": n.get("label", n["id"]), "host": n.get("host", ""), "up": 0, "c": -1, "r": -1, "t": "ERR"})
        self._cache = cleaned
        self._updated_at = time.monotonic()
        return cleaned
