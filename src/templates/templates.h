#pragma once
#include <TFT_eSPI.h>
#include "../engine/card_model.h"
#include "pet_template.h"

namespace Templates {
void renderCard(TFT_eSprite& spr,
                const CardConfig& card,
                size_t cardIndex,
                size_t totalCards,
                bool isPinned,
                const String& statusBanner,
                const String& ipAddr,
                PetEngine& petEngine);
}