# ronlab-display

A compact desk display for the LILYGO T-Display-S3. The firmware renders clock,
telemetry, service status, gauges, and ticker cards from a small native C++ card
registry and fixed JSON templates.

The display is a thin client. It keeps fast-changing values in RAM, polls or receives
small feeds, and leaves upstream polling, sensor processing, and protocol logic to
homelab hosts or Cloudflare Workers.

## Hardware

- LILYGO T-Display-S3, non-touch
- ESP32-S3R8, 16 MB flash, 8 MB OPI PSRAM
- 320 x 170 landscape ST7789V display
- USB CDC serial at 115200 baud

The firmware pins GPIO15 high for LCD power and uses GPIO38 for PWM backlight control.

## Features

- Native clock card with local time from NTP
- Native card templates:
  - `gauge`
  - `key-value`
  - `status-grid`
  - `ticker`
- Local animated pet card with GPIO14 interaction
- HTTP and HTTPS feed polling
- Uptime Kuma public status and heartbeat push support
- StillWeather clearance gauge support
- USB CDC NDJSON telemetry and commands
- Wi-Fi Manager captive setup portal
- OTA updates with SHA-256 verification and ESP32 rollback support
- LittleFS card configuration
- Automatic day, evening, and night backlight levels

## Physical Controls

| Control | Action |
| --- | --- |
| GPIO14 short press | Cycle to the next card |
| GPIO14 long press | Trigger pet burst on the pet card; otherwise toggle manual screen sleep |
| GPIO0 short press | Run the active card action, or refresh an HTTP feed |
| GPIO0 double click | Pin or unpin the current card |
| GPIO0 long press | Check and apply OTA firmware |
| GPIO0 hold for 4 seconds | Request the Wi-Fi setup portal on reboot |

The clock card always remains the first card. Cards and their runtime values are kept
separate: card configuration persists in LittleFS, while feed values stay in RAM.

## Build and Install

Use VS Code with PlatformIO or run PlatformIO from a terminal.

1. Connect the T-Display-S3 by USB.
2. Optionally configure local secrets for the homelab profile as described below.
3. Build the default homelab firmware, or select the portable profile:

```powershell
pio run -e homelab
pio run -e portable
```

The `homelab` profile stages `decks/homelab.local.json` when present, otherwise
`decks/homelab-dev.json`, and copies existing `data/pet/*.bin` assets. The
`portable` profile stages `decks/portable-seed.json` and packs the `sunny-buddy`
preset. Both profiles stage files under `.pio/staged_fs/<environment>/`.

4. Flash the firmware when ready:

```powershell
pio run -e homelab -t upload
```

5. Open the serial monitor:

```powershell
pio device monitor --baud 115200
```

Build the homelab LittleFS image from its staged deck and pet assets:

```powershell
pio run -e homelab -t buildfs
```

For the portable profile, build its independent LittleFS image with:

```powershell
pio run -e portable -t buildfs
```

The pet card reads `/pet/bg.bin` and `/pet/sprite.bin` from LittleFS. With Pillow
installed (`python -m pip install Pillow`), initialize the named asset library:

```powershell
python scripts/pack_pet.py --init-library
```

The library in `assets/pet/` contains named backdrops, pet sprite folders, and
presets. Use `--list` to inspect it. Select a preset or combine a pet and
backdrop, then upload LittleFS:

```powershell
python scripts/pack_pet.py --preset midnight-cat
python scripts/pack_pet.py --pet buddy --backdrop beach --title "Buddy"
pio run -e homelab -t buildfs
```

The generated backdrop is raw little-endian RGB565 at 320 x 170 pixels. The sprite
is a horizontal strip of six 48 x 48 RGB565 frames; transparent pixels use `0xF81F`.
Each sprite folder accepts either `strip.png` or six named frames (`idle_0.png`,
`idle_1.png`, `walk_0.png`, `walk_1.png`, `burst_0.png`, `burst_1.png`).
Presets can update the `desk-pet` title in `data/cards.json`; use `--title` to
override it or `--no-title-sync` to leave the card configuration unchanged.

The project pins Arduino-ESP32 2.0.14 through espressif32 6.5.0 and TFT_eSPI 2.5.43.

## Initial Provisioning

On first boot, or after an NVS wipe, the firmware opens `ronlab-display-setup`.

1. Hold GPIO0 for 4 seconds to enter setup mode from an already booted device.
2. Join the `ronlab-display-setup` Wi-Fi access point.
3. Open `http://192.168.4.1`.
4. Select a Wi-Fi network.
5. Optionally enter an OTA manifest URL and Uptime Kuma push URL.
6. Save the settings. The firmware restarts with the new configuration.

The setup portal closes after 180 seconds and restarts the device.

You can also provision the device over USB NDJSON.

