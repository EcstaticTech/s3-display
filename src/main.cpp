#include <Arduino.h>
#include <ArduinoJson.h>
#include <esp_ota_ops.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/semphr.h>
#include <freertos/task.h>
#include <time.h>
#include <vector>
#include <esp_sntp.h>
#include <esp_heap_caps.h>

#include "board_config.h"
#include "hal/board_hal.h"
#include "engine/card_registry.h"
#include "engine/nvs_config.h"
#include "config/profile_config.h"
#include "templates/templates.h"
#include "templates/pet_template.h"
#include "net/net_worker.h"
#include "net/portal_setup.h"
#ifdef PROFILE_PORTABLE
#include <WiFi.h>
#endif

constexpr const char* POSIX_TZ = "CST6CDT,M3.2.0,M11.1.0";

enum class NetCommand : uint8_t {
  NEXT_CARD,
  BOOT_ACTION,
  BOOT_REFRESH,
  OTA
};

BoardHAL hal;
CardRegistry registry;
NvsConfigStore nvsConfig;
NetWorker net;

SemaphoreHandle_t stateMutex = nullptr;
QueueHandle_t netCommandQueue = nullptr;
TaskHandle_t displayTaskHandle = nullptr;
String statusBanner = "v" FW_VERSION " ready";
bool cardPinned = false;
std::vector<CardConfig> frameCards;
bool frameSnapshotReady = false;
size_t frameCardIndex = 0;
bool frameCardPinned = false;
String frameStatusBanner;
String frameLocalIp;
volatile uint32_t lastSntpSyncMs = 0;
char* serialRxBuffer = nullptr;
size_t serialRxLength = 0;
bool serialRxOverflow = false;
PetEngine petEngine;
bool petEngineInitialized = false;
String petEngineCardId;

void sntpSyncNotification(struct timeval* tv) {
  (void)tv;
  lastSntpSyncMs = millis();
}

void validateOtaSlot() {
  const esp_partition_t* running = esp_ota_get_running_partition();
  esp_ota_img_states_t state;
  if (esp_ota_get_state_partition(running, &state) == ESP_OK &&
      state == ESP_OTA_IMG_PENDING_VERIFY) {
    esp_ota_mark_app_valid_cancel_rollback();
    Serial.println("{\"ota\":\"slot_validated\"}");
  }
}

void syncPetEngine(const CardConfig& card) {
  if (card.templ != CardTemplate::PET) {
    if (petEngineInitialized) {
      petEngine.release();
      petEngineInitialized = false;
    }
    petEngineCardId = "";
    return;
  }

  if (petEngineCardId == card.id) {
    return;
  }
  petEngine.release();
  PetConfig cfg;
  snprintf(cfg.backdropPath, sizeof(cfg.backdropPath), "%s",
           card.petBackdropPath.c_str());
  snprintf(cfg.spritePath, sizeof(cfg.spritePath), "%s",
           card.petSpritePath.c_str());
  cfg.frameW = card.petFrameW;
  cfg.frameH = card.petFrameH;
  cfg.fps = card.petFps;
  cfg.showClock = card.petShowClock;
  petEngineInitialized = petEngine.init(cfg);
  petEngineCardId = card.id;
}

void renderCurrentFrame() {
  if (stateMutex != nullptr && xSemaphoreTake(stateMutex, 0) == pdTRUE) {
    if (!frameSnapshotReady) {
      frameCardIndex = registry.activeIndex();
      frameSnapshotReady = true;
    }
    frameCards.resize(registry.count());
    for (size_t i = 0; i < registry.count(); i++) {
      frameCards[i] = registry.cardAt(i);
    }
    if (!frameCards.empty()) {
      frameCardIndex %= frameCards.size();
    }
    frameStatusBanner = statusBanner;
    frameLocalIp = net.localIp();
    frameCardPinned = cardPinned;
    xSemaphoreGive(stateMutex);
  }

  struct tm ti;
  bool hasTime = getLocalTime(&ti, 2);
  hal.updateBacklight(&ti, hasTime);
  if (hal.isManuallyAsleep()) {
    return;
  }

  if (!frameCards.empty()) {
    syncPetEngine(frameCards[frameCardIndex]);
    Templates::renderCard(hal.canvas(), frameCards[frameCardIndex], frameCardIndex,
                          frameCards.size(), frameCardPinned,
                          frameStatusBanner, frameLocalIp, petEngine);
  }
  hal.pushFrame();
}

