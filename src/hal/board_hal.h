#pragma once
#include <TFT_eSPI.h>
#include "board_config.h"

enum class ButtonEvent : uint8_t {
  NONE = 0,
  USER_SHORT_PRESS,
  USER_LONG_PRESS,
  BOOT_SHORT_PRESS,
  BOOT_DOUBLE_CLICK,
  BOOT_LONG_PRESS,
  BOOT_SETUP_HOLD
};

class BoardHAL {
 public:
  bool begin();
  TFT_eSprite& canvas() { return _sprite; }
  void pushFrame();

  ButtonEvent pollButtons();
  void updateBacklight(const struct tm* timeinfo, bool hasValidTime);
  void toggleManualSleep();
  void wakeBacklight();
  bool isManuallyAsleep() const { return _manualSleep; }
  uint8_t currentBrightness() const { return _currentBl; }

 private:
  TFT_eSPI _tft = TFT_eSPI();
  TFT_eSprite _sprite = TFT_eSprite(&_tft);

  bool _userRawLast = HIGH;
  bool _userStable = HIGH;
  bool _userLongFired = false;
  uint32_t _userDebounceMs = 0;
  uint32_t _userPressStartMs = 0;
  uint32_t _userReleaseLockoutUntilMs = 0;

  bool _bootRawLast = HIGH;
  bool _bootStable = HIGH;
  bool _bootLongFired = false;
  bool _bootSetupFired = false;
  uint8_t _bootClickCount = 0;
  uint32_t _bootDebounceMs = 0;
  uint32_t _bootPressStartMs = 0;
  uint32_t _bootLastReleaseMs = 0;
  uint32_t _bootReleaseLockoutUntilMs = 0;

  bool _manualSleep = false;
  uint8_t _currentBl = BL_BRIGHT_DAY;
  uint32_t _wakeUntilMs = 0;

  void setBacklightRaw(uint8_t level);
};