#include "portal_setup.h"
#include <WiFi.h>
#include <WiFiManager.h>

namespace {
constexpr const char* AP_SSID = "ronlab-display-setup";
constexpr uint16_t PORTAL_TIMEOUT = 180;

void drawPortalScreen(BoardHAL& hal, const char* apName, const char* ipStr) {
  hal.wakeBacklight();
  TFT_eSprite& spr = hal.canvas();
  spr.fillSprite(TFT_BLACK);

  spr.fillRect(0, 0, SCREEN_W, 24, 0x10A2);
  spr.setTextColor(TFT_CYAN, 0x10A2);
  spr.setTextSize(2);
  spr.setCursor(8, 4);
  spr.print("Wi-Fi Setup Portal");

  spr.setTextColor(TFT_WHITE, TFT_BLACK);
  spr.setTextSize(2);
  spr.setCursor(10, 36);
  spr.print("1. Join Wi-Fi AP:");

  spr.setTextColor(TFT_YELLOW, TFT_BLACK);
  spr.setCursor(10, 58);
  spr.print(apName);

  spr.setTextColor(TFT_WHITE, TFT_BLACK);
  spr.setCursor(10, 88);
  spr.print("2. Open in browser:");

  spr.setTextColor(TFT_GREEN, TFT_BLACK);
  spr.setCursor(10, 110);
  spr.printf("http://%s", ipStr);

  spr.setTextColor(TFT_LIGHTGREY, TFT_BLACK);
  spr.setTextSize(1);
  spr.setCursor(10, 146);
  spr.print("Auto-reboots after save or 3 min timeout");

  hal.pushFrame();
}
}

namespace PortalSetup {

void runAndReboot(BoardHAL& hal, NvsConfigStore& nvsConfig) {
  drawPortalScreen(hal, AP_SSID, "192.168.4.1");

  WiFi.mode(WIFI_AP_STA);
  WiFiManager wm;
  wm.setDebugOutput(false);
  wm.setConfigPortalTimeout(PORTAL_TIMEOUT);
  wm.setBreakAfterConfig(true);

  const DeviceConfig& existing = nvsConfig.get();
  WiFiManagerParameter pOtaUrl(
      "ota_url",
      "OTA Manifest URL (optional)",
      existing.otaManifestUrl.c_str(),
      160);
  WiFiManagerParameter pKumaPush(
      "kuma_push",
      "Uptime Kuma Push URL (optional)",
      existing.kumaPushUrl.c_str(),
      160);

  wm.addParameter(&pOtaUrl);
  wm.addParameter(&pKumaPush);

  bool connected = wm.startConfigPortal(AP_SSID);

  String newSsid = wm.getWiFiSSID();
  String newPass = wm.getWiFiPass();
  String newOta = String(pOtaUrl.getValue());
  String newPush = String(pKumaPush.getValue());
  newOta.trim();
  newPush.trim();

  if (newSsid.length() > 0) {
    nvsConfig.setWifi(newSsid, newPass);
  }
  if (newOta.length() > 0 || newPush.length() > 0) {
    nvsConfig.setUrls(newOta, newPush);
  }

  Serial.printf("{\"portal_done\":%s,\"ssid\":\"%s\"}\n",
                connected ? "true" : "false",
                newSsid.c_str());

  delay(400);
  ESP.restart();
}

}