bool queueNetCommand(NetCommand command) {
  if (netCommandQueue == nullptr ||
      xQueueSend(netCommandQueue, &command, 0) != pdTRUE) {
    Serial.println("{\"err\":\"net_command_queue_full\"}");
    return false;
  }
  return true;
}

void netTask(void*) {
  for (;;) {
    NetCommand command;
    while (xQueueReceive(netCommandQueue, &command, 0) == pdTRUE) {
      if (xSemaphoreTake(stateMutex, portMAX_DELAY) == pdTRUE) {
        if (command == NetCommand::NEXT_CARD) {
          registry.nextCard();
        } else if (command == NetCommand::OTA) {
          statusBanner = "Checking OTA...";
          statusBanner = net.checkAndApplyOta(
              nvsConfig.get().otaManifestUrl.c_str(), FW_VERSION, &nvsConfig);
        } else if (command == NetCommand::BOOT_ACTION) {
          CardConfig& cur = registry.activeCard();
          if (cur.actionUrl.length() > 0) {
            net.triggerActionUrl(cur.actionUrl);
            statusBanner = "Action sent";
          }
        } else if (command == NetCommand::BOOT_REFRESH) {
          CardConfig& cur = registry.activeCard();
          if (cur.sourceType == FeedSourceType::HTTP_GET ||
              cur.sourceType == FeedSourceType::UPTIME_KUMA ||
              cur.sourceType == FeedSourceType::STILLWEATHER) {
            String cardId = cur.id;
            bool changed = net.fetchCardNow(cur, registry);
            if (changed && registry.cardAt(registry.activeIndex()).id == cardId) {
              xTaskNotifyGive(displayTaskHandle);
            }
          }
        }
        xSemaphoreGive(stateMutex);
      }
    }

    String pushUrl;
    if (xSemaphoreTake(stateMutex, pdMS_TO_TICKS(1)) == pdTRUE) {
      String updatedCardId = net.tick(registry, cardPinned);
      if (updatedCardId.length() > 0 &&
          registry.cardAt(registry.activeIndex()).id == updatedCardId &&
          displayTaskHandle != nullptr) {
        xTaskNotifyGive(displayTaskHandle);
      }
      pushUrl = nvsConfig.get().kumaPushUrl;
      xSemaphoreGive(stateMutex);
    }
    if (pushUrl.length() > 0) {
      net.tickHeartbeat(pushUrl.c_str(), 60);
    }

    vTaskDelay(pdMS_TO_TICKS(25));
  }
}

