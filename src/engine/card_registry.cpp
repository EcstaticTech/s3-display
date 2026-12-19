#include "card_registry.h"
#include <LittleFS.h>
#include <TFT_eSPI.h>
#include <math.h>
#include <stdlib.h>
#include "config/profile_config.h"

constexpr const char* CARDS_PATH = "/cards.json";
constexpr const char* CARDS_TEMP_PATH = "/cards.json.tmp";

CardConfig makeDefaultClock() {
  CardConfig clk;
  clk.schema = 1;
  clk.id = "clock";
  clk.title = "ronlab-display";
  clk.templ = CardTemplate::NATIVE_CLOCK;
  clk.refreshSec = 1;
  clk.sourceType = FeedSourceType::NONE;
  return clk;
}

bool CardRegistry::begin() {
  _cards.clear();
  loadDefaultClock();

  if (!LittleFS.begin(true)) {
    return false;
  }

  if (LittleFS.exists(CARDS_PATH)) {
    File f = LittleFS.open(CARDS_PATH, "r");
    if (f) {
      String content = f.readString();
      f.close();
      parseCardsJson(content);
    }
  }
  return true;
}

void CardRegistry::loadDefaultClock() {
  _cards.push_back(makeDefaultClock());
}

CardTemplate CardRegistry::parseTemplateName(const String& name) {
  if (name == "gauge") return CardTemplate::GAUGE;
  if (name == "key-value") return CardTemplate::KEY_VALUE;
  if (name == "status-grid") return CardTemplate::STATUS_GRID;
  if (name == "ticker") return CardTemplate::TICKER;
  if (name == "pet") return CardTemplate::PET;
  return CardTemplate::UNSUPPORTED;
}

