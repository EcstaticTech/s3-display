#pragma once
#include <Arduino.h>

#ifndef FW_VERSION
#define FW_VERSION "0.2.1"
#endif

// LILYGO T-Display-S3 (Non-Touch) Pinout
constexpr uint8_t PIN_LCD_POWER = 15;
constexpr uint8_t PIN_LCD_BL    = 38;
constexpr uint8_t PIN_BTN_BOOT  = 0;   // Active: refresh / pin / OTA / setup
constexpr uint8_t PIN_BTN_USER  = 14;  // Next card / backlight sleep toggle

// Display Geometry (Landscape)
constexpr int16_t SCREEN_W = 320;
constexpr int16_t SCREEN_H = 170;

// Backlight PWM & Night Schedule (Local Time)
constexpr uint8_t BL_PWM_CHANNEL   = 0;
constexpr uint8_t BL_BRIGHT_DAY    = 200; // 07:00 - 20:59
constexpr uint8_t BL_BRIGHT_EVENING= 45;  // 21:00 - 22:59
constexpr uint8_t BL_BRIGHT_NIGHT  = 0;   // 23:00 - 06:59 (screen off)
constexpr uint8_t DAY_START_HOUR   = 7;
constexpr uint8_t EVENING_HOUR     = 21;
constexpr uint8_t NIGHT_START_HOUR = 23;

// Button Timing & Bounce Lockout
constexpr uint32_t DEBOUNCE_MS          = 35;
constexpr uint32_t RELEASE_LOCKOUT_MS   = 60;
constexpr uint32_t USER_LONG_PRESS_MS   = 650;
constexpr uint32_t BOOT_DOUBLE_CLICK_MS = 300;
constexpr uint32_t BOOT_LONG_PRESS_MS   = 1500;
constexpr uint32_t BOOT_SETUP_HOLD_MS   = 4000;
constexpr uint32_t WAKE_HOLD_MS         = 30000;