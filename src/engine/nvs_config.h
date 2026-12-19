#pragma once
#include <Arduino.h>

struct DeviceConfig {
  String wifiSsid;
  String wifiPass;
  String otaManifestUrl;
  String kumaPushUrl;
  String fsVersion;
  bool wifiSkip = false;
};

class NvsConfigStore {
 public:
  void begin();
  const DeviceConfig& get() const { return _cfg; }
  bool hasWifi() const { return _cfg.wifiSsid.length() > 0; }
  bool isWifiSkipped() const { return _cfg.wifiSkip; }
  const String& otaUrl() const { return _cfg.otaManifestUrl; }
  const String& fsVersion() const { return _cfg.fsVersion; }

  bool setWifi(const String& ssid, const String& pass);
  bool setWifiSkip(bool skip);
  bool setUrls(const String& otaUrl, const String& kumaPushUrl);
  bool setFsVersion(const String& version);
  void requestPortalOnNextBoot(bool enable);
  bool consumePortalRequest();
  bool clearAll();

 private:
  DeviceConfig _cfg;
  void loadFallbacks();
};