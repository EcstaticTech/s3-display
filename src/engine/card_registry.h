#pragma once
#include <ArduinoJson.h>
#include "card_model.h"

class CardRegistry {
 public:
  bool begin();
  size_t count() const { return _cards.size(); }
  size_t activeIndex() const { return _activeIdx; }
  CardConfig& activeCard() { return _cards[_activeIdx]; }
  CardConfig& cardAt(size_t idx) { return _cards[idx]; }

  void nextCard();
  bool selectCardById(const String& id);

  // Throttled LittleFS persistence: writes only when config content changes
  bool saveCardsIfChanged(const String& rawJson);
  bool validateCardsJson(const String& rawJson) const;
  void clampActiveIndex();

  // Applies JSON payload (from HTTP GET or USB NDJSON push) into RAM state
  bool applyPayload(const String& cardId, JsonVariantConst root);

 private:
  std::vector<CardConfig> _cards;
  size_t _activeIdx = 0;

  void loadDefaultClock();
  bool parseCardsJson(const String& jsonStr);
  static CardTemplate parseTemplateName(const String& name);
  static String extractPath(JsonVariantConst root, const String& path);
};