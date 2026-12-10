#pragma once

// Copy this file to `include/secrets.h` (gitignored) and fill in your credentials.

static const char* WIFI_SSID = "YOUR_WIFI_SSID";
static const char* WIFI_PASS = "YOUR_WIFI_PASSWORD";

// LAN IP & port of the machine running `hub/rest_bridge.py`
static const char* HUB_HOST  = "192.168.1.100";
static constexpr uint16_t HUB_PORT = 8768;

// Must match `STACKCHAN_SIRI_TOKEN` in `hub/.env`
static const char* HUB_TOKEN = "replace-with-random-token";