void handleSerialNdjson(const char* line) {
  String input(line);
  input.trim();
  if (input.length() == 0) return;

  // Plain-text convenience commands
  if (input == "next") {
    cardPinned = false;
    registry.nextCard();
    frameCardIndex = registry.activeIndex();
    renderCurrentFrame();
    return;
  }
  if (input == "ota") {
    statusBanner = "Checking OTA...";
    queueNetCommand(NetCommand::OTA);
    return;
  }
  if (input == "info") {
    const auto& cfg = nvsConfig.get();
    String activeCard = registry.count() > 0
                            ? registry.cardAt(registry.activeIndex()).id
                            : "clock";
    time_t now = time(nullptr);
    JsonDocument info;
    info["ver"] = FW_VERSION;
    info["fw"] = FW_VERSION;
    info["schema"] = 1;
    info["profile"] = FW_PROFILE_NAME;
    info["active_card"] = activeCard;
    info["cards_count"] = registry.count();
    info["rx_buf"] = 8192;
    info["time_synced"] = now >= 1700000000;
    info["ip"] = net.localIp();
    info["ssid"] = cfg.wifiSsid;
#ifdef PROFILE_PORTABLE
    info["wifi_skip"] = nvsConfig.isWifiSkipped();
#else
    info["wifi_skip"] = false;
#endif
    info["pinned"] = cardPinned;
    info["ota_url"] = cfg.otaManifestUrl;
    info["kuma_push_configured"] = cfg.kumaPushUrl.length() > 0;
    info["kuma_push_has_quotes"] = cfg.kumaPushUrl.indexOf('"') >= 0;
    serializeJson(info, Serial);
    Serial.println();
    return;
  }

  JsonDocument doc;
  if (deserializeJson(doc, input) != DeserializationError::Ok) {
    Serial.println("{\"err\":\"invalid_ndjson\"}");
    return;
  }

  const char* type = doc["type"] | "";
  if (strcmp(type, "telemetry") == 0) {
    String cardId = doc["card"] | "";
    if (registry.applyPayload(cardId, doc.as<JsonVariantConst>())) {
      if (registry.cardAt(registry.activeIndex()).id == cardId &&
          displayTaskHandle != nullptr) {
        xTaskNotifyGive(displayTaskHandle);
      }
    }
  } else if (!doc["epoch"].isNull() || !doc["time_sync"].isNull()) {
    JsonVariant epochValue = doc["epoch"].isNull()
                                 ? doc["time_sync"]
                                 : doc["epoch"];
    int64_t hostEpoch = epochValue | (int64_t)0;
    time_t now = time(nullptr);
    bool staleSntp = lastSntpSyncMs == 0 ||
                     (millis() - lastSntpSyncMs) >= 900000UL;
    if (hostEpoch > 1700000000LL &&
        (now < 1700000000 || staleSntp)) {
      struct timeval tv;
      tv.tv_sec = (time_t)hostEpoch;
      tv.tv_usec = 0;
      settimeofday(&tv, nullptr);
      Serial.printf("{\"ok\":\"time_synced_epoch\",\"epoch\":%lld}\n",
                    (long long)hostEpoch);
    }
  } else if (strcmp(type, "cmd") == 0) {
    const char* action = doc["action"] | "";
    if (strcmp(action, "next") == 0) {
      cardPinned = false;
      registry.nextCard();
      frameCardIndex = registry.activeIndex();
      renderCurrentFrame();
    } else if (strcmp(action, "select") == 0) {
      if (!cardPinned) {
        if (registry.selectCardById(doc["id"] | "")) {
          frameCardIndex = registry.activeIndex();
          renderCurrentFrame();
        }
      }
    }
  } else if (strcmp(type, "provision") == 0) {
    String ssid = doc["ssid"] | "";
    String pass = doc["pass"] | "";
    String otaUrl = doc["ota_url"] | "";
    String kumaPush = doc["kuma_push"] | "";
    bool hasSettings = ssid.length() > 0 || otaUrl.length() > 0 ||
                       kumaPush.length() > 0;
    if (!hasSettings) {
      Serial.println("{\"err\":\"provision_empty\"}");
      return;
    }

    if (ssid.length() > 0 && !nvsConfig.setWifi(ssid, pass)) {
      Serial.println("{\"err\":\"wifi_nvs_write_failed\"}");
      return;
    }
    if ((otaUrl.length() > 0 || kumaPush.length() > 0) &&
        !nvsConfig.setUrls(otaUrl, kumaPush)) {
      Serial.println("{\"err\":\"url_nvs_write_failed\"}");
      return;
    }

    Serial.println("{\"ok\":\"provisioned\"}");
    statusBanner = "NVS updated";
    if (doc["reboot"] | false) {
      delay(300);
      ESP.restart();
    }
  } else if (strcmp(type, "wipe_nvs") == 0) {
    if (!nvsConfig.clearAll()) {
      Serial.println("{\"err\":\"nvs_clear_failed\"}");
      return;
    }
    Serial.println("{\"ok\":\"nvs_wiped\"}");
    delay(300);
    ESP.restart();
  } else if (strcmp(type, "cards_update") == 0) {
    if (!registry.validateCardsJson(input)) {
      Serial.println("{\"err\":\"invalid_cards_schema\"}");
    } else if (registry.saveCardsIfChanged(input)) {
      registry.clampActiveIndex();
      frameCardIndex = registry.activeIndex();
      size_t count = registry.count();
      Serial.printf("{\"ok\":\"cards_updated\",\"count\":%u}\n", (unsigned)count);
      if (displayTaskHandle != nullptr) {
        xTaskNotifyGive(displayTaskHandle);
      }
    } else {
      Serial.println("{\"err\":\"cards_save_failed\"}");
    }
  }
}