bool CardRegistry::parseCardsJson(const String& jsonStr) {
  JsonDocument doc;
  if (deserializeJson(doc, jsonStr) != DeserializationError::Ok) {
    return false;
  }

  JsonArrayConst arr = doc["cards"].as<JsonArrayConst>();
  if (arr.isNull()) return false;

  std::vector<CardConfig> parsedCards;
  parsedCards.push_back(makeDefaultClock());

  for (JsonObjectConst obj : arr) {
    CardConfig c;
    c.schema = obj["schema"] | 1;
    c.id = obj["id"] | "";
    c.title = obj["title"] | c.id;
    c.refreshSec = obj["refresh_sec"] | 30;

    if (c.schema != 1) {
      c.templ = CardTemplate::UNSUPPORTED;
    } else {
      c.templ = parseTemplateName(obj["template"] | "");
    }

    JsonObjectConst src = obj["source"].as<JsonObjectConst>();
    String sType = src["type"] | "none";
    if (sType == "http_get") {
      c.sourceType = FeedSourceType::HTTP_GET;
      c.sourceUrl = src["url"] | "";
    } else if (sType == "serial") {
      c.sourceType = FeedSourceType::SERIAL_PUSH;
    } else if (sType == "uptime_kuma") {
      c.sourceType = FeedSourceType::UPTIME_KUMA;
      c.sourceUrl = src["base_url"] | KUMA_BASE_URL;
      c.kumaSlug = src["slug"] | KUMA_SLUG;
    } else if (sType == "stillweather") {
      c.sourceType = FeedSourceType::STILLWEATHER;
      c.sourceUrl = src["url"] | "https://stillweather-lightning.ronlab.workers.dev/status";
      c.siteKey = src["site"] | "stillwater";
    } else if (sType == "local") {
      c.sourceType = FeedSourceType::LOCAL;
    }
    c.actionUrl = obj["action_url"] | "";

    JsonObjectConst pet = obj["pet"].as<JsonObjectConst>();
    c.petBackdropPath = pet["backdrop"] | "/pet/bg.bin";
    c.petSpritePath = pet["sprite"] | "/pet/sprite.bin";
    c.petFrameW = pet["frame_w"] | 48;
    c.petFrameH = pet["frame_h"] | 48;
    c.petFps = pet["fps"] | 6;
    c.petShowClock = pet["show_clock"] | true;

    JsonObjectConst map = obj["mapping"].as<JsonObjectConst>();
    c.mapValue = map["value"] | "";
    c.mapUnit  = map["unit"] | "";
    c.mapSub1  = map["sub1"] | "";
    c.mapSub1Label = map["sub1_label"] | "";
    c.mapSub2  = map["sub2"] | "";
    c.mapSub2Label = map["sub2_label"] | "";
    c.mapSub1Unit = map["sub1_unit"] | "";
    c.mapSub2Unit = map["sub2_unit"] | "";
    c.mapSub2Low = map["sub2_low"] | "";
    c.mapSub2High = map["sub2_high"] | "";
    c.gaugeMin = map["min"] | 0.0f;
    c.gaugeMax = map["max"] | 100.0f;
    c.runtime.gaugeMin = c.gaugeMin;
    c.runtime.gaugeMax = c.gaugeMax;
    c.runtime.gaugeUnit = c.mapUnit;

    // Seed optional initial preview values from cards.json if present
    if (!obj["preview"].isNull()) {
      c.runtime.valid = true;
      c.runtime.gaugeValue = obj["preview"]["value"] | 0.0f;
      c.runtime.gaugeUnit  = c.mapUnit;
      c.runtime.sub1       = obj["preview"]["sub1"] | "";
      c.runtime.sub2       = obj["preview"]["sub2"] | "";
      if (c.runtime.sub1.length() > 0 && c.mapSub1Label.length() > 0) {
        c.runtime.sub1 = c.mapSub1Label + ": " + c.runtime.sub1;
      }
      if (c.runtime.sub1.length() > 0 && c.mapSub1Unit.length() > 0) {
        c.runtime.sub1 += c.mapSub1Unit;
      }
      if (c.runtime.sub2.length() > 0 && c.mapSub2Label.length() > 0) {
        c.runtime.sub2 = c.mapSub2Label + ": " + c.runtime.sub2;
      }
      if (c.runtime.sub2.length() > 0 && c.mapSub2Unit.length() > 0) {
        c.runtime.sub2 += c.mapSub2Unit;
      }
      for (JsonObjectConst kv : obj["preview"]["items"].as<JsonArrayConst>()) {
        KeyValueItem item;
        item.label = kv["k"] | "";
        item.value = kv["v"] | "";
        item.color = TFT_WHITE;
        c.runtime.kvItems.push_back(item);
      }
      for (JsonObjectConst bg : obj["preview"]["badges"].as<JsonArrayConst>()) {
        c.runtime.badges.push_back(
            StatusBadgeItem{String(bg["name"] | ""), String(bg["state"] | "UP"),
                            String(bg["uptime"] | ""), String(bg["ping"] | "")});
      }
      for (JsonObjectConst rw : obj["preview"]["rows"].as<JsonArrayConst>()) {
        c.runtime.rows.push_back(
            TickerRowItem{String(rw["p"] | ""), String(rw["s"] | ""), String(rw["m"] | "")});
      }
    }

    if (c.id.length() > 0) {
      parsedCards.push_back(c);
    }
  }

  _cards.swap(parsedCards);
  _activeIdx = 0;
  String defaultCard = doc["default_card"] | "";
  if (defaultCard.length() > 0) {
    for (size_t i = 0; i < _cards.size(); i++) {
      if (_cards[i].id == defaultCard) {
        _activeIdx = i;
        break;
      }
    }
  }
  return true;
}

