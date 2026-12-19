#pragma once
#include <stdint.h>
#include <TFT_eSPI.h>

enum class PetState : uint8_t {
  IDLE = 0,
  PATROL = 1,
  PET_BURST = 2
};

struct PetConfig {
  char backdropPath[48] = "/pet/bg.bin";
  char spritePath[48] = "/pet/sprite.bin";
  uint8_t frameW = 48;
  uint8_t frameH = 48;
  uint8_t scale = 2;
  uint8_t fps = 6;
  bool showClock = true;
};

class PetEngine {
public:
  bool init(const PetConfig& cfg);
  void release();
  void triggerPetBurst(uint32_t nowMs);
  void tick(uint32_t nowMs);
  void draw(TFT_eSprite& canvas, const char* title, uint32_t nowMs);

private:
  PetConfig cfg_;
  PetState state_ = PetState::IDLE;
  uint32_t stateUntilMs_ = 0;
  uint32_t lastStepMs_ = 0;
  uint8_t animToggle_ = 0;

  int16_t posX_ = 136;
  int16_t targetX_ = 136;
  int16_t groundY_ = 104;
  bool facingRight_ = true;

  uint16_t* bgBuf_ = nullptr;
  uint16_t* spriteBuf_ = nullptr;

  static constexpr int16_t kMinX = 20;
  static constexpr uint16_t kTransparentKey = 0xF81F;

  int16_t maxX() const;
  void enterIdle(uint32_t nowMs);
  void enterPatrol(uint32_t nowMs);
  void drawClockHud(TFT_eSprite& canvas, const char* title);
  void blitSpriteFrame(TFT_eSprite& canvas, uint8_t frameIdx,
                       int16_t dstX, int16_t dstY, bool flipX);
};
