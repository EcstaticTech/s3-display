# AGENTS.md — ronlab-display

Governance entry point for **ronlab-display** (LILYGO T-Display-S3 desk display firmware).
Inherits voice, design tokens, triage, and workflow rules from `ronlab-standards`
(`https://github.com/EcstaticTech/ronlab-standards`). Do not duplicate upstream rules here.

## Scope & Architecture

- **Owner:** `ron` (`EcstaticTech`) — Apache 2.0 license.
- **Target Hardware:** LILYGO T-Display-S3 (non-touch, ESP32-S3R8, 16 MB Flash, 8 MB OPI PSRAM,
  170x320 ST7789V 8-bit parallel LCD, stock black shell).
- **Thin-Client Rule:** The MCU only renders compact feeds (under 4 KB per payload). Upstream
  polling, radar tiles, ADS-B DSP, and BLE protocol logic stay on homelab hosts or Cloudflare.
- **Runtime:** Compiled C++ shell (PlatformIO / Arduino-ESP32) rendering native cards (Clock,
  2-button mini-games, local animated pet) and fixed JSON templates (`gauge`, `key-value`,
  `status-grid`, `ticker`, `pet`) versioned with `"schema": 1`. MicroPython is the fallback if
  templates prove too rigid.
- **Default Feeds:** Uptime Kuma `/status/homelab` (via `/api/status-page/homelab`), desktop
  task-manager telemetry over USB CDC serial or LAN HTTP push, `stillWeather` clearance gauge,
  `govee-watch` LAN HTTP API, and Pi Zero 2 W `pyaware` top-N aircraft JSON.
- **Gift Reach Goal:** Curated for technical recipients using WiFiManager captive-portal setup,
  public feeds / `ronlab.site` public endpoints, and GitHub `/releases/latest` OTA manifests.

## Hardware & Firmware Hard Rules

- **Pins & Controls:** Set `GPIO15` `HIGH` at boot for LCD power. `GPIO14` cycles cards (short
  press) and triggers card actions (long press). `GPIO0` (`BOOT`) is a strapping pin—never bind
  long-press gestures to it; reserve `GPIO0` + side `RST` tap for recovery/provisioning reset.
- **GPIO Budget:** Display bus and OPI PSRAM consume nearly all pins. Reject tasks assuming
  extra sensors, buttons, or USB-OTG host peripherals (such as direct RTL-SDR attachment).
- **OTA Verification Order:** Fetch manifest → verify `version > current` → stream binary over
  HTTPS (or RFC1918 LAN HTTP) while computing SHA-256 → verify digest *before* writing inactive
  OTA slot → set bootable → automatic rollback if health check fails. Never pin a single TLS cert;
  use the standard root CA bundle.
- **Flash & Display Hygiene:** Keep fast-changing feed values in RAM; throttle LittleFS writes to
  prevent flash wear. Include PWM backlight dimming (`GPIO38`) and a night screen-off schedule.
- **Version Pinning:** Pin `platform = espressif32@6.5.0` (Arduino-ESP32 `2.0.14`) and `TFT_eSPI`
  in `platformio.ini` so `Setup206_LilyGo_T_Display_S3.h` does not regress across core updates.

## Open Questions

- None blocking Phase 0. Defer new architectural ambiguity to `ron` before implementing.