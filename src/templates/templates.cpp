#include "templates.h"
#include "board_config.h"
#include <math.h>
#include <time.h>

namespace {

size_t printClipped(TFT_eSprite& spr, const String& text, size_t maxChars) {
  const size_t count = min(maxChars, text.length());
  for (size_t i = 0; i < count; i++) {
    spr.write(static_cast<uint8_t>(text[i]));
  }
  return count;
}

size_t printClipped(TFT_eSprite& spr, const char* text, size_t maxChars) {
  size_t count = 0;
  if (text == nullptr) return 0;
  while (count < maxChars && text[count] != '\0') {
    spr.write(static_cast<uint8_t>(text[count]));
    count++;
  }
  return count;
}

void drawHeader(TFT_eSprite& spr, const String& title, size_t idx, size_t total,
                bool isPinned, bool isStale) {
  const uint16_t headerColor = isStale ? 0x2124 : 0x10A2;
  spr.fillRect(0, 0, SCREEN_W, 24, headerColor);
  spr.setTextColor(isStale ? TFT_YELLOW : TFT_CYAN, headerColor);
  spr.setTextSize(2);
  spr.setCursor(8, 4);
  printClipped(spr, title, 16);

  if (isStale) {
    spr.setTextColor(TFT_YELLOW, headerColor);
    spr.setTextSize(1);
    spr.setCursor(212, 8);
    spr.print("OLD");
  }

  if (isPinned) {
    spr.fillRoundRect(SCREEN_W - 68, 4, 30, 16, 3, TFT_NAVY);
    spr.setTextColor(TFT_YELLOW, TFT_NAVY);
    spr.setTextSize(1);
    spr.setCursor(SCREEN_W - 62, 8);
    spr.print("PIN");
  }

  char pageBuf[16];
  snprintf(pageBuf, sizeof(pageBuf), "%u/%u", (unsigned)(idx + 1), (unsigned)total);
  spr.setTextColor(TFT_LIGHTGREY, headerColor);
  spr.setTextSize(1);
  spr.setCursor(SCREEN_W - 32, 8);
  printClipped(spr, pageBuf, 5);
}

void drawClock(TFT_eSprite& spr, const String& banner, const String& ip) {
  struct tm ti;
  char timeBuf[16] = "--:--:--";
  char dateBuf[32] = "Syncing NTP...";

  if (getLocalTime(&ti, 5)) {
    strftime(timeBuf, sizeof(timeBuf), "%H:%M:%S", &ti);
    strftime(dateBuf, sizeof(dateBuf), "%a %Y-%m-%d %Z", &ti);
  }

  spr.setTextColor(TFT_WHITE, TFT_BLACK);
  spr.setTextSize(4);
  spr.setCursor(12, 42);
  spr.print(timeBuf);

  spr.setTextColor(TFT_LIGHTGREY, TFT_BLACK);
  spr.setTextSize(2);
  spr.setCursor(12, 86);
  printClipped(spr, dateBuf, 25);

  spr.setTextColor(TFT_GREEN, TFT_BLACK);
  spr.setTextSize(1);
  spr.setCursor(12, 126);
  size_t used = printClipped(spr, "IP: ", 49);
  used += printClipped(spr, ip, 49 - used);
  used += printClipped(spr, " | ", 49 - used);
  printClipped(spr, banner, 49 - used);
}

void drawGauge(TFT_eSprite& spr, const CardConfig& card) {
  const bool hasValues = card.runtime.valid && isfinite(card.runtime.gaugeValue);
  const float value = hasValues ? card.runtime.gaugeValue : 0.0f;
  const float configuredMin = card.runtime.gaugeMin;
  const float configuredMax = card.runtime.gaugeMax;
  const float minV = isfinite(configuredMin) ? configuredMin : 0.0f;
  const float maxV = isfinite(configuredMax) && configuredMax > minV
                         ? configuredMax
                         : (minV + 100.0f);
  const float pct = hasValues
                        ? constrain((value - minV) / (maxV - minV), 0.0f, 1.0f)
                        : 0.0f;
  uint16_t barColor = pct < 0.5f ? TFT_GREEN : (pct < 0.85f ? TFT_YELLOW : TFT_RED);

  spr.setTextColor(hasValues ? barColor : TFT_LIGHTGREY, TFT_BLACK);
  spr.setTextSize(4);
  spr.setCursor(12, 36);
  size_t readoutChars = 0;
  if (hasValues) {
    char valueText[40];
    snprintf(valueText, sizeof(valueText), "%.0f", value);
    readoutChars = printClipped(spr, valueText, 12);
  } else {
    readoutChars = printClipped(spr, "--", 12);
  }
  const String& unit = card.runtime.gaugeUnit.length() > 0
                           ? card.runtime.gaugeUnit
                           : card.mapUnit;
  if (unit.length() > 0 && readoutChars < 12) {
    readoutChars += printClipped(spr, " ", 12 - readoutChars);
    printClipped(spr, unit, 12 - readoutChars);
  }

  int barW = SCREEN_W - 24;
  spr.drawRect(12, 78, barW, 18, TFT_DARKGREY);
  if (hasValues) {
    spr.fillRect(14, 80, (int)((barW - 4) * pct), 14, barColor);
  }

  spr.setTextColor(TFT_LIGHTGREY, TFT_BLACK);
  spr.setTextSize(2);
  spr.setCursor(12, 108);
  if (card.runtime.sub1.length() > 0) {
    printClipped(spr, card.runtime.sub1, 24);
  } else if (card.mapSub1Label.length() > 0) {
    printClipped(spr, card.mapSub1Label + ": --", 24);
  } else {
    printClipped(spr, "--", 24);
  }
  spr.setCursor(12, 134);
  if (card.runtime.sub2.length() > 0) {
    printClipped(spr, card.runtime.sub2, 24);
  } else if (card.mapSub2Label.length() > 0) {
    printClipped(spr, card.mapSub2Label + ": --", 24);
  } else {
    printClipped(spr, "--", 24);
  }
}

void drawKeyValue(TFT_eSprite& spr, const CardConfig& card) {
  int y = 34;
  spr.setTextSize(2);
  size_t limit = min((size_t)4, max((size_t)1, card.runtime.kvItems.size()));
  for (size_t i = 0; i < limit; i++) {
    const bool isPlaceholder = card.runtime.kvItems.empty();
    spr.setTextColor(TFT_LIGHTGREY, TFT_BLACK);
    spr.setCursor(12, y);
    if (isPlaceholder) spr.print("--");
    else printClipped(spr, card.runtime.kvItems[i].label, 10);

    spr.setTextColor(isPlaceholder ? TFT_DARKGREY : card.runtime.kvItems[i].color, TFT_BLACK);
    spr.setCursor(160, y);
    if (isPlaceholder) spr.print("--");
    else printClipped(spr, card.runtime.kvItems[i].value, 12);
    y += 32;
  }
}

void drawStatusGrid(TFT_eSprite& spr, const CardConfig& card) {
  if (card.runtime.badges.empty()) {
    spr.setTextColor(TFT_DARKGREY, TFT_BLACK);
    spr.setTextSize(2);
    spr.setCursor(12, 70);
    spr.print("--");
    return;
  }
  size_t limit = min((size_t)6, card.runtime.badges.size());
  for (size_t i = 0; i < limit; i++) {
    int col = i % 2;
    int row = i / 2;
    int x = 10 + col * 154;
    int y = 30 + row * 45;

    const auto& bg = card.runtime.badges[i];
    uint16_t pillColor = TFT_DARKGREEN;
    if (bg.state == "DOWN") pillColor = TFT_MAROON;
    else if (bg.state == "WARN") pillColor = TFT_OLIVE;

    uint16_t stateColor = TFT_GREEN;
    if (bg.state == "DOWN") stateColor = TFT_RED;
    else if (bg.state == "WARN") stateColor = TFT_YELLOW;

    spr.fillRoundRect(x, y, 146, 40, 6, pillColor);
    spr.setTextColor(TFT_WHITE, pillColor);
    spr.setTextSize(2);
    spr.setCursor(x + 6, y + 4);
    printClipped(spr, bg.name, 8);

    spr.setTextColor(stateColor, pillColor);
    spr.setTextSize(1);
    spr.setCursor(x + 112, y + 8);
    printClipped(spr, bg.state, 3);

    spr.setTextColor(TFT_LIGHTGREY, pillColor);
    spr.setCursor(x + 6, y + 27);
    size_t detailsChars = 0;
    if (bg.uptime.length() > 0) {
      detailsChars = printClipped(spr, bg.uptime, 21);
      if (bg.ping.length() > 0 && detailsChars < 21) {
        detailsChars += printClipped(spr, "  ", 21 - detailsChars);
        detailsChars += printClipped(spr, bg.ping, 21 - detailsChars);
      }
    } else {
      detailsChars = printClipped(spr, bg.ping, 21);
    }
    if (detailsChars == 0) {
      printClipped(spr, "--", 21);
    }
  }
}

void drawTicker(TFT_eSprite& spr, const CardConfig& card) {
  if (card.runtime.rows.empty()) {
    spr.setTextColor(TFT_DARKGREY, TFT_BLACK);
    spr.setTextSize(2);
    spr.setCursor(12, 70);
    spr.print("--");
    return;
  }
  int y = 32;
  spr.setTextSize(2);
  size_t limit = min((size_t)4, card.runtime.rows.size());
  for (size_t i = 0; i < limit; i++) {
    const auto& rw = card.runtime.rows[i];
    spr.setTextColor(TFT_WHITE, TFT_BLACK);
    spr.setCursor(10, y);
    printClipped(spr, rw.primary, 8);

    spr.setTextColor(TFT_DARKGREY, TFT_BLACK);
    spr.setCursor(112, y);
    printClipped(spr, rw.secondary, 8);

    spr.setTextColor(TFT_CYAN, TFT_BLACK);
    spr.setCursor(220, y);
    printClipped(spr, rw.metric, 7);

    spr.drawFastHLine(10, y + 24, SCREEN_W - 20, 0x2104);
    y += 33;
  }
}

void drawEmptyError(TFT_eSprite& spr, const CardConfig& card) {
  if (card.runtime.errorMsg.length() > 0) {
    spr.setTextColor(TFT_YELLOW, TFT_BLACK);
    spr.setTextSize(1);
    spr.setCursor(12, 156);
    printClipped(spr, card.runtime.errorMsg, 49);
    return;
  }
  if (!card.runtime.hasData &&
      card.sourceType != FeedSourceType::NONE &&
      card.sourceType != FeedSourceType::LOCAL) {
    spr.setTextColor(TFT_DARKGREY, TFT_BLACK);
    spr.setTextSize(1);
    spr.setCursor(12, 156);
    printClipped(spr, "Pending fetch...", 49);
  }
}

} // namespace