bool CardRegistry::saveCardsIfChanged(const String& rawJson) {
  if (!validateCardsJson(rawJson)) return false;

  JsonDocument input;
  if (deserializeJson(input, rawJson) != DeserializationError::Ok) return false;
  JsonDocument canonical;
  canonical["cards"].set(input["cards"]);
  if (!input["default_card"].isNull()) {
    canonical["default_card"].set(input["default_card"]);
  }
  String canonicalJson;
  serializeJson(canonical, canonicalJson);

  if (LittleFS.exists(CARDS_PATH)) {
    File f = LittleFS.open(CARDS_PATH, "r");
    if (f) {
      String existing = f.readString();
      f.close();
      if (existing == canonicalJson) {
        if (!parseCardsJson(canonicalJson)) return false;
        return true;
      }
    }
  }

  std::vector<CardConfig> previousCards = _cards;
  size_t previousActiveIdx = _activeIdx;
  if (!parseCardsJson(canonicalJson)) return false;

  LittleFS.remove(CARDS_TEMP_PATH);
  File f = LittleFS.open(CARDS_TEMP_PATH, "w");
  if (!f) {
    _cards.swap(previousCards);
    _activeIdx = previousActiveIdx;
    return false;
  }
  size_t written = f.print(canonicalJson);
  f.flush();
  f.close();
  if (written != canonicalJson.length() || !LittleFS.rename(CARDS_TEMP_PATH, CARDS_PATH)) {
    LittleFS.remove(CARDS_TEMP_PATH);
    _cards.swap(previousCards);
    _activeIdx = previousActiveIdx;
    return false;
  }
  return true;
}

bool CardRegistry::validateCardsJson(const String& rawJson) const {
  JsonDocument doc;
  if (deserializeJson(doc, rawJson) != DeserializationError::Ok) return false;

  JsonArrayConst cards = doc["cards"].as<JsonArrayConst>();
  if (cards.isNull() || cards.size() == 0) return false;

  std::vector<String> ids;
  for (JsonObjectConst obj : cards) {
    int schema = obj["schema"] | 0;
    if (schema != 1) return false;
    String id = obj["id"] | "";
    if (id.length() == 0 || id == "clock") return false;
    for (const String& existingId : ids) {
      if (existingId == id) return false;
    }
    ids.push_back(id);

    String templateName = obj["template"] | "";
    if (templateName != "gauge" &&
        templateName != "key-value" &&
        templateName != "status-grid" &&
        templateName != "ticker" &&
        templateName != "pet") {
      return false;
    }

    JsonObjectConst src = obj["source"].as<JsonObjectConst>();
    if (src.isNull()) return false;
    String sourceType = src["type"] | "none";
    if (sourceType != "none" &&
        sourceType != "http_get" &&
        sourceType != "serial" &&
        sourceType != "uptime_kuma" &&
        sourceType != "stillweather" &&
        sourceType != "local") {
      return false;
    }
  }
  return true;
}

void CardRegistry::clampActiveIndex() {
  if (_cards.empty()) {
    _activeIdx = 0;
  } else if (_activeIdx >= _cards.size()) {
    _activeIdx = _cards.size() - 1;
  }
}

void CardRegistry::nextCard() {
  if (_cards.empty()) return;
  _activeIdx = (_activeIdx + 1) % _cards.size();
}

bool CardRegistry::selectCardById(const String& id) {
  for (size_t i = 0; i < _cards.size(); i++) {
    if (_cards[i].id == id) {
      _activeIdx = i;
      return true;
    }
  }
  return false;
}

String CardRegistry::extractPath(JsonVariantConst root, const String& path) {
  if (path.length() == 0) return "";
  String clean = path;
  if (clean.startsWith("$.")) clean = clean.substring(2);

  JsonVariantConst cur = root;
  int start = 0;
  while (start < (int)clean.length()) {
    int dot = clean.indexOf('.', start);
    String seg = (dot == -1) ? clean.substring(start) : clean.substring(start, dot);
    int bracket = seg.indexOf('[');
    if (bracket >= 0) {
      String key = seg.substring(0, bracket);
      cur = cur[key];
      int close = seg.indexOf(']', bracket);
      if (!cur.isNull() && close > bracket) {
        String indexText = seg.substring(bracket + 1, close);
        cur = cur[indexText.toInt()];
      }
    } else if (seg.length() > 0 && seg.charAt(0) >= '0' && seg.charAt(0) <= '9') {
      cur = cur[seg.toInt()];
    } else {
      cur = cur[seg];
    }
    if (cur.isNull()) return "";
    if (dot == -1) break;
    start = dot + 1;
  }
  return cur.as<String>();
}