#ifdef PROFILE_PORTABLE
namespace {

constexpr uint32_t PORTABLE_SETUP_PROMPT_MS = 10000;

void drawPortableSetupPrompt(BoardHAL& hal, uint32_t remainingSec) {
  hal.wakeBacklight();
  TFT_eSprite& spr = hal.canvas();
  spr.fillSprite(TFT_BLACK);

  spr.fillRect(0, 0, SCREEN_W, 24, 0x10A2);
  spr.setTextColor(TFT_CYAN, 0x10A2);
  spr.setTextSize(2);
  spr.setCursor(8, 4);
  spr.print("Wi-Fi Setup");

  spr.setTextColor(TFT_WHITE, TFT_BLACK);
  spr.setTextSize(2);
  spr.setCursor(10, 38);
  spr.print("Hold GPIO14:");

  spr.setTextColor(TFT_YELLOW, TFT_BLACK);
  spr.setCursor(10, 60);
  spr.print("Skip Wi-Fi (USB)");

  spr.setTextColor(TFT_WHITE, TFT_BLACK);
  spr.setTextSize(1);
  spr.setCursor(10, 96);
  spr.print("Short press GPIO14: Open portal now");
  spr.setCursor(10, 112);
  spr.print("USB time_sync/sysmon: Start session");

  spr.setTextColor(TFT_LIGHTGREY, TFT_BLACK);
  spr.setCursor(10, 142);
  spr.printf("Opening portal in %lus...", (unsigned long)remainingSec);

  hal.pushFrame();
}

bool isPortableUsbSessionDismissPacket(const char* line) {
  JsonDocument doc;
  if (deserializeJson(doc, line) != DeserializationError::Ok) {
    return false;
  }
  if (!doc["epoch"].isNull() || !doc["time_sync"].isNull()) {
    JsonVariant epochValue = doc["epoch"].isNull()
                                 ? doc["time_sync"]
                                 : doc["epoch"];
    int64_t hostEpoch = epochValue | (int64_t)0;
    if (hostEpoch > 1700000000LL) return true;
  }
  const char* type = doc["type"] | "";
  const char* card = doc["card"] | "";
  if (strcmp(type, "telemetry") == 0 && strcmp(card, "sysmon") == 0) {
    return true;
  }
  return false;
}

enum class PortableSetupOutcome : uint8_t {
  OPEN_PORTAL,
  SKIP_PERSIST,
  USB_SESSION
};

PortableSetupOutcome waitPortableSetupChoice(BoardHAL& hal) {
  uint32_t startMs = millis();
  uint32_t lastShownSec = UINT32_MAX;

  while (millis() - startMs < PORTABLE_SETUP_PROMPT_MS) {
    uint32_t elapsedMs = millis() - startMs;
    uint32_t remainingSec = (PORTABLE_SETUP_PROMPT_MS - elapsedMs + 999) / 1000;
    if (remainingSec != lastShownSec) {
      drawPortableSetupPrompt(hal, remainingSec);
      lastShownSec = remainingSec;
    }

    ButtonEvent ev = hal.pollButtons();
    if (ev == ButtonEvent::USER_LONG_PRESS) {
      return PortableSetupOutcome::SKIP_PERSIST;
    }
    if (ev == ButtonEvent::USER_SHORT_PRESS) {
      return PortableSetupOutcome::OPEN_PORTAL;
    }

    if (serialRxBuffer != nullptr) {
      while (Serial.available() > 0) {
        int byte = Serial.read();
        if (byte < 0) break;
        if (byte == '\n') {
          if (!serialRxOverflow && serialRxLength > 0) {
            serialRxBuffer[serialRxLength] = '\0';
            bool dismiss = isPortableUsbSessionDismissPacket(serialRxBuffer);
            handleSerialNdjson(serialRxBuffer);
            serialRxLength = 0;
            serialRxOverflow = false;
            if (dismiss) {
              return PortableSetupOutcome::USB_SESSION;
            }
          } else {
            serialRxLength = 0;
            serialRxOverflow = false;
          }
        } else if (!serialRxOverflow) {
          if (serialRxLength >= 8191) {
            serialRxOverflow = true;
            serialRxLength = 0;
          } else {
            serialRxBuffer[serialRxLength++] = (char)byte;
          }
        }
      }
    }
    delay(15);
  }
  return PortableSetupOutcome::OPEN_PORTAL;
}

}  // namespace
#endif

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(50);
  delay(300);

  serialRxBuffer = (char*)ps_malloc(8192);
  if (serialRxBuffer == nullptr) {
    serialRxBuffer = (char*)malloc(8192);
  }
  if (serialRxBuffer == nullptr) {
    Serial.println("{\"fatal\":\"serial_rx_alloc_failed\"}");
  } else {
    serialRxBuffer[0] = '\0';
  }

  stateMutex = xSemaphoreCreateMutex();
  netCommandQueue = xQueueCreate(8, sizeof(NetCommand));
  if (stateMutex == nullptr || netCommandQueue == nullptr) {
    Serial.println("{\"fatal\":\"network_task_sync_init_failed\"}");
  }

  if (!hal.begin()) {
    Serial.println("{\"fatal\":\"psram_sprite_alloc_failed\"}");
  }

  nvsConfig.begin();
  registry.begin();
  displayTaskHandle = xTaskGetCurrentTaskHandle();
  sntp_set_time_sync_notification_cb(sntpSyncNotification);