```json
{"type":"provision","ssid":"NetworkName","pass":"NetworkPassword","ota_url":"https://host.example/manifest.json","kuma_push":"https://status.example/api/push/token","reboot":true}
```

Provisioning requires at least one setting. An empty Wi-Fi password is supported for
open networks.

## Local Configuration

For homelab builds, create `include/secrets.h` for compile-time defaults. The file
is excluded from Git. Portable builds never include this file.
It can define:

| Macro | Purpose |
| --- | --- |
| `WIFI_SSID` | Default Wi-Fi SSID |
| `WIFI_PASSWORD` | Default Wi-Fi password |
| `OTA_MANIFEST_URL` | Default OTA manifest URL |
| `KUMA_BASE_URL` | Default Uptime Kuma base URL |
| `KUMA_SLUG` | Default public status-page slug |
| `KUMA_PUSH_URL` | Optional Uptime Kuma push URL |

Do not commit credentials or push-monitor tokens.

The firmware reads saved values from the `ronlab_cfg` NVS namespace first. Compile-time
values provide fallbacks. Use the setup portal or USB provisioning to update Wi-Fi,
OTA, and heartbeat settings.

The govee-watch H5075 cards use direct `http_get` URLs in `data/cards.json`.
Before uploading the deck, replace `<HOMELAB_IP>` with the homelab host address and
`<H5075_MAC_1>` / `<H5075_MAC_2>` with each registered sensor MAC in the corresponding
card URL. Card JSON URLs are literal and do not expand macros from `secrets.h`; keep
real LAN addresses and MACs out of tracked files.

## Card Configuration

The LittleFS file [data/cards.json](./data/cards.json) defines parameterized cards.
The clock card is always added automatically.

```json
{
  "cards": [
    {
      "schema": 1,
      "id": "homelab",
      "template": "status-grid",
      "title": "Homelab Status Example",
      "refresh_sec": 60,
      "source": {
        "type": "uptime_kuma",
        "base_url": "http://192.168.1.254:3001",
        "slug": "homelab"
      }
    }
  ]
}
```

Supported card fields:

| Field | Meaning |
| --- | --- |
| `schema` | Template schema version. Currently `1` |
| `id` | Unique card identifier |
| `template` | `gauge`, `key-value`, `status-grid`, `ticker`, or `pet` |
| `title` | Header text |
| `refresh_sec` | Minimum feed refresh interval |
| `source.type` | `none`, `local`, `http_get`, `serial`, `uptime_kuma`, or `stillweather` |
| `source.url` | Feed URL for `http_get` or `stillweather` |
| `source.base_url` | Uptime Kuma base URL |
| `source.slug` | Uptime Kuma public status-page slug |
| `source.site` | StillWeather site key |
| `mapping` | Dot-path mappings for template fields |
| `preview` | Optional initial values rendered before a live payload arrives |
| `action_url` | URL posted by the active-card GPIO0 short press |

Preview values are display-only: they do not count as a live payload or start the
stale timer. Empty cards show `--` placeholders. After a valid payload arrives, the
last values remain visible during feed interruptions; cards with a nonzero
`refresh_sec` receive a muted `OLD` header indicator after three refresh intervals
without another valid payload.

Card payload templates use these shapes:

```json
{"type":"telemetry","card":"my-gauge","value":42}
{"type":"telemetry","card":"my-key-value","items":[{"k":"CPU","v":"25%"},{"k":"RAM","v":"8 GB"}]}
{"type":"telemetry","card":"my-status","badges":[{"name":"Router","state":"UP"},{"name":"NAS","state":"DOWN"}]}
{"type":"telemetry","card":"my-ticker","rows":[{"p":"alice","s":"Online","m":"4 ms"}]}
```

For `gauge`, `mapping.value`, `mapping.unit`, `mapping.sub1`, and `mapping.sub2`
identify values in the incoming JSON object. `mapping.max` sets the gauge maximum.
The govee-watch v0.5.0 `GET /devices/{mac}` response maps directly to gauge fields
`temperature_f`, `humidity`, and `battery_pct`. The optional `mapping.sub1_label`
and `mapping.sub2_label` fields prefix their mapped values; those subtitles otherwise
render as raw values without units. The two H5075 cards use Fahrenheit as the primary
gauge value, with labeled humidity and battery-percent subtitles.

## USB Serial Commands

Connect at 115200 baud and send one NDJSON object or plain-text command per line.

