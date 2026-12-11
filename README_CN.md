# StackChan Desk Hub & M5StickC Plus Buddy

<p align="center">
  <a href="https://github.com/prokiki/stackchan-desk-hub/actions/workflows/ci.yml"><img src="https://github.com/prokiki/stackchan-desk-hub/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-34d399.svg" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/Python-3.12+-38bdf8.svg" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/PlatformIO-ESP32-fbbf24.svg" alt="PlatformIO ESP32">
  <img src="https://img.shields.io/badge/Hardware-M5Stack%20CoreS3%20%2B%20StickC%20Plus-a78bfa.svg" alt="M5Stack">
</p>

<p align="center">
  <a href="README.md">English</a> · <b>简体中文</b>
</p>

一套本地优先、全栈打通的 **AI 桌面伴侣与 Homelab 控制中枢**：将 **M5Stack StackChan (CoreS3)**、**M5StickC Plus v1.1 + MiniJoyC 摇杆帽**、**Apple HomePod & Siri 快捷指令**，以及 **多节点 Homelab 集群（macOS / Linux / 群晖 NAS）** 融为一体。

> 设计目标：**极低延迟、零云端绑定、稳定耐用、开箱即用**。

---

## 界面预览

| 桌面总控 & 5 节点 Homelab / 能耗看板 | Siri & HomePod 一键导入签名捷径 |
| :---: | :---: |
| ![桌面总控看板](docs/images/desk-dashboard.png) | ![Siri 与 HomePod 配置](docs/images/siri-setup.png) |

---

## 系统架构

```mermaid
flowchart LR
    Siri["iPhone / HomePod Siri<br/>（一键导入签名 .shortcut）"] -->|"局域网 HTTP"| Hub
    StickC["M5StickC Plus v1.1<br/>+ MiniJoyC 摇杆帽<br/>（9 页无线桌面终端）"] -->|"Wi-Fi REST + 16kHz PCM 对讲"| Hub
    WebUI["手机 / 电脑 Web 控制台<br/>(:8768)"] --> Hub

    subgraph Hub["hub/（Python aiohttp + MCP 桥接中枢）"]
        Bridge["rest_bridge.py<br/>本地快通道 + 22s 防超时兜底"]
        Voice["voice_engine.py<br/>Whisper 语音识别 + Edge TTS + 口型同步"]
        Cluster["cluster_monitor.py<br/>异步多节点集群监控"]
        Energy["energy_monitor.py<br/>能耗与负载统计"]
        Vision["rog_vision_manager.py<br/>坐姿与久坐护眼提醒"]
        Music["rog_music_manager.py<br/>12 颗灯珠音频律动"]
    end

    Hub -->|"MCP / WebSocket"| SC["M5Stack StackChan CoreS3<br/>（双轴舵机 · 摄像头 · RGB灯 · 表情）"]
    Hub -->|"AirPlay 2 (pyatv)"| HP["HomePod mini 多房间音箱"]
    Hub -->|"OpenAI 兼容接口"| LLM["Hermes / OpenClaw / 本地大模型"]
    Cluster -->|"SSH / 本地采集"| Nodes["macOS · Ubuntu · 群晖 NAS"]
```

---

## 核心特性

### 1. `hub/` — StackChan 控制中枢 & Apple 生态桥接
- **顺手的 Siri & HomePod 深度联动**
  - 提供 [build_siri_shortcuts.py](hub/build_siri_shortcuts.py) 自动生成 **Apple 官方签名 `.shortcut` 文件**，iPhone Safari 点一下即可一键导入，彻底告别手动拼 JSON 快捷指令。
  - 支持 **多轮连续追问对话（`找小智`）** 与 **< 20 ms 零追问直达场景**（`巡检主机`、`晚安小智`、`切换英语`、`专注模式`）。
  - 默认由发问的那台 iPhone / HomePod 原声直出回复（零 AirPlay 延迟、不跨房间抢音箱），桌面 StackChan 静音同步表情与口型；内置 **22 秒防超时兜底**，复杂问题超时后后台算完自动音箱补播，Siri 绝不报错。
- **混合 AirPlay 2 音频路由（`homepod_audio.py`）**
  - 支持在客厅 / 主卧多台 HomePod mini 与 StackChan 自带喇叭之间免配对秒切；混合模式下晨报与英语陪练走 HomePod 高音质，日常闲聊走自带喇叭零延迟。
