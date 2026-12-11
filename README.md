# StackChan Desk Hub & M5StickC Plus Buddy

<p align="center">
  <a href="https://github.com/prokiki/stackchan-desk-hub/actions/workflows/ci.yml"><img src="https://github.com/prokiki/stackchan-desk-hub/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-34d399.svg" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/Python-3.12+-38bdf8.svg" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/PlatformIO-ESP32-fbbf24.svg" alt="PlatformIO ESP32">
  <img src="https://img.shields.io/badge/Hardware-M5Stack%20CoreS3%20%2B%20StickC%20Plus-a78bfa.svg" alt="M5Stack">
</p>

<p align="center">
  <b>English</b> · <a href="README_CN.md">简体中文</a>
</p>

A full-stack, local-first **AI Desk Companion & Homelab Control Hub** connecting **M5Stack StackChan (CoreS3)**, **M5StickC Plus v1.1 + MiniJoyC Hat**, **Apple HomePod & Siri Shortcuts**, and a **multi-node Homelab cluster** (macOS / Linux / Synology NAS).

> Built for low latency, zero cloud lock-in, and rock-solid daily reliability.

---

## Preview

| Desk Command & 5-Node Homelab Dashboard | Siri & One-Tap Signed Shortcuts |
| :---: | :---: |
| ![Desk Dashboard](docs/images/desk-dashboard.png) | ![Siri & HomePod Setup](docs/images/siri-setup.png) |

---

## Architecture

```mermaid
flowchart LR
    Siri["iPhone / HomePod Siri<br/>(One-Tap Signed .shortcut)"] -->|"HTTP POST/GET (LAN)"| Hub
    StickC["M5StickC Plus v1.1<br/>+ MiniJoyC Hat<br/>(9-Page Desk Terminal)"] -->|"Wi-Fi REST + 16kHz PCM PTT"| Hub
    WebUI["Mobile / Desktop Web UI<br/>(:8768)"] --> Hub

    subgraph Hub["hub/ (Python aiohttp + MCP Bridge)"]
        Bridge["rest_bridge.py<br/>Fast-Path + 22s Anti-Timeout"]
        Voice["voice_engine.py<br/>Whisper STT + Edge TTS + Lip-Sync"]
        Cluster["cluster_monitor.py<br/>Async Multi-Node Telemetry"]
        Energy["energy_monitor.py<br/>Power & Cost Telemetry"]
        Vision["rog_vision_manager.py<br/>Posture / Sedentary Guard"]
        Music["rog_music_manager.py<br/>12-LED Audio Reactive Beat"]
    end

    Hub -->|"MCP / WebSocket"| SC["M5Stack StackChan CoreS3<br/>(Servos · Camera · LEDs · Avatars)"]
    Hub -->|"AirPlay 2 (pyatv)"| HP["HomePod mini(s)"]
    Hub -->|"OpenAI-compatible API"| LLM["Hermes / OpenClaw / Local LLM"]
    Cluster -->|"SSH / Local"| Nodes["macOS · Ubuntu · Synology NAS"]
```

---

## Key Features

### 1. `hub/` — StackChan Hub & Apple Ecosystem Bridge
- **Zero-Friction Siri & HomePod Integration**:
  - Generates **Apple-signed `.shortcut` files** (`build_siri_shortcuts.py`) for 1-tap iPhone/HomePod import — no manual JSON block wiring.
  - Supports **continuous multi-turn Siri conversation** (`找小智`) and **< 20 ms zero-input scene shortcuts** (`巡检主机`, `晚安小智`, `切换英语`, `专注模式`).
  - Native Siri voice routing (no AirPlay collision across rooms) + 22 s anti-timeout shield with automatic speaker fallback.
- **Hybrid AirPlay 2 Audio (`homepod_audio.py`)**:
  - Routes long briefings & English practice to selected HomePod minis while keeping casual quick replies on StackChan's built-in speaker.
- **5 Procedural 90-Frame Avatar Themes (`generate_avatars.py`)**:
  - `neon`, `cat`, `cyber`, `pixel`, `cream` — with async non-blocking theme switching and lip-sync animation.
- **5-Node Homelab Cluster & Energy Monitor (`cluster_monitor.py`, `energy_monitor.py`)**:
  - Asynchronous background polling of macOS, Linux, and Synology DSM (pure POSIX `sh`, zero Python required on NAS), keeping `/api/stick/status` under **5 ms**.
- **Desk Vision & Audio-Reactive LEDs (`rog_vision_agent.swift`, `rog_music_manager.py`)**:
  - Optional macOS Vision posture/sedentary reminders and 12-LED beat-reactive lighting.
- **Modern Web Dashboard (`siri_page.py`, `dashboard_page.py`, `energy_page.py`)**:
  - Responsive Apple/Linear-inspired UI for iPhone & desktop.

### 2. `stickc-buddy/` — M5StickC Plus v1.1 + MiniJoyC Hat Firmware (PlatformIO)
- **Multi-Page Wireless Desk Dashboard**:
  - Weather & clock, Voice Mode (Chinese / Grade-4 English), Avatar Theme switcher, HomePod Speaker router, Live StackChan Gimbal Radar with **MiniJoyC** low-latency steering, 5-Node Homelab Cluster monitor, Vision/Music controls, and Energy view.
- **Push-to-Talk Walkie-Talkie**:
  - Streams 16 kHz s16le mono PDM microphone audio directly to Hub; cleanly time-shares `GPIO0` between PDM Mic CLK and Hat I2C with 16-pulse I2C bus recovery.
