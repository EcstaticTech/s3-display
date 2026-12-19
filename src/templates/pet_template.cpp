#include "pet_template.h"
#include <Arduino.h>
#include <FS.h>
#include <LittleFS.h>
#include <esp_heap_caps.h>
#include <esp_random.h>
#include <sys/time.h>

bool PetEngine::init(const PetConfig& cfg) {
  release();
  cfg_ = cfg;

  if (cfg_.frameW == 0 || cfg_.frameH == 0) {
    cfg_.frameW = 48;
    cfg_.frameH = 48;
  }
  cfg_.frameW = min<uint16_t>(cfg_.frameW, 48);
  cfg_.frameH = min<uint16_t>(cfg_.frameH, 48);
  cfg_.scale = cfg_.scale == 1 ? 1 : 2;

  const int16_t baselineRow =
      cfg_.frameH > 2 ? cfg_.frameH - 2 : cfg_.frameH - 1;
  groundY_ = 150 - ((baselineRow + 1) * cfg_.scale - 1);
  posX_ = min<int16_t>(maxX(), max<int16_t>(kMinX, posX_));
  targetX_ = posX_;

  const size_t bgBytes = 320 * 170 * sizeof(uint16_t);
  const size_t sprBytes = (cfg_.frameW * 6) * cfg_.frameH * sizeof(uint16_t);

  bgBuf_ = static_cast<uint16_t*>(heap_caps_malloc(bgBytes, MALLOC_CAP_SPIRAM));
  spriteBuf_ = static_cast<uint16_t*>(heap_caps_malloc(sprBytes, MALLOC_CAP_SPIRAM));
  if (!bgBuf_ || !spriteBuf_) {
    release();
    return false;
  }

  fs::File bgFile = LittleFS.open(cfg_.backdropPath, "r");
  fs::File sprFile = LittleFS.open(cfg_.spritePath, "r");
  if (!bgFile || !sprFile ||
      bgFile.read(reinterpret_cast<uint8_t*>(bgBuf_), bgBytes) != bgBytes ||
      sprFile.read(reinterpret_cast<uint8_t*>(spriteBuf_), sprBytes) != sprBytes) {
    if (bgFile) bgFile.close();
    if (sprFile) sprFile.close();
    release();
    return false;
  }
  bgFile.close();
  sprFile.close();

  enterIdle(millis());
  return true;
}

void PetEngine::release() {
  if (bgBuf_) heap_caps_free(bgBuf_);
  if (spriteBuf_) heap_caps_free(spriteBuf_);
  bgBuf_ = nullptr;
  spriteBuf_ = nullptr;
}

int16_t PetEngine::maxX() const {
  return 320 - (cfg_.frameW * cfg_.scale);
}

void PetEngine::enterIdle(uint32_t nowMs) {
  state_ = PetState::IDLE;
  animToggle_ = 0;
  stateUntilMs_ = nowMs + 2500 + (esp_random() % 2501);
}

void PetEngine::enterPatrol(uint32_t nowMs) {
  state_ = PetState::PATROL;
  animToggle_ = 0;
  const int16_t patrolMaxX = maxX();
  int16_t span = patrolMaxX - kMinX;
  int16_t nextX = kMinX + static_cast<int16_t>(esp_random() % (span + 1));
  if (abs(nextX - posX_) < 24) {
    nextX = (posX_ > 160) ? kMinX + 16 : patrolMaxX - 16;
  }
  targetX_ = nextX;
  facingRight_ = targetX_ >= posX_;
  stateUntilMs_ = nowMs + 8000;
}

void PetEngine::triggerPetBurst(uint32_t nowMs) {
  state_ = PetState::PET_BURST;
  animToggle_ = 0;
  stateUntilMs_ = nowMs + 3000;
}

void PetEngine::tick(uint32_t nowMs) {
  const uint32_t stepIntervalMs =
      (cfg_.fps > 0) ? (1000UL / cfg_.fps) : 166UL;
  if (static_cast<uint32_t>(nowMs - lastStepMs_) < stepIntervalMs) return;
  lastStepMs_ = nowMs;
  animToggle_ ^= 1;

  switch (state_) {
    case PetState::IDLE:
      if (static_cast<int32_t>(nowMs - stateUntilMs_) >= 0) enterPatrol(nowMs);
      break;
    case PetState::PATROL:
      if (posX_ < targetX_) posX_ = min<int16_t>(targetX_, posX_ + 3);
      else if (posX_ > targetX_) posX_ = max<int16_t>(targetX_, posX_ - 3);
      if (posX_ == targetX_ || static_cast<int32_t>(nowMs - stateUntilMs_) >= 0) {
        facingRight_ = posX_ <= targetX_;
        enterIdle(nowMs);
      }
      break;
    case PetState::PET_BURST:
      if (static_cast<int32_t>(nowMs - stateUntilMs_) >= 0) {
        enterIdle(nowMs);
        break;
      }
      if (facingRight_) {
        posX_ += 7;
        if (posX_ >= maxX()) {
          posX_ = maxX();
          facingRight_ = false;
        }
      } else {
        posX_ -= 7;
        if (posX_ <= kMinX) {
          posX_ = kMinX;
          facingRight_ = true;
        }
      }
      break;
  }
}