- **5 套 90 帧动态程序化头像主题（`generate_avatars.py`）**
  - 内置 `霓虹 (neon)`、`小猫 (cat)`、`赛博 (cyber)`、`像素 (pixel)`、`奶油 (cream)` 五套流畅动画表情，支持异步非阻塞秒切与口型同步。
- **多节点 Homelab 集群 & 能耗监控（`cluster_monitor.py`、`energy_monitor.py`）**
  - 后台异步采集 macOS、Ubuntu Linux 与群晖 DSM（纯 POSIX `sh`，群晖免装 Python）的 CPU、内存、AI 任务状态与磁盘余量，`/api/stick/status` 响应稳定 `< 5 ms`。
- **桌面视觉护眼 & 声控律动灯（`rog_vision_agent.swift`、`rog_music_manager.py`）**
  - 可选开启 macOS 端坐姿/久坐护眼提醒与 12 颗 RGB 灯珠音频律动。
- **高颜值移动端 / 桌面端 Web 控制台（`siri_page.py`、`dashboard_page.py`、`energy_page.py`）**
  - Apple / Linear 风格深色毛玻璃界面，局域网打开 `:8768` 即可一键管理全部设备与导入快捷指令。

### 2. `stickc-buddy/` — M5StickC Plus v1.1 + MiniJoyC 摇杆固件（PlatformIO）
- **9 页无线桌面仪表盘**
  - 涵盖：天气时钟主页、中英对话模式、5 套头像切换、HomePod 发声设备切换、**StackChan 云台实时雷达 + MiniJoyC 低延迟摇杆操控**、5 节点 Homelab 集群监控、视觉/音乐氛围控制与能耗面板。
- **按住即说无线对讲机（Push-to-Talk）**
  - 实时流式推送 16 kHz s16le 单声道 PDM 麦克风音频至 Hub；干净分时复用 `GPIO0`（PDM 时钟与 Hat I2C 共用）并内置 16 脉冲 I2C 总线恢复机制。
- **两段式硬件深度休眠（告别过夜掉电）**
  - **第 1 段浅熄屏**（电池供电无操作 25 秒）：关背光与屏幕、保留 MPU6886 抬腕秒亮与按住 M5 秒对讲。
  - **第 2 段硬件 Deep Sleep**（浅熄屏满 3 分钟仍无人动）：调用官方 `M5.Axp.SetSleep()` + `esp_deep_sleep_start()`，整机功耗降至约 **1–3 mA**（轻松待机数天）；短按正面 **M5 键（`GPIO37`）** 硬件唤醒并从 RTC 内存自动恢复休眠前页面与亮度。插着 USB 供电时永不进深度休眠。

#### M5StickC Plus 按键与摇杆操作速查

| 按键 / 摇杆 | 功能说明 |
| :--- | :--- |
| **侧键 B（短按）** | 循环切换 9 个功能页面 |
| **正面 M5 键（长按）** | 无线对讲机（任意页面或浅熄屏下均支持按住即说） |
| **正面 M5 键（短按）** | 触发当前页快捷操作（切模式 / 换头像 / 切音箱 / 拍照识物 / 立即刷新集群） |
| **电源键（短按）** | 循环调节亮度（`68%` → `52%` → `36%` → 熄屏） |
| **MiniJoyC 摇杆（云台页）** | 实时操控 StackChan 头部转向；按下摇杆中键一键回正 |
| **正面 M5 键（深度休眠时）** | `GPIO37` 硬件唤醒（约 1.5 秒重连 Wi-Fi 并自动恢复休眠前页面） |

---

## 硬件清单
- **M5Stack StackChan (CoreS3)**
- **M5Stack StickC Plus v1.1**（`ESP32-PICO-D4`）+ **M5Stack MiniJoyC Hat**（`STM32F030F4`，`0x54`）
- **常开主机**（如 Mac mini）运行 `hub/`
- *（可选）* **Apple HomePod mini** 与 **Homelab 主机**（macOS / Linux / 群晖 NAS）

---

## 快速开始