namespace Templates {

void renderCard(TFT_eSprite& spr,
                const CardConfig& card,
                size_t cardIndex,
                size_t totalCards,
                bool isPinned,
                const String& statusBanner,
                const String& ipAddr,
                PetEngine& petEngine) {
  spr.fillSprite(TFT_BLACK);
  if (card.templ == CardTemplate::PET) {
    petEngine.draw(spr, card.title.c_str(), millis());
    return;
  }
  drawHeader(spr, card.title, cardIndex, totalCards, isPinned,
             isCardStale(card, millis()));

  if (card.templ == CardTemplate::UNSUPPORTED) {
    spr.setTextColor(TFT_YELLOW, TFT_BLACK);
    spr.setTextSize(2);
    spr.setCursor(12, 60);
    spr.printf("Unsupported schema v%u", card.schema);
    return;
  }

  if (card.templ == CardTemplate::NATIVE_CLOCK) {
    drawClock(spr, statusBanner, ipAddr);
    return;
  }

  switch (card.templ) {
    case CardTemplate::GAUGE:       drawGauge(spr, card); break;
    case CardTemplate::KEY_VALUE:   drawKeyValue(spr, card); break;
    case CardTemplate::STATUS_GRID: drawStatusGrid(spr, card); break;
    case CardTemplate::TICKER:      drawTicker(spr, card); break;
    default: break;
  }
  if (!card.runtime.valid) {
    drawEmptyError(spr, card);
  }
}

} // namespace Templates