| Input | Effect |
| --- | --- |
| `next` | Cycle to the next card |
| `ota` | Queue an OTA check |
| `info` | Print one NDJSON status object, including `fw`, `schema`, `profile`, `active_card`, `cards_count`, `rx_buf`, and `time_synced` |
| `{"type":"cmd","action":"next"}` | Cycle cards |
| `{"type":"cmd","action":"select","id":"homelab"}` | Select a card by ID |
| `{"type":"telemetry","card":"id","...":"payload"}` | Apply a card payload |
| `{"type":"cards_update","cards":[...]}` | Validate and save a cards configuration |
| `{"type":"wipe_nvs"}` | Clear Wi-Fi and OTA settings, then reboot |

The serial reader returns JSON status objects such as `{"ok":"provisioned"}` or
`{"err":"invalid_ndjson"}`.

The Windows sender at `scripts/sysmon_sender.py` streams desktop telemetry every 2.0
seconds by default. `--interval` can set another whole-second interval. After opening
the serial port, it waits 150 ms and sends a `time_sync` epoch packet; telemetry mode
repeats that packet every 900 seconds. DTR and RTS are held low while opening the
serial port to avoid unintended board resets. The sender then requests `info` and
reports firmware, profile, schema, and active card; it warns about incompatible schema
or a receive buffer smaller than 4096 bytes.

Push a local deck and exit:

```powershell
.\.venv\Scripts\python.exe scripts\sysmon_sender.py --port COM3 --push-deck decks\homelab-dev.json
```

Add `--stream` to continue telemetry after the device acknowledges the deck update.
Deck files may be a top-level cards array or an object containing a `cards` array.
The sender checks the compact NDJSON update against the reported `rx_buf` before
writing it, defaulting to 8192 bytes if `rx_buf` is unavailable.

## Desktop Companion (Experimental)

The `companion/` Python package provides a single-owner serial worker, a `sysmon`
collector, and a deck-file watcher. Only `SerialWorker` opens or writes to the USB
serial handle. UI code should pass command dictionaries to
`SerialWorker.enqueue_control()` and read the connection snapshot with
`SerialWorker.get_status()`. On connection, the worker drains stale input after its
initial time sync, ignores non-JSON boot output, and retries its `info` request once
with a 1.5-second response window. The optional `DeckWatcher` observes a selected
`decks/*.json` file every 500 ms, waits 200 ms after a detected change, retries
transient reads, and enqueues compact `cards_update` objects.
`decks/homelab-dev.json` is copied from the device's default deck, while
`decks/portable-seed.json` is a minimal portable starter.

Launch the tray app from the repository root without a console window:

```powershell
.\.venv\Scripts\pythonw.exe companion\tray_app.py
```

The tray menu reports connection and firmware status, pauses or resumes telemetry,
switches cards and active decks, and opens the USB provisioning form. `--port`,
`--deck`, `--interval`, and `--paused` configure startup; the default deck is
`decks\homelab-dev.json`. The “Launch with Windows” toggle writes only to the current
user's `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` key and does not request
administrator access.

Install the companion dependencies from the repository root with
`.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.
The companion is outbound-only and does not create listening sockets.

## OTA

An OTA manifest uses this JSON shape:

```json
{
  "version": "0.3.0",
  "url": "https://host.example/firmware.bin",
  "sha256": "64-character lowercase or uppercase hex SHA-256"
}
```

The updater checks that the remote version is newer, downloads the binary over HTTPS
or an RFC1918 HTTP URL, computes SHA-256, verifies the digest, writes the inactive OTA
slot, marks it bootable, and reboots. ESP32 automatic rollback validation cancels the
pending state after a successful boot.

If the configuration contains no OTA manifest URL, GPIO0 OTA checks report a bad URL.

## Source Layout

| Path | Purpose |
| --- | --- |
| [src/main.cpp](./src/main.cpp) | Startup, controls, serial NDJSON, and tasks |
| [src/hal/](./src/hal/) | T-Display-S3 hardware and button handling |
| [src/engine/](./src/engine/) | Card registry, models, and NVS configuration |
| [src/net/](./src/net/) | Wi-Fi, HTTP feeds, Kuma, and OTA |
| [src/templates/](./src/templates/) | Card rendering |
| [scripts/pack_pet.py](./scripts/pack_pet.py) | Pet library management and RGB565 packing |
| [assets/pet/](./assets/pet/) | Named pet sprites, backdrops, and presets |
| [data/pet/](./data/pet/) | LittleFS pet runtime binaries |
| [include/board_config.h](./include/board_config.h) | Pins, display geometry, timing, and version |
| [include/secrets.h](./include/secrets.h) | Local credentials and endpoint fallbacks |
| [data/cards.json](./data/cards.json) | Default LittleFS card configuration |

## Project Governance

This firmware follows the [ronlab-standards](https://github.com/EcstaticTech/ronlab-standards)
project conventions. Project-specific rules live in [AGENTS.md](./AGENTS.md).

The firmware keeps payloads under the thin-client limit and does not assume extra
sensors or USB host peripherals beyond the T-Display-S3 GPIO budget.