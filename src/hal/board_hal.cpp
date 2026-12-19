#include "board_hal.h"
#include <time.h>

bool BoardHAL::begin() {
  pinMode(PIN_LCD_POWER, OUTPUT);
  digitalWrite(PIN_LCD_POWER, HIGH);

  ledcSetup(BL_PWM_CHANNEL, 5000, 8);
  ledcAttachPin(PIN_LCD_BL, BL_PWM_CHANNEL);
  setBacklightRaw(BL_BRIGHT_DAY);

  pinMode(PIN_BTN_BOOT, INPUT_PULLUP);
  pinMode(PIN_BTN_USER, INPUT_PULLUP);

  _tft.init();
  _tft.setRotation(1);
  _tft.fillScreen(TFT_BLACK);

  // Allocate 320x170x2 bytes (108.8 KB) in 8 MB OPI PSRAM
  _sprite.setColorDepth(16);
  _sprite.setAttribute(PSRAM_ENABLE, true);
  void* ptr = _sprite.createSprite(SCREEN_W, SCREEN_H);
  return ptr != nullptr;
}

void BoardHAL::pushFrame() {
  _sprite.pushSprite(0, 0);
}

void BoardHAL::setBacklightRaw(uint8_t level) {
  if (_currentBl != level) {
    _currentBl = level;
    ledcWrite(BL_PWM_CHANNEL, level);
  }
}

void BoardHAL::wakeBacklight() {
  _manualSleep = false;
  _wakeUntilMs = millis() + WAKE_HOLD_MS;
  setBacklightRaw(BL_BRIGHT_DAY);
}

void BoardHAL::toggleManualSleep() {
  _manualSleep = !_manualSleep;
  if (_manualSleep) {
    _wakeUntilMs = 0;
    setBacklightRaw(0);
  } else {
    _wakeUntilMs = millis() + WAKE_HOLD_MS;
    setBacklightRaw(BL_BRIGHT_DAY);
  }
}

void BoardHAL::updateBacklight(const struct tm* timeinfo, bool hasValidTime) {
  if (_manualSleep) {
    setBacklightRaw(0);
    return;
  }
  if (millis() < _wakeUntilMs) {
    setBacklightRaw(BL_BRIGHT_DAY);
    return;
  }
  if (!hasValidTime || timeinfo == nullptr) {
    setBacklightRaw(BL_BRIGHT_DAY);
    return;
  }

  int h = timeinfo->tm_hour;
  if (h >= DAY_START_HOUR && h < EVENING_HOUR) {
    setBacklightRaw(BL_BRIGHT_DAY);
  } else if (h >= EVENING_HOUR && h < NIGHT_START_HOUR) {
    setBacklightRaw(BL_BRIGHT_EVENING);
  } else {
    setBacklightRaw(BL_BRIGHT_NIGHT);
  }
}

ButtonEvent BoardHAL::pollButtons() {
  uint32_t now = millis();

  // GPIO14: short press on release; 650 ms long press.
  bool uRaw = digitalRead(PIN_BTN_USER);
  if (uRaw != _userRawLast) {
    _userDebounceMs = now;
    _userRawLast = uRaw;
  }

  if (now >= _userReleaseLockoutUntilMs &&
      (now - _userDebounceMs) >= DEBOUNCE_MS) {
    if (uRaw != _userStable) {
      _userStable = uRaw;
      if (_userStable == LOW) {
        _userPressStartMs = now;
        _userLongFired = false;
      } else {
        _userReleaseLockoutUntilMs = now + RELEASE_LOCKOUT_MS;
        if (!_userLongFired) {
          return ButtonEvent::USER_SHORT_PRESS;
        }
      }
    } else if (_userStable == LOW && !_userLongFired &&
               (now - _userPressStartMs) >= USER_LONG_PRESS_MS) {
      _userLongFired = true;
      return ButtonEvent::USER_LONG_PRESS;
    }
  }

  // GPIO0: short / double-click / 1.5 s long / 4.0 s setup hold.
  bool bRaw = digitalRead(PIN_BTN_BOOT);
  if (bRaw != _bootRawLast) {
    _bootDebounceMs = now;
    _bootRawLast = bRaw;
  }

  if (now >= _bootReleaseLockoutUntilMs &&
      (now - _bootDebounceMs) >= DEBOUNCE_MS) {
    if (bRaw != _bootStable) {
      _bootStable = bRaw;
      if (_bootStable == LOW) {
        _bootPressStartMs = now;
        _bootLongFired = false;
        _bootSetupFired = false;
      } else {
        _bootReleaseLockoutUntilMs = now + RELEASE_LOCKOUT_MS;
        if (!_bootLongFired && !_bootSetupFired) {
          _bootClickCount++;
          _bootLastReleaseMs = now;
          if (_bootClickCount >= 2) {
            _bootClickCount = 0;
            return ButtonEvent::BOOT_DOUBLE_CLICK;
          }
        }
      }
    } else if (_bootStable == LOW) {
      uint32_t heldMs = now - _bootPressStartMs;
      if (!_bootSetupFired && heldMs >= BOOT_SETUP_HOLD_MS) {
        _bootSetupFired = true;
        _bootClickCount = 0;
        return ButtonEvent::BOOT_SETUP_HOLD;
      }
      if (!_bootLongFired && !_bootSetupFired &&
          heldMs >= BOOT_LONG_PRESS_MS) {
        _bootLongFired = true;
        _bootClickCount = 0;
        return ButtonEvent::BOOT_LONG_PRESS;
      }
    }
  }

  if (_bootClickCount == 1 && _bootStable == HIGH &&
      (now - _bootLastReleaseMs) >= BOOT_DOUBLE_CLICK_MS) {
    _bootClickCount = 0;
    return ButtonEvent::BOOT_SHORT_PRESS;
  }

  return ButtonEvent::NONE;
}