- **2-Stage Hardware Deep Sleep**:
  - **Stage 1** (25 s idle on battery): backlight & ST7789 off, MPU6886 raise-to-wake + instant PTT.
  - **Stage 2** (3 min idle on battery): `M5.Axp.SetSleep()` + `esp_deep_sleep_start()` (~1–3 mA multi-day standby) with `GPIO37` hardware button wake & RTC page/brightness restore. Never deep-sleeps while on USB power.

#### M5StickC Plus Controls Quick Reference

| Control | Action |
| :--- | :--- |
| **Side Button B (Short Press)** | Switch across the 9 dashboard pages |
| **Front M5 Button (Hold)** | Push-to-Talk walkie-talkie (works from any page & Stage-1 sleep) |
| **Front M5 Button (Short Press)** | Page action (switch mode / theme / speaker / take photo / force cluster refresh) |
| **Power Button (Short Press)** | Cycle screen brightness (`68%` → `52%` → `36%` → sleep) |
| **MiniJoyC Stick (Page 4: Robot Head)** | Real-time pan/tilt steering; press stick center to re-center |
| **Front M5 Button (From Deep Sleep)** | Hardware `GPIO37` wake (~1.5 s Wi-Fi reconnect, restores previous page) |

---

## Hardware Used
- **M5Stack StackChan (CoreS3)**
- **M5Stack StickC Plus v1.1** (`ESP32-PICO-D4`) + **M5Stack MiniJoyC Hat** (`STM32F030F4`, `0x54`)
- **Mac host** (e.g., Mac mini) running `hub/`
- *(Optional)* **Apple HomePod mini(s)** & **Homelab nodes** (macOS / Linux / Synology NAS)

---

## Quick Start

### 1. Setup `hub/`
```bash
cd hub
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env with your LAN IP, LLM endpoint, and random STACKCHAN_SIRI_TOKEN
```

*(Optional)* Configure your Homelab cluster nodes:
```bash
mkdir -p avatars
cp cluster_hosts.example.json avatars/cluster_hosts.json
# Edit avatars/cluster_hosts.json with your SSH hosts
```

*(Optional)* Generate the 5 procedural avatar themes and one-tap Apple-signed Siri shortcuts:
```bash
python generate_avatars.py
python build_siri_shortcuts.py
```

Start the Hub:
```bash
./start.sh
```
Open `http://<YOUR_HUB_IP>:8768/` on iPhone Safari to manage speakers, test voice queries, and 1-tap import the signed Siri shortcuts.

### 2. Flash `stickc-buddy/`
```bash
cd stickc-buddy
cp include/secrets.example.h include/secrets.h
# Edit include/secrets.h with your Wi-Fi SSID, password, Hub IP, and token

pio run -t upload
```

---

## Voice, TTS/STT & HomePod Configuration

All voice pipeline settings live in `hub/.env` (see [`hub/.env.example`](hub/.env.example) for the complete template):

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `STACKCHAN_TTS_ENGINE` | `edge-tts` | TTS backend (`edge-tts` / `voicevox` / macOS fallback) |
| `STACKCHAN_EDGE_TTS_DEFAULT_VOICE` | `zh-CN-XiaoxiaoNeural` | Chinese TTS voice (e.g. `zh-CN-XiaoyiNeural`, `zh-CN-YunxiNeural`) |
| `STACKCHAN_ENGLISH_VOICE` | `en-US-EmmaMultilingualNeural` | English practice buddy TTS voice (`en-US-AriaNeural`, etc.) |
| `STACKCHAN_ENGLISH_RATE` | `-12%` | Slightly slower speech rate for English learning mode |
| `STACKCHAN_FASTER_WHISPER_MODEL` | `small` | Local Whisper STT model (`tiny` / `base` / `small` / `medium`) |
| `STACKCHAN_MAX_TURNS` | `12` | Max continuous follow-up turns before returning to idle |
| `STACKCHAN_QUIET_START_HOUR` / `END_HOUR` | `23` / `7` | Nighttime quiet hours (suppresses proactive voice alerts) |
| `STACKCHAN_HOMEPOD_VOLUME` | `60` | Default AirPlay 2 playback volume (`0–100`) |
| `STACKCHAN_HOMEPOD_LIPSYNC_DELAY_S` | `1.75` | AirPlay buffer offset so StackChan lip-sync matches HomePod audio |
| `STACKCHAN_MORNING_TARGET` | `living` | Dedicated HomePod key for morning briefings (`living`, `bedroom`, etc.) |
| `HERMES_API_URL` / `HERMES_API_MODEL` | `127.0.0.1:8642` | OpenAI-compatible LLM / Agent gateway endpoint & model name |

### Discovering Your HomePod Identifiers
Run `atvremote scan` inside `hub/.venv` to find each HomePod's MAC/identifier on your LAN:
```bash
hub/.venv/bin/atvremote scan
```
Put the discovered IDs into `HOMEPOD_TARGETS` in `hub/homepod_audio.py` and `STACKCHAN_HOMEPOD_IDS` in `hub/.env`.

---

## Security Notes
- All control endpoints are restricted to private LAN IPs and authenticated via `STACKCHAN_SIRI_TOKEN`.
- **Never commit** `hub/.env`, `hub/shortcuts_signed/`, `hub/logs/`, or `stickc-buddy/include/secrets.h` — all are excluded in `.gitignore`.
- Do not expose port `8768` directly to the public internet; use a LAN VPN (e.g. Tailscale / WireGuard / Surge) for remote access.

---

## License
[MIT](LICENSE)