#ifdef PROFILE_PORTABLE
  bool forcePortal = nvsConfig.consumePortalRequest();
  if (forcePortal) {
    validateOtaSlot();
    PortalSetup::runAndReboot(hal, nvsConfig);
  } else if (!nvsConfig.hasWifi()) {
    if (nvsConfig.isWifiSkipped()) {
      WiFi.mode(WIFI_OFF);
      net.setWifiSkipped(true);
      validateOtaSlot();
      statusBanner = "USB-only mode";
    } else {
      PortableSetupOutcome outcome = waitPortableSetupChoice(hal);
      if (outcome == PortableSetupOutcome::SKIP_PERSIST) {
        nvsConfig.setWifiSkip(true);
        WiFi.mode(WIFI_OFF);
        net.setWifiSkipped(true);
        validateOtaSlot();
        statusBanner = "USB-only mode";
      } else if (outcome == PortableSetupOutcome::USB_SESSION) {
        WiFi.mode(WIFI_OFF);
        net.setWifiSkipped(true);
        validateOtaSlot();
        statusBanner = "USB session";
      } else {
        validateOtaSlot();
        PortalSetup::runAndReboot(hal, nvsConfig);
      }
    }
  } else {
    statusBanner = "Connecting Wi-Fi...";
    renderCurrentFrame();
    const auto& cfg = nvsConfig.get();
    net.begin(cfg.wifiSsid.c_str(), cfg.wifiPass.c_str(), POSIX_TZ);
    validateOtaSlot();
    statusBanner = net.isConnected() ? "Online (GPIO14: Next)" : "Wi-Fi failed";
  }
#else
  if (nvsConfig.consumePortalRequest() || !nvsConfig.hasWifi()) {
    validateOtaSlot();
    PortalSetup::runAndReboot(hal, nvsConfig);
  } else if (nvsConfig.hasWifi()) {
    statusBanner = "Connecting Wi-Fi...";
    renderCurrentFrame();
    const auto& cfg = nvsConfig.get();
    net.begin(cfg.wifiSsid.c_str(), cfg.wifiPass.c_str(), POSIX_TZ);
    validateOtaSlot();
    statusBanner = net.isConnected() ? "Online (GPIO14: Next)" : "Wi-Fi failed";
  } else {
    validateOtaSlot();
    statusBanner = "Unprovisioned (USB)";
  }
#endif
  renderCurrentFrame();

  if (stateMutex != nullptr && netCommandQueue != nullptr) {
    BaseType_t taskStarted =
        xTaskCreatePinnedToCore(netTask, "netTask", 8192, nullptr, 1, nullptr, 0);
    if (taskStarted != pdPASS) {
      Serial.println("{\"fatal\":\"network_task_start_failed\"}");
    }
  }
}

