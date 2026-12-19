#pragma once
#include <Arduino.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <map>
#include "../engine/card_registry.h"
#include "../engine/nvs_config.h"

#if __has_include("x509_crt_bundle_data.h")
#include "x509_crt_bundle_data.h"
#define RONLAB_HAS_CRT_BUNDLE 1
#else
#define RONLAB_HAS_CRT_BUNDLE 0
#endif

class RootCABundleClient : public WiFiClientSecure {
 public:
  RootCABundleClient() {
#if RONLAB_HAS_CRT_BUNDLE
    // Flash-resident ESP-IDF x509_crt_bundle generated from certifi.
    // Verified by binary search directly in flash (~580 B transient pointer array in SRAM).
    setCACertBundle(X509_CRT_BUNDLE);
#else
    _use_ca_bundle = true;
#endif
    setHandshakeTimeout(5);
  }

  void configureForPublicReadOnly() {
    // Keep existing public read-only weather/stillWeather/geo endpoints working as-is.
    _use_ca_bundle = false;
    setInsecure();
  }
};

class NetWorker {
 public:
  void begin(const char* ssid, const char* pass, const char* tz);
  void setWifiSkipped(bool skipped) { _wifiSkipped = skipped; }
  bool isWifiSkipped() const { return _wifiSkipped; }
  bool isConnected() const;
  String localIp() const;

  // Serialized polling: runs at most one HTTP request per tick
  String tick(CardRegistry& registry, bool quietPinned = false);
  void tickHeartbeat(const char* pushUrl, uint32_t intervalSec = 60);
  bool fetchCardNow(CardConfig& card, CardRegistry& registry);
  void triggerActionUrl(const String& url);
  String checkAndApplyOta(const char* manifestUrl,
                          const char* currentVer,
                          NvsConfigStore* nvsConfig = nullptr);

 private:
  uint32_t _lastHttpMs = 0;
  uint32_t _lastHeartbeatMs = 0;
  uint32_t _lastKumaMetaMs = 0;
  bool _kumaHeartbeatPending = false;
  bool _wasConnected = false;
  bool _wifiSkipped = false;
  bool _geo_lookup_attempted = false;
  bool _geo_resolved = false;
  float _geo_lat = 39.83f;
  float _geo_lon = -98.58f;
  std::map<String, String> _kumaMonitorNames;

  bool beginHttp(HTTPClient& http, RootCABundleClient& tlsClient, const String& url);
  void ensureGeoResolved();
  String weatherUrlWithGeo(const String& url) const;
  bool fetchUptimeKuma(CardConfig& card);
  bool refreshKumaMonitorNames(const String& baseUrl, const String& slug,
                               String& errOut);
  bool fetchStillWeather(CardConfig& card);
  bool downloadAndFlashPartition(const String& url,
                                 const String& expectedSha,
                                 int updateCommand,
                                 String& errOut);
  static bool isNewerVersion(const String& remote, const String& local);
};