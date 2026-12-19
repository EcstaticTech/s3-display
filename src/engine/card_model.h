#pragma once
#include <Arduino.h>
#include <vector>

enum class CardTemplate : uint8_t {
  NATIVE_CLOCK = 0,
  GAUGE,
  KEY_VALUE,
  STATUS_GRID,
  TICKER,
  PET,
  UNSUPPORTED
};

enum class FeedSourceType : uint8_t {
  NONE = 0,
  HTTP_GET,
  SERIAL_PUSH,
  UPTIME_KUMA,
  STILLWEATHER,
  LOCAL
};

struct KeyValueItem {
  String label;
  String value;
  uint16_t color = 0xFFFF; // TFT_WHITE
};

struct StatusBadgeItem {
  String name;
  String state; // "UP", "DOWN", "WARN"
  String uptime;
  String ping;
};

struct TickerRowItem {
  String primary;
  String secondary;
  String metric;
};

// Volatile feed state kept strictly in RAM (never written to LittleFS)
struct CardRuntimeData {
  bool valid = false;
  bool hasData = false;
  bool stale = false;
  uint32_t lastUpdatedMs = 0;
  uint32_t lastPollMs = 0;
  String errorMsg;

  // Gauge fields
  float gaugeValue = 0.0f;
  float gaugeMin = 0.0f;
  float gaugeMax = 100.0f;
  String gaugeUnit;
  String sub1;
  String sub2;

  // Structured list fields
  std::vector<KeyValueItem> kvItems;
  std::vector<StatusBadgeItem> badges;
  std::vector<TickerRowItem> rows;
};

struct CardConfig {
  uint8_t schema = 1;
  String id;
  String title;
  CardTemplate templ = CardTemplate::NATIVE_CLOCK;
  uint32_t refreshSec = 30;

  FeedSourceType sourceType = FeedSourceType::NONE;
  String sourceUrl;
  String kumaSlug;
  String siteKey;
  String actionUrl; // Optional HTTP POST/GET triggered on GPIO14 long press

  // Dot-path field mappings (e.g., "$.clearance_min")
  String mapValue;
  String mapUnit;
  String mapSub1;
  String mapSub1Label;
  String mapSub2;
  String mapSub2Label;
  String mapSub1Unit;
  String mapSub2Unit;
  String mapSub2Low;
  String mapSub2High;
  float gaugeMin = 0.0f;
  float gaugeMax = 100.0f;

  // Desk-pet template configuration
  String petBackdropPath = "/pet/bg.bin";
  String petSpritePath = "/pet/sprite.bin";
  uint8_t petFrameW = 48;
  uint8_t petFrameH = 48;
  uint8_t petFps = 6;
  bool petShowClock = true;

  CardRuntimeData runtime;
};

inline bool isCardStale(const CardConfig& card, uint32_t nowMs) {
  if (!card.runtime.hasData || card.refreshSec == 0) {
    return false;
  }
  const uint32_t elapsedMs =
      static_cast<uint32_t>(nowMs - card.runtime.lastUpdatedMs);
  const uint64_t staleAfterMs = static_cast<uint64_t>(card.refreshSec) * 3000ULL;
  return static_cast<uint64_t>(elapsedMs) > staleAfterMs;
}