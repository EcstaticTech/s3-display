#pragma once

#define WIFI_SSID        "example"
#define WIFI_PASSWORD    "example"

// RFC1918 LAN HTTP is allowed per AGENTS.md; off-LAN URLs must use HTTPS
#define OTA_MANIFEST_URL "http://192.168.1.254:8080/manifest.json"

// Uptime Kuma base URL (RFC1918 LAN HTTP or HTTPS via Cloudflare Tunnel, no trailing slash)
#define KUMA_BASE_URL    "http://192.168.1.254:3001"
#define KUMA_SLUG        "example"

// Optional: Uptime Kuma Push monitor URL (leave "" to disable outbound heartbeat)
#define KUMA_PUSH_URL    "http://192.168.1.245:3001/api/push/<exampleToken>"// http://192.168.1.91:8765/devices/<H5075_MAC>

// govee-watch H5075 cards use literal URLs in data/cards.json; URLs there do not
// expand secrets.h macros. Replace both placeholders before uploading the deck:
// http://<HOMELAB_IP>:8765/devices/<H5075_MAC>