void loop() {
  ButtonEvent ev = hal.pollButtons();
  if (ev == ButtonEvent::USER_SHORT_PRESS) {
    hal.wakeBacklight();
    if (stateMutex != nullptr &&
        xSemaphoreTake(stateMutex, pdMS_TO_TICKS(50)) == pdTRUE) {
      cardPinned = false;
      registry.nextCard();
      frameCardIndex = registry.activeIndex();
      frameCardPinned = false;
      xSemaphoreGive(stateMutex);
    }
    renderCurrentFrame();
  } else if (ev == ButtonEvent::USER_LONG_PRESS) {
    hal.wakeBacklight();
    if (stateMutex != nullptr &&
        xSemaphoreTake(stateMutex, pdMS_TO_TICKS(50)) == pdTRUE) {
      if (registry.count() > 0 &&
          registry.activeCard().templ == CardTemplate::PET) {
        petEngine.triggerPetBurst(millis());
      } else {
        hal.toggleManualSleep();
      }
      xSemaphoreGive(stateMutex);
    }
    if (!hal.isManuallyAsleep()) renderCurrentFrame();
  } else if (ev == ButtonEvent::BOOT_SHORT_PRESS) {
    hal.wakeBacklight();
    if (stateMutex != nullptr &&
        xSemaphoreTake(stateMutex, pdMS_TO_TICKS(50)) == pdTRUE) {
      CardConfig& cur = registry.activeCard();
      if (cur.actionUrl.length() > 0) {
        queueNetCommand(NetCommand::BOOT_ACTION);
        statusBanner = "Action sent";
      } else if (cur.sourceType == FeedSourceType::HTTP_GET ||
                 cur.sourceType == FeedSourceType::UPTIME_KUMA ||
                 cur.sourceType == FeedSourceType::STILLWEATHER) {
        queueNetCommand(NetCommand::BOOT_REFRESH);
      }
      xSemaphoreGive(stateMutex);
    }
    renderCurrentFrame();
  } else if (ev == ButtonEvent::BOOT_DOUBLE_CLICK) {
    hal.wakeBacklight();
    if (stateMutex != nullptr &&
        xSemaphoreTake(stateMutex, pdMS_TO_TICKS(50)) == pdTRUE) {
      cardPinned = !cardPinned;
      frameCardPinned = cardPinned;
      xSemaphoreGive(stateMutex);
    }
    renderCurrentFrame();
  } else if (ev == ButtonEvent::BOOT_LONG_PRESS) {
    hal.wakeBacklight();
    if (stateMutex != nullptr &&
        xSemaphoreTake(stateMutex, pdMS_TO_TICKS(50)) == pdTRUE) {
      statusBanner = "Checking OTA...";
      xSemaphoreGive(stateMutex);
    }
    queueNetCommand(NetCommand::OTA);
    renderCurrentFrame();
  } else if (ev == ButtonEvent::BOOT_SETUP_HOLD) {
    hal.wakeBacklight();
    Serial.println("{\"ok\":\"entering_setup_portal\"}");
    nvsConfig.requestPortalOnNextBoot(true);
    delay(200);
    ESP.restart();
  }

  if (serialRxBuffer != nullptr) {
    while (Serial.available() > 0) {
      int byte = Serial.read();
      if (byte < 0) break;

      if (byte == '\n') {
        if (serialRxOverflow) {
          Serial.println("{\"err\":\"payload_too_large\",\"max_bytes\":8192}");
        } else {
          serialRxBuffer[serialRxLength] = '\0';
          if (serialRxLength > 0 &&
              stateMutex != nullptr &&
              xSemaphoreTake(stateMutex, pdMS_TO_TICKS(50)) == pdTRUE) {
            handleSerialNdjson(serialRxBuffer);
            xSemaphoreGive(stateMutex);
          }
        }
        serialRxLength = 0;
        serialRxOverflow = false;
      } else if (!serialRxOverflow) {
        if (serialRxLength >= 8191) {
          serialRxOverflow = true;
          serialRxLength = 0;
        } else {
          serialRxBuffer[serialRxLength++] = (char)byte;
        }
      }
    }
  }
 
  if (stateMutex != nullptr &&
      xSemaphoreTake(stateMutex, pdMS_TO_TICKS(1)) == pdTRUE) {
    bool clockActive = !registry.count() ||
        registry.cardAt(registry.activeIndex()).templ == CardTemplate::NATIVE_CLOCK;
    bool petActive = registry.count() > 0 &&
        registry.cardAt(registry.activeIndex()).templ == CardTemplate::PET;
    bool awake = !hal.isManuallyAsleep();
    xSemaphoreGive(stateMutex);

    static uint32_t lastClockSecond = 0;
    static bool clockSecondInitialized = false;
    if (clockActive && awake) {
      struct timeval tv;
      gettimeofday(&tv, nullptr);
      uint32_t second = (uint32_t)tv.tv_sec;
      if (!clockSecondInitialized || second != lastClockSecond) {
        renderCurrentFrame();
        lastClockSecond = second;
        clockSecondInitialized = true;
        gettimeofday(&tv, nullptr);
      }

      uint32_t waitMs = 1000 - (tv.tv_usec / 1000);
      if (waitMs < 1 || waitMs > 1000) waitMs = 1;
      uint32_t chunkMs = min(waitMs, (uint32_t)25);
      uint32_t notified = 0;
      xTaskNotifyWait(0, 0xffffffff, &notified, pdMS_TO_TICKS(chunkMs));
      if (notified != 0) {
        renderCurrentFrame();
      }
    } else {
      uint32_t notified = 0;
      xTaskNotifyWait(0, 0xffffffff, &notified, pdMS_TO_TICKS(25));
      if (petActive) {
        petEngine.tick(millis());
        renderCurrentFrame();
      } else if (notified != 0) {
        renderCurrentFrame();
      }
    }
  } else {
    delay(1);
  }
}