void PetEngine::draw(TFT_eSprite& canvas, const char* title, uint32_t nowMs) {
  if (bgBuf_) {
    canvas.setSwapBytes(true);
    canvas.pushImage(0, 0, 320, 170, bgBuf_);
    canvas.setSwapBytes(false);
  } else {
    canvas.fillSprite(TFT_BLACK);
  }
  if (cfg_.showClock) drawClockHud(canvas, title);
  if (!spriteBuf_) return;

  uint8_t baseFrame = state_ == PetState::PATROL ? 2 :
                      state_ == PetState::PET_BURST ? 4 : 0;
  int16_t yOffset =
      state_ == PetState::PET_BURST && animToggle_ == 1 ? -3 * cfg_.scale : 0;
  blitSpriteFrame(canvas, baseFrame + animToggle_, posX_,
                  groundY_ + yOffset, !facingRight_);

  if (state_ == PetState::PET_BURST) {
    const int16_t drawW = cfg_.frameW * cfg_.scale;
    int16_t hx = posX_ + (drawW / 2) - 4;
    int16_t hy = groundY_ - (12 * cfg_.scale) -
                 (animToggle_ * 3 * cfg_.scale);
    canvas.fillCircle(hx + 2, hy + 2, 2, TFT_RED);
    canvas.fillCircle(hx + 6, hy + 2, 2, TFT_RED);
    canvas.fillTriangle(hx, hy + 3, hx + 8, hy + 3,
                        hx + 4, hy + 8, TFT_RED);
  }
}

void PetEngine::drawClockHud(TFT_eSprite& canvas, const char* title) {
  char timeBuf[8] = "--:--";
  struct timeval tv;
  gettimeofday(&tv, nullptr);
  if (tv.tv_sec >= 1700000000L) {
    struct tm tmLocal;
    localtime_r(&tv.tv_sec, &tmLocal);
    snprintf(timeBuf, sizeof(timeBuf), "%02d:%02d",
             tmLocal.tm_hour, tmLocal.tm_min);
  }

  canvas.fillRoundRect(8, 6, 304, 22, 4, 0x10A2);
  canvas.setTextDatum(ML_DATUM);
  canvas.setTextColor(TFT_WHITE, 0x10A2);
  canvas.drawString(timeBuf, 16, 17, 2);
  if (title && title[0] != '\0') {
    canvas.setTextDatum(MR_DATUM);
    canvas.setTextColor(0xBDF7, 0x10A2);
    canvas.drawString(title, 304, 17, 2);
  }
}

void PetEngine::blitSpriteFrame(TFT_eSprite& canvas, uint8_t frameIdx,
                                int16_t dstX, int16_t dstY, bool flipX) {
  const uint16_t stripW = cfg_.frameW * 6;
  const uint16_t srcOffsetX = frameIdx * cfg_.frameW;
  const uint8_t scale = cfg_.scale;
  const int16_t drawW = cfg_.frameW * scale;
  const int16_t drawH = cfg_.frameH * scale;
  if (dstX >= 320 || dstY >= 170 ||
      dstX + drawW <= 0 || dstY + drawH <= 0) {
    return;
  }

  for (uint8_t row = 0; row < cfg_.frameH; ++row) {
    const uint16_t* rowPtr = spriteBuf_ + (row * stripW) + srcOffsetX;
    for (uint8_t col = 0; col < cfg_.frameW; ++col) {
      uint16_t srcCol = flipX ? (cfg_.frameW - 1 - col) : col;
      uint16_t color = rowPtr[srcCol];
      if (color != kTransparentKey) {
        const int16_t px = dstX + col * scale;
        const int16_t py = dstY + row * scale;
        if (scale == 1) {
          if (px >= 0 && px < 320 && py >= 0 && py < 170) {
            canvas.drawPixel(px, py, color);
          }
        } else {
          const int16_t left = max<int16_t>(0, px);
          const int16_t top = max<int16_t>(0, py);
          const int16_t right = min<int16_t>(320, px + scale);
          const int16_t bottom = min<int16_t>(170, py + scale);
          if (left < right && top < bottom) {
            canvas.fillRect(left, top, right - left, bottom - top, color);
          }
        }
      }
    }
  }
}
