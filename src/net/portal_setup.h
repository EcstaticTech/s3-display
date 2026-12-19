#pragma once
#include "../hal/board_hal.h"
#include "../engine/nvs_config.h"

namespace PortalSetup {
void runAndReboot(BoardHAL& hal, NvsConfigStore& nvsConfig);
}