### 1. 部署 `hub/`
```bash
cd hub
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# 编辑 .env，填入你的局域网 IP、大模型接口地址和随机生成的 STACKCHAN_SIRI_TOKEN
```

*（可选）* 配置你的 Homelab 集群监控节点：
```bash
mkdir -p avatars
cp cluster_hosts.example.json avatars/cluster_hosts.json
# 编辑 avatars/cluster_hosts.json，填入你的 SSH 主机与用户名
```

*（可选）* 生成 5 套动态头像主题与一键导入的 Apple 签名 Siri 快捷指令：
```bash
python generate_avatars.py
python build_siri_shortcuts.py
```

启动服务：
```bash
./start.sh
```
用 iPhone Safari 打开 `http://<你的Hub局域网IP>:8768/`，即可在网页里管理发声设备、试问 AI，并一键导入所有已签名的 Siri 快捷指令。

### 2. 烧录 `stickc-buddy/` 固件
```bash
cd stickc-buddy
cp include/secrets.example.h include/secrets.h
# 编辑 include/secrets.h，填入你的 Wi-Fi 名称、密码、Hub IP 与 Token

pio run -t upload
```

---

## 语音、TTS/STT 与 HomePod 配置说明

所有语音识别（Whisper）、语音合成（Edge-TTS）、英语陪练、VAD 静音判定与 HomePod 播放参数均通过 `hub/.env` 统一配置（完整模板见 [`hub/.env.example`](hub/.env.example)）：

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `STACKCHAN_TTS_ENGINE` | `edge-tts` | 语音合成引擎（支持 `edge-tts` / `voicevox` / macOS 本地回退） |
| `STACKCHAN_EDGE_TTS_DEFAULT_VOICE` | `zh-CN-XiaoxiaoNeural` | 中文播报音色（可选 `zh-CN-XiaoyiNeural`、`zh-CN-YunxiNeural` 等） |
| `STACKCHAN_ENGLISH_VOICE` | `en-US-EmmaMultilingualNeural` | 英语陪练模式音色（可选 `en-US-AriaNeural` 等） |
| `STACKCHAN_ENGLISH_RATE` | `-12%` | 英语陪练语速（略微放慢，方便孩子跟读） |
| `STACKCHAN_FASTER_WHISPER_MODEL` | `small` | 本地语音识别模型（`tiny` / `base` / `small` / `medium`） |
| `STACKCHAN_MAX_TURNS` | `12` | 单次唤醒最大连续多轮对话轮数 |
| `STACKCHAN_QUIET_START_HOUR` / `END_HOUR` | `23` / `7` | 夜间免打扰时段（屏蔽主动语音打扰） |
| `STACKCHAN_HOMEPOD_VOLUME` | `60` | HomePod AirPlay 2 默认播报音量（`0–100`） |
| `STACKCHAN_HOMEPOD_LIPSYNC_DELAY_S` | `1.75` | AirPlay 缓冲补偿秒数，让 StackChan 口型动画与 HomePod 发声对齐 |
| `STACKCHAN_MORNING_TARGET` | `living` | 每日早报固定发声 HomePod（如 `living` / `bedroom`） |
| `HERMES_API_URL` / `HERMES_API_MODEL` | `127.0.0.1:8642` | OpenAI 兼容大模型 / Agent 网关地址与模型名 |

### 获取局域网 HomePod 设备标识
在 `hub/.venv` 环境下运行 `atvremote scan`，即可扫描出家里所有 HomePod 的局域网标识（MAC / Identifier）：
```bash
hub/.venv/bin/atvremote scan
```
将扫描到的标识填入 `hub/homepod_audio.py` 中的 `HOMEPOD_TARGETS` 及 `hub/.env` 中的 `STACKCHAN_HOMEPOD_IDS` 即可免配对秒切发声设备。

---

## 安全说明
- 所有控制接口均限制仅允许局域网私有 IP 访问，并强制校验 `STACKCHAN_SIRI_TOKEN`。
- **切勿提交** `hub/.env`、`hub/shortcuts_signed/`、`hub/logs/` 与 `stickc-buddy/include/secrets.h`（均已写入 `.gitignore`）。
- 请勿将 `8768` 端口直接映射到公网；外网访问请通过 Tailscale / WireGuard 等局域网 VPN。

---

## 开源协议
[MIT](LICENSE)