bool CardRegistry::applyPayload(const String& cardId, JsonVariantConst root) {
  for (auto& c : _cards) {
    if (c.id != cardId) continue;

    const auto reject = [&c](const char* message) {
      c.runtime.errorMsg = message;
      return false;
    };
    const auto isString = [](JsonVariantConst value) {
      return value.is<const char*>();
    };
    JsonObjectConst payload = root.as<JsonObjectConst>();
    if (payload.isNull()) return reject("Invalid payload");
    if (!payload["err"].isNull() || !payload["error"].isNull()) {
      return reject("Error payload");
    }

    const auto hasPath = [](JsonVariantConst value, const String& path) {
      if (path.length() == 0) return true;
      String clean = path;
      if (clean.startsWith("$.")) clean = clean.substring(2);

      JsonVariantConst current = value;
      int start = 0;
      while (start < static_cast<int>(clean.length())) {
        int dot = clean.indexOf('.', start);
        String segment =
            (dot == -1) ? clean.substring(start) : clean.substring(start, dot);
        int bracket = segment.indexOf('[');
        if (bracket >= 0) {
          String key = segment.substring(0, bracket);
          current = current[key];
          int close = segment.indexOf(']', bracket);
          if (!current.isNull() && close > bracket) {
            String indexText = segment.substring(bracket + 1, close);
            current = current[indexText.toInt()];
          }
        } else if (segment.length() > 0 &&
                   segment.charAt(0) >= '0' && segment.charAt(0) <= '9') {
          current = current[segment.toInt()];
        } else {
          current = current[segment];
        }
        if (current.isNull()) return false;
        if (dot == -1) break;
        start = dot + 1;
      }
      return !current.isNull();
    };

    if (c.templ == CardTemplate::GAUGE) {
      if (!hasPath(root, c.mapValue)) return reject("Missing gauge value");
      String valStr = extractPath(root, c.mapValue);
      valStr.trim();
      char* parsedEnd = nullptr;
      const float gaugeValue = strtof(valStr.c_str(), &parsedEnd);
      if (parsedEnd == valStr.c_str() || *parsedEnd != '\0' ||
          !isfinite(gaugeValue)) {
        return reject("Invalid gauge value");
      }

      String sub1 = c.runtime.sub1;
      String sub2 = c.runtime.sub2;
      if (c.mapSub1.length() > 0) {
        if (!hasPath(root, c.mapSub1)) return reject("Missing gauge sub1");
        sub1 = extractPath(root, c.mapSub1);
        sub1.trim();
        if (c.mapSub1Label.length() > 0) {
          sub1 = c.mapSub1Label + ": " + sub1;
        }
        if (c.mapSub1Unit.length() > 0) {
          sub1 += c.mapSub1Unit;
        }
      }
      if (c.mapSub2Low.length() > 0 && c.mapSub2High.length() > 0) {
        if (!hasPath(root, c.mapSub2Low) || !hasPath(root, c.mapSub2High)) {
          return reject("Missing gauge low/high");
        }
        String low = extractPath(root, c.mapSub2Low);
        String high = extractPath(root, c.mapSub2High);
        low.trim();
        high.trim();
        char* lowEnd = nullptr;
        char* highEnd = nullptr;
        const float lowValue = strtof(low.c_str(), &lowEnd);
        const float highValue = strtof(high.c_str(), &highEnd);
        if (lowEnd == low.c_str() || *lowEnd != '\0' ||
            highEnd == high.c_str() || *highEnd != '\0' ||
            !isfinite(lowValue) || !isfinite(highValue)) {
          return reject("Invalid gauge low/high");
        }
        sub2 = c.mapSub2Label.length() > 0
                   ? c.mapSub2Label + ": "
                   : "";
        sub2 += String(lowValue, 0) + "-" + String(highValue, 0);
        sub2 += c.mapSub2Unit;
      } else if (c.mapSub2.length() > 0) {
        if (!hasPath(root, c.mapSub2)) return reject("Missing gauge sub2");
        sub2 = extractPath(root, c.mapSub2);
        if (c.mapSub2Label.length() > 0) {
          sub2 = c.mapSub2Label + ": " + sub2;
        }
      }

      c.runtime.gaugeValue = gaugeValue;
      c.runtime.gaugeMin = c.gaugeMin;
      c.runtime.gaugeMax = c.gaugeMax;
      c.runtime.gaugeUnit = c.mapUnit;
      c.runtime.sub1 = sub1;
      c.runtime.sub2 = sub2;
    } else if (c.templ == CardTemplate::KEY_VALUE) {
      JsonArrayConst items = payload["items"].as<JsonArrayConst>();
      if (items.isNull() || items.size() == 0) {
        return reject("Missing items");
      }
      std::vector<KeyValueItem> parsedItems;
      for (JsonVariantConst itemValue : items) {
        JsonObjectConst it = itemValue.as<JsonObjectConst>();
        if (it.isNull() || !isString(it["k"]) || !isString(it["v"])) {
          return reject("Invalid key-value item");
        }
        KeyValueItem item;
        item.label = it["k"] | "";
        item.value = it["v"] | "";
        if (item.label.length() == 0 || item.value.length() == 0) {
          return reject("Empty key-value item");
        }
        item.color = TFT_WHITE;
        parsedItems.push_back(item);
      }
      c.runtime.kvItems.swap(parsedItems);
    } else if (c.templ == CardTemplate::STATUS_GRID) {
      JsonArrayConst badges = payload["badges"].as<JsonArrayConst>();
      if (badges.isNull() || badges.size() == 0) {
        return reject("Missing badges");
      }
      std::vector<StatusBadgeItem> parsedBadges;
      for (JsonVariantConst badgeValue : badges) {
        JsonObjectConst bg = badgeValue.as<JsonObjectConst>();
        if (bg.isNull() || !isString(bg["name"]) || !isString(bg["state"]) ||
            (!bg["uptime"].isNull() && !isString(bg["uptime"])) ||
            (!bg["ping"].isNull() && !isString(bg["ping"]))) {
          return reject("Invalid status badge");
        }
        String name = bg["name"] | "";
        String state = bg["state"] | "";
        if (name.length() == 0 || state.length() == 0) {
          return reject("Empty status badge");
        }
        parsedBadges.push_back(StatusBadgeItem{
            name, state,
            String(bg["uptime"] | ""), String(bg["ping"] | "")});
      }
      c.runtime.badges.swap(parsedBadges);
    } else if (c.templ == CardTemplate::TICKER) {
      JsonArrayConst rows = payload["rows"].as<JsonArrayConst>();
      if (rows.isNull() || rows.size() == 0) {
        return reject("Missing rows");
      }
      std::vector<TickerRowItem> parsedRows;
      for (JsonVariantConst rowValue : rows) {
        JsonObjectConst rw = rowValue.as<JsonObjectConst>();
        if (rw.isNull() || !isString(rw["p"]) || !isString(rw["s"]) ||
            !isString(rw["m"])) {
          return reject("Invalid ticker row");
        }
        String primary = rw["p"] | "";
        if (primary.length() == 0) return reject("Empty ticker row");
        parsedRows.push_back(TickerRowItem{primary, String(rw["s"] | ""),
                                           String(rw["m"] | "")});
      }
      c.runtime.rows.swap(parsedRows);
    } else if (c.templ == CardTemplate::PET) {
      c.runtime.valid = true;
      c.runtime.hasData = true;
      c.runtime.stale = false;
      c.runtime.errorMsg = "";
      c.runtime.lastUpdatedMs = millis();
      return true;
    } else {
      return reject("Unsupported card template");
    }

    c.runtime.valid = true;
    c.runtime.hasData = true;
    c.runtime.stale = false;
    c.runtime.lastUpdatedMs = millis();
    c.runtime.errorMsg = "";
    return true;
  }
  return false;
}