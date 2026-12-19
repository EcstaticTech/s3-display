#include "net_worker.h"
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <Update.h>
#include <esp_crt_bundle.h>
#include <esp_heap_caps.h>
#include <mbedtls/sha256.h>
#include <time.h>
#include <string.h>

namespace {

constexpr time_t MIN_VALID_EPOCH = 1700000000;
constexpr const char* GEO_LOOKUP_URL = "http://ip-api.com/json/?fields=status,lat,lon";

bool isSystemTimeValid() {
  return time(nullptr) > MIN_VALID_EPOCH;
}

bool isPublicReadOnlyWeatherUrl(const String& url) {
  return url.startsWith("https://api.open-meteo.com/") ||
         url.startsWith("https://stillweather-lightning.ronlab.workers.dev/") ||
         url.startsWith("https://ip-api.com/");
}

String normalizeBaseUrl(String baseUrl) {
  while (baseUrl.endsWith("/")) {
    baseUrl.remove(baseUrl.length() - 1);
  }
  return baseUrl;
}

}

bool NetWorker::beginHttp(HTTPClient& http,
                          RootCABundleClient& tlsClient,
                          const String& url) {
  http.setFollowRedirects(HTTPC_STRICT_FOLLOW_REDIRECTS);
  http.setConnectTimeout(2500);
  http.setTimeout(3500);
  if (url.startsWith("https://")) {
    if (isPublicReadOnlyWeatherUrl(url)) {
      tlsClient.configureForPublicReadOnly();
    }
    return http.begin(tlsClient, url);
  }
  return http.begin(url);
}

void NetWorker::begin(const char* ssid, const char* pass, const char* tz) {
  _wifiSkipped = false;
  WiFi.mode(WIFI_STA);
  WiFi.begin(ssid, pass);

  uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) {
    delay(200);
  }
  if (WiFi.status() == WL_CONNECTED) {
    configTzTime(tz, "pool.ntp.org", "time.nist.gov");
  }
}

bool NetWorker::isConnected() const {
  return WiFi.status() == WL_CONNECTED;
}

String NetWorker::localIp() const {
  return isConnected() ? WiFi.localIP().toString() : "offline";
}

void NetWorker::ensureGeoResolved() {
  if (_wifiSkipped || !isConnected() || _geo_lookup_attempted) return;
  const String geoUrl(GEO_LOOKUP_URL);
  if (geoUrl.startsWith("https://") && !isSystemTimeValid()) return;
  _geo_lookup_attempted = true;
  _lastHttpMs = millis();

  RootCABundleClient tls;
  HTTPClient http;
  http.useHTTP10(true);
  http.setConnectTimeout(2500);
  http.setTimeout(4000);
  if (geoUrl.startsWith("https://")) {
    if (isPublicReadOnlyWeatherUrl(geoUrl)) {
      tls.configureForPublicReadOnly();
    }
    if (!http.begin(tls, geoUrl)) return;
  } else if (!http.begin(geoUrl)) {
    return;
  }

  int code = http.GET();
  if (code != HTTP_CODE_OK) {
    http.end();
    return;
  }

  String payload = http.getString();
  http.end();
  if (payload.length() == 0) return;

  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, payload);
  if (err != DeserializationError::Ok) return;

  JsonObjectConst result = doc.as<JsonObjectConst>();
  if (result.isNull() || result["status"].as<String>() != "success") return;
  if (result["lat"].isNull() || result["lon"].isNull()) return;

  float lat = result["lat"].as<float>();
  float lon = result["lon"].as<float>();
  if (!isfinite(lat) || !isfinite(lon) ||
      lat < -90.0f || lat > 90.0f ||
      lon < -180.0f || lon > 180.0f) {
    return;
  }

  _geo_lat = lat;
  _geo_lon = lon;
  _geo_resolved = true;
}

String NetWorker::weatherUrlWithGeo(const String& url) const {
  if (!_geo_resolved ||
      url.indexOf("api.open-meteo.com/v1/forecast") < 0) {
    return url;
  }

  String resolved = url;
  const float coords[] = {_geo_lat, _geo_lon};
  const char* names[] = {"latitude", "longitude"};
  for (size_t i = 0; i < 2; i++) {
    String key = String(names[i]) + "=";
    int start = resolved.indexOf(key);
    if (start < 0) continue;
    start += key.length();
    int end = resolved.indexOf('&', start);
    if (end < 0) end = resolved.length();
    String value = String(coords[i], 6);
    String prefix = resolved.substring(0, start);
    String suffix = resolved.substring(end);
    resolved = prefix + value + suffix;
  }
  return resolved;
}

String NetWorker::tick(CardRegistry& registry, bool quietPinned) {
  uint32_t now = millis();
  for (size_t i = 0; i < registry.count(); i++) {
    CardConfig& card = registry.cardAt(i);
    bool stale = isCardStale(card, now);
    if (stale != card.runtime.stale) {
      card.runtime.stale = stale;
      if (i == registry.activeIndex()) {
        return card.id;
      }
    }
  }

  if (_wifiSkipped) {
    _wasConnected = false;
    return "";
  }

  if (!isConnected()) {
    if (_wasConnected) {
      _geo_lookup_attempted = false;
      _geo_resolved = false;
      _geo_lat = 39.83f;
      _geo_lon = -98.58f;
    }
    for (size_t i = 0; i < registry.count(); i++) {
      CardConfig& card = registry.cardAt(i);
      if (card.sourceType == FeedSourceType::STILLWEATHER &&
          card.runtime.errorMsg != "Offline (Stillwater)") {
        card.runtime.errorMsg = "Offline (Stillwater)";
      }
    }
    _wasConnected = false;
    return "";
  }
  if (!_wasConnected) {
    for (size_t i = 0; i < registry.count(); i++) {
      CardConfig& card = registry.cardAt(i);
      if (card.sourceType == FeedSourceType::HTTP_GET ||
          card.sourceType == FeedSourceType::UPTIME_KUMA ||
          card.sourceType == FeedSourceType::STILLWEATHER) {
        card.runtime.lastPollMs = 0;
      }
    }
    _wasConnected = true;
    ensureGeoResolved();
  }
  if (now - _lastHttpMs < 3000) return ""; // Serialize requests and leave time for UI input
  struct timeval tv;
  gettimeofday(&tv, nullptr);
  uint32_t wallMs = tv.tv_usec / 1000;
  if (wallMs < 400 || wallMs > 600) return "";
  if (quietPinned) return "";

  for (size_t i = 0; i < registry.count(); i++) {
    CardConfig& c = registry.cardAt(i);
    bool isPollable = c.sourceType == FeedSourceType::HTTP_GET ||
                      c.sourceType == FeedSourceType::UPTIME_KUMA ||
                      c.sourceType == FeedSourceType::STILLWEATHER;
    if (!isPollable || c.sourceUrl.length() == 0) {
      continue;
    }
    if (c.sourceUrl.startsWith("https://") && !isSystemTimeValid()) {
      if (!c.runtime.hasData && c.runtime.errorMsg != "Waiting for time sync") {
        c.runtime.errorMsg = "Waiting for time sync";
        if (i == registry.activeIndex()) {
          return c.id;
        }
      }
      continue;
    }
    bool isKuma = c.sourceType == FeedSourceType::UPTIME_KUMA;
    bool needsKumaMetadata = isKuma &&
        (_kumaMonitorNames.empty() || (now - _lastKumaMetaMs) >= 900000UL);
    if ((isKuma && _kumaHeartbeatPending) || needsKumaMetadata ||
        c.runtime.lastPollMs == 0 ||
        (now - c.runtime.lastPollMs) >= (c.refreshSec * 1000UL)) {
      const String prevErr = c.runtime.errorMsg;
      if (fetchCardNow(c, registry)) {
        return c.id;
      }
      if (i == registry.activeIndex() && c.runtime.errorMsg != prevErr) {
        return c.id;
      }
      break; // Only one TLS/HTTP socket at a time (R2)
    }
  }
  return "";
}

bool NetWorker::fetchCardNow(CardConfig& card, CardRegistry& registry) {
  if (_wifiSkipped || !isConnected() || card.sourceUrl.length() == 0) return false;
  if (card.sourceUrl.startsWith("https://") && !isSystemTimeValid()) {
    if (!card.runtime.hasData) {
      card.runtime.errorMsg = "Waiting for time sync";
    }
    return false;
  }
  if (card.sourceType == FeedSourceType::HTTP_GET &&
      card.sourceUrl.indexOf("api.open-meteo.com/v1/forecast") >= 0 &&
      !_geo_lookup_attempted) {
    ensureGeoResolved();
  }
  uint32_t now = millis();
  if (now - _lastHttpMs < 3000) return false;
  card.runtime.lastPollMs = now;
  _lastHttpMs = now;
  if (card.sourceType == FeedSourceType::UPTIME_KUMA) {
    return fetchUptimeKuma(card);
  }
  if (card.sourceType == FeedSourceType::STILLWEATHER) {
    return fetchStillWeather(card);
  }

  String requestUrl = weatherUrlWithGeo(card.sourceUrl);
  String payload;
  {
    RootCABundleClient tls;
    HTTPClient http;
    if (!beginHttp(http, tls, requestUrl)) {
      card.runtime.errorMsg = "Bad feed URL";
      Serial.printf("{\"http_get_begin_err\":true,\"card\":\"%s\",\"heap\":%u}\n",
                    card.id.c_str(),
                    (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
      return false;
    }
    http.useHTTP10(true);
    http.setTimeout(5000);

    int code = http.GET();
    if (code != HTTP_CODE_OK) {
      const unsigned freeInternalHeap =
          (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
      if (code <= 0 && requestUrl.startsWith("https://")) {
        char tlsErr[96] = {};
        int tlsErrCode = tls.lastError(tlsErr, sizeof(tlsErr));
        Serial.printf("{\"http_get_err\":%d,\"card\":\"%s\",\"tls_err\":%d,\"tls\":\"%s\",\"heap\":%u}\n",
                      code, card.id.c_str(), tlsErrCode, tlsErr, freeInternalHeap);
      } else if (code <= 0) {
        Serial.printf("{\"http_get_err\":%d,\"card\":\"%s\",\"heap\":%u}\n",
                      code, card.id.c_str(), freeInternalHeap);
      } else {
        Serial.printf("{\"http_get_err\":%d,\"card\":\"%s\"}\n",
                      code, card.id.c_str());
      }
      card.runtime.errorMsg = "HTTP " + String(code);
      http.end();
      tls.stop();
      return false;
    }

    payload = http.getString();
    http.end();
    tls.stop();
  } // Free TLS buffers and sockets before JSON parsing

  if (payload.length() == 0) {
    card.runtime.errorMsg = "Empty body";
    Serial.printf("{\"http_get_empty\":true,\"card\":\"%s\"}\n",
                  card.id.c_str());
    return false;
  }

  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, payload);
  if (err != DeserializationError::Ok) {
    card.runtime.errorMsg = String("JSON: ") + err.c_str();
    Serial.printf("{\"http_get_json_err\":\"%s\",\"card\":\"%s\",\"bytes\":%u}\n",
                  err.c_str(), card.id.c_str(), (unsigned)payload.length());
    return false;
  }

  bool applied = registry.applyPayload(card.id, doc.as<JsonVariantConst>());
  if (!applied) {
    Serial.printf("{\"http_get_apply_err\":\"%s\",\"card\":\"%s\"}\n",
                  card.runtime.errorMsg.c_str(), card.id.c_str());
  }
  return applied;
}

bool NetWorker::fetchStillWeather(CardConfig& card) {
  RootCABundleClient tls;
  HTTPClient http;
  if (!beginHttp(http, tls, card.sourceUrl)) {
    card.runtime.errorMsg = "SW URL err";
    return false;
  }

  int code = http.GET();
  if (code != HTTP_CODE_OK) {
    if (code <= 0) {
      char tlsErr[96] = {};
      int tlsErrCode = tls.lastError(tlsErr, sizeof(tlsErr));
      Serial.printf("{\"sw_http_err\":%d,\"tls_err\":%d,\"tls\":\"%s\",\"heap\":%u}\n",
                    code, tlsErrCode, tlsErr,
                    (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
    }
    card.runtime.errorMsg = "SW HTTP " + String(code);
    http.end();
    tls.stop();
    return false;
  }

  JsonDocument filter;
  filter["health"]["feed_ok"] = true;
  filter["sites"][card.siteKey]["clearance_status"] = true;
  filter["sites"][card.siteKey]["clearance_remaining_min"] = true;
  filter["sites"][card.siteKey]["nearest_flash"] = true;
  filter["sites"][card.siteKey]["ring_counts"]["0_10"]["m30"] = true;
  filter["sites"][card.siteKey]["ring_counts"]["10_15"]["m30"] = true;
  filter["sites"][card.siteKey]["cells"] = true;

  JsonDocument doc;
  DeserializationError err =
      deserializeJson(doc, http.getStream(), DeserializationOption::Filter(filter));
  http.end();
  tls.stop();

  if (err != DeserializationError::Ok) {
    card.runtime.errorMsg = "SW JSON err";
    return false;
  }

  JsonObjectConst site = doc["sites"][card.siteKey].as<JsonObjectConst>();
  if (site.isNull()) {
    card.runtime.errorMsg = "Site missing";
    return false;
  }

  float holdRem = site["clearance_remaining_min"] | 0.0f;
  String statusStr = site["clearance_status"] | "clear";
  statusStr.toUpperCase();
  card.refreshSec = (statusStr != "CLEAR" || holdRem > 0.0f) ? 60 : 300;

  String nearestStr = "None <30 mi";
  JsonVariantConst nearestFlash = site["nearest_flash"];
  if (!nearestFlash.isNull() && nearestFlash.is<JsonObjectConst>()) {
    float distMi = nearestFlash["distance_mi"] | -1.0f;
    if (distMi >= 0.0f) {
      nearestStr = String(distMi, 1) + " mi";
    }
  }

  int m30_10 = site["ring_counts"]["0_10"]["m30"] | 0;
  int m30_15 = site["ring_counts"]["10_15"]["m30"] | 0;
  size_t cellCount = site["cells"].is<JsonArrayConst>()
                         ? site["cells"].as<JsonArrayConst>().size()
                         : 0;

  card.runtime.gaugeValue = holdRem;
  card.runtime.gaugeMax = 30.0f;
  card.runtime.gaugeUnit = "min";
  card.runtime.sub1 = statusStr + " | " + nearestStr;
  card.runtime.sub2 = "30m:" + String(m30_10 + m30_15) +
                      " | Cells:" + String(cellCount);
  card.runtime.valid = true;
  card.runtime.hasData = true;
  card.runtime.stale = false;
  card.runtime.lastUpdatedMs = millis();
  card.runtime.errorMsg = "";

  Serial.printf("{\"stillweather\":{\"site\":\"%s\",\"status\":\"%s\",\"hold_min\":%.1f}}\n",
                card.siteKey.c_str(), statusStr.c_str(), holdRem);
  return true;
}

bool NetWorker::refreshKumaMonitorNames(const String& baseUrl, const String& slug,
                                        String& errOut) {
  String url = normalizeBaseUrl(baseUrl) + "/api/status-page/" + slug;
  RootCABundleClient tls;
  HTTPClient http;
  if (!beginHttp(http, tls, url)) {
    errOut = "Kuma bad URL";
    return false;
  }
  http.setTimeout(3500);

  int code = http.GET();
  if (code != HTTP_CODE_OK) {
    errOut = "Kuma meta " + String(code);
    Serial.printf("{\"kuma_meta_err\":%d,\"url\":\"%s\"}\n", code, url.c_str());
    http.end();
    return false;
  }

  String payload = http.getString();
  http.end();

  JsonDocument filter;
  filter["publicGroupList"][0]["monitorList"][0]["id"] = true;
  filter["publicGroupList"][0]["monitorList"][0]["name"] = true;

  JsonDocument doc;
  DeserializationError err =
      deserializeJson(doc, payload, DeserializationOption::Filter(filter));
  if (err != DeserializationError::Ok) {
    errOut = String("Meta JSON: ") + err.c_str();
    Serial.printf("{\"kuma_meta_json_err\":\"%s\"}\n", err.c_str());
    return false;
  }

  std::map<String, String> monitorNames;
  for (JsonObjectConst group : doc["publicGroupList"].as<JsonArrayConst>()) {
    for (JsonObjectConst monitor : group["monitorList"].as<JsonArrayConst>()) {
      String id = String(monitor["id"] | -1);
      String name = monitor["name"] | "";
      if (id != "-1" && name.length() > 0) {
        monitorNames[id] = name;
      }
    }
  }
  if (monitorNames.empty()) {
    errOut = "0 monitors in slug";
    return false;
  }

  _kumaMonitorNames.swap(monitorNames);
  _lastKumaMetaMs = millis();
  errOut = "";
  return true;
}

bool NetWorker::fetchUptimeKuma(CardConfig& card) {
  uint32_t now = millis();
  if (_kumaMonitorNames.empty() || (now - _lastKumaMetaMs) >= 900000UL) {
    String metaErr;
    if (!refreshKumaMonitorNames(card.sourceUrl, card.kumaSlug, metaErr)) {
      _lastKumaMetaMs = millis();
      card.runtime.errorMsg = metaErr;
      return false;
    }
    _kumaHeartbeatPending = true;
    return true;
  }

  _kumaHeartbeatPending = false;
  String heartbeatUrl = normalizeBaseUrl(card.sourceUrl) +
      "/api/status-page/heartbeat/" + card.kumaSlug;
  RootCABundleClient tls;
  HTTPClient http;
  if (!beginHttp(http, tls, heartbeatUrl)) {
    card.runtime.errorMsg = "Kuma HB URL err";
    return false;
  }
  http.setTimeout(3500);

  int code = http.GET();
  if (code != HTTP_CODE_OK) {
    card.runtime.errorMsg = "Kuma HTTP " + String(code);
    Serial.printf("{\"kuma_heartbeat_http_err\":%d,\"url\":\"%s\"}\n",
                  code, heartbeatUrl.c_str());
    http.end();
    return false;
  }

  String hbPayload = http.getString();
  http.end();

  JsonDocument filter;
  filter["heartbeatList"]["*"][0]["status"] = true;
  filter["heartbeatList"]["*"][0]["ping"] = true;
  filter["uptimeList"]["*"] = true;

  JsonDocument doc;
  DeserializationError err =
      deserializeJson(doc, hbPayload, DeserializationOption::Filter(filter));
  if (err != DeserializationError::Ok) {
    card.runtime.errorMsg = String("Kuma JSON: ") + err.c_str();
    Serial.printf("{\"kuma_heartbeat_json_err\":\"%s\"}\n", err.c_str());
    return false;
  }

  JsonObjectConst heartbeats = doc["heartbeatList"].as<JsonObjectConst>();
  JsonObjectConst uptimeList = doc["uptimeList"].as<JsonObjectConst>();
  if (heartbeats.isNull()) {
    card.runtime.errorMsg = "No heartbeats";
    return false;
  }

  card.runtime.badges.clear();
  for (const auto& entry : _kumaMonitorNames) {
    JsonArrayConst history = heartbeats[entry.first].as<JsonArrayConst>();
    String state = "WARN";
    String pingLabel = "--";
    if (!history.isNull() && history.size() > 0) {
      JsonObjectConst latest = history[history.size() - 1].as<JsonObjectConst>();
      int status = latest["status"] | -1;
      if (status == 1) state = "UP";
      else if (status == 0) state = "DOWN";
      if (!latest["ping"].isNull()) {
        pingLabel = String(latest["ping"] | 0) + "ms";
      }
    }

    String upKey = entry.first + "_24";
    String uptimeLabel;
    if (!uptimeList.isNull() && !uptimeList[upKey].isNull()) {
      float ratio = uptimeList[upKey] | 0.0f;
      uptimeLabel = String(ratio * 100.0f, 1) + "%";
    }

    StatusBadgeItem badge;
    badge.name = entry.second;
    badge.state = state;
    badge.uptime = uptimeLabel;
    badge.ping = pingLabel;
    card.runtime.badges.push_back(badge);
  }

  card.runtime.valid = true;
  card.runtime.hasData = true;
  card.runtime.stale = false;
  card.runtime.lastUpdatedMs = millis();
  card.runtime.errorMsg = "";
  return true;
}

void NetWorker::tickHeartbeat(const char* pushUrl, uint32_t intervalSec) {
  if (_wifiSkipped || !isConnected() || pushUrl == nullptr || pushUrl[0] == '\0') return;

  uint32_t now = millis();
  if (_lastHeartbeatMs != 0 && (now - _lastHeartbeatMs) < intervalSec * 1000UL) return;
  if (now - _lastHttpMs < 3000) return;

  _lastHeartbeatMs = now;
  _lastHttpMs = now;

  String url(pushUrl);
  url += url.indexOf('?') >= 0 ? "&" : "?";
  url += "status=up&msg=RSSI%20";
  url += String(WiFi.RSSI());
  url += "%20dBm";

  RootCABundleClient tls;
  HTTPClient http;
  if (!beginHttp(http, tls, url)) {
    Serial.println("{\"kuma_push\":\"begin_failed\"}");
    return;
  }
  http.setTimeout(3500);

  int code = http.GET();
  http.end();
  if (code < 200 || code >= 300) {
    Serial.printf("{\"kuma_push_http\":%d}\n", code);
  }
}

void NetWorker::triggerActionUrl(const String& url) {
  if (_wifiSkipped || !isConnected() || url.length() == 0) return;
  _lastHttpMs = millis();
  RootCABundleClient tls;
  HTTPClient http;
  if (beginHttp(http, tls, url)) {
    http.setTimeout(3500);
    http.POST("");
    http.end();
  }
}

bool NetWorker::isNewerVersion(const String& remote, const String& local) {
  int rMaj = 0, rMin = 0, rPat = 0, lMaj = 0, lMin = 0, lPat = 0;
  if (sscanf(remote.c_str(), "%d.%d.%d", &rMaj, &rMin, &rPat) < 2) {
    return false;
  }
  sscanf(local.c_str(), "%d.%d.%d", &lMaj, &lMin, &lPat);
  if (rMaj != lMaj) return rMaj > lMaj;
  if (rMin != lMin) return rMin > lMin;
  return rPat > lPat;
}

bool NetWorker::downloadAndFlashPartition(const String& url,
                                          const String& expectedSha,
                                          int updateCommand,
                                          String& errOut) {
  const char* target = (updateCommand == U_SPIFFS) ? "fs" : "fw";
  if (url.length() == 0 || expectedSha.length() != 64) {
    errOut = "OTA err: bad " + String(target) + " entry";
    return false;
  }

  RootCABundleClient binaryTls;
  HTTPClient binHttp;
  if (!beginHttp(binHttp, binaryTls, url)) {
    errOut = "OTA err: bad " + String(target) + " URL";
    return false;
  }
  binHttp.setTimeout(15000);

  int binCode = binHttp.GET();
  int len = binHttp.getSize();
  if (binCode != HTTP_CODE_OK || len <= 0) {
    if (binCode <= 0 && url.startsWith("https://")) {
      char tlsErr[96] = {};
      int tlsErrCode = binaryTls.lastError(tlsErr, sizeof(tlsErr));
      Serial.printf(
          "{\"ota_err\":true,\"target\":\"%s\",\"http\":%d,\"tls_err\":%d,\"tls\":\"%s\"}\n",
          target, binCode, tlsErrCode, tlsErr);
    } else {
      Serial.printf(
          "{\"ota_err\":true,\"target\":\"%s\",\"http\":%d,\"len\":%d}\n",
          target, binCode, len);
    }
    binHttp.end();
    binaryTls.stop();
    errOut = String(target) + " HTTP " + String(binCode);
    return false;
  }

  if (!Update.begin(len, updateCommand)) {
    Serial.printf("{\"ota_err\":true,\"target\":\"%s\",\"reason\":\"no_space\",\"len\":%d}\n",
                  target, len);
    binHttp.end();
    binaryTls.stop();
    errOut = "OTA err: no space";
    return false;
  }

  WiFiClient* stream = binHttp.getStreamPtr();
  mbedtls_sha256_context sha;
  mbedtls_sha256_init(&sha);
  mbedtls_sha256_starts(&sha, 0);

  uint8_t buf[1024];
  size_t total = 0;
  uint32_t lastRx = millis();

  while (binHttp.connected() && total < (size_t)len) {
    size_t avail = stream->available();
    if (avail > 0) {
      int n = stream->readBytes(buf, avail > sizeof(buf) ? sizeof(buf) : avail);
      if (n > 0) {
        mbedtls_sha256_update(&sha, buf, n);
        if (Update.write(buf, n) != (size_t)n) {
          Update.abort();
          mbedtls_sha256_free(&sha);
          binHttp.end();
          binaryTls.stop();
          Serial.printf("{\"ota_err\":true,\"target\":\"%s\",\"reason\":\"write_failed\"}\n", target);
          errOut = "OTA write err";
          return false;
        }
        total += n;
        lastRx = millis();
      }
    } else if (millis() - lastRx > 10000) {
      Update.abort();
      mbedtls_sha256_free(&sha);
      binHttp.end();
      binaryTls.stop();
      Serial.printf("{\"ota_err\":true,\"target\":\"%s\",\"reason\":\"timeout\"}\n", target);
      errOut = "OTA timeout";
      return false;
    }
    delay(1);
  }
  binHttp.end();
  binaryTls.stop();

  uint8_t hash[32];
  mbedtls_sha256_finish(&sha, hash);
  mbedtls_sha256_free(&sha);

  if (total != (size_t)len) {
    Update.abort();
    Serial.printf("{\"ota_err\":true,\"target\":\"%s\",\"reason\":\"truncated\",\"got\":%u,\"want\":%d}\n",
                  target, (unsigned)total, len);
    errOut = "OTA truncated";
    return false;
  }

  char hex[65];
  for (int i = 0; i < 32; i++) sprintf(hex + i * 2, "%02x", hash[i]);
  hex[64] = '\0';

  if (strcasecmp(hex, expectedSha.c_str()) != 0) {
    Update.abort();
    Serial.printf("{\"ota_err\":true,\"target\":\"%s\",\"reason\":\"sha256_mismatch\"}\n", target);
    errOut = "SHA-256 MISMATCH!";
    return false;
  }
  if (!Update.end(true)) {
    Serial.printf("{\"ota_err\":true,\"target\":\"%s\",\"reason\":\"finalize_failed\"}\n", target);
    errOut = "OTA finalize err";
    return false;
  }

  errOut = "";
  return true;
}

String NetWorker::checkAndApplyOta(const char* manifestUrl,
                                   const char* currentVer,
                                   NvsConfigStore* nvsConfig) {
  if (_wifiSkipped) return "OTA err: Wi-Fi skipped";
  if (!isConnected()) return "OTA err: no Wi-Fi";
  if (manifestUrl == nullptr || manifestUrl[0] == '\0') {
    return "OTA err: bad URL";
  }

  JsonDocument doc;
  {
    RootCABundleClient manifestTls;
    HTTPClient http;
    http.setTimeout(8000);
    if (!beginHttp(http, manifestTls, manifestUrl)) return "OTA err: bad URL";

    int code = http.GET();
    if (code != HTTP_CODE_OK) {
      if (code <= 0 && String(manifestUrl).startsWith("https://")) {
        char tlsErr[96] = {};
        int tlsErrCode = manifestTls.lastError(tlsErr, sizeof(tlsErr));
        Serial.printf(
            "{\"ota_err\":true,\"target\":\"manifest\",\"http\":%d,\"tls_err\":%d,\"tls\":\"%s\"}\n",
            code, tlsErrCode, tlsErr);
      } else {
        Serial.printf("{\"ota_err\":true,\"target\":\"manifest\",\"http\":%d}\n", code);
      }
      http.end();
      manifestTls.stop();
      return "OTA HTTP " + String(code);
    }

    DeserializationError err = deserializeJson(doc, http.getStream());
    http.end();
    manifestTls.stop();
    if (err != DeserializationError::Ok) {
      Serial.printf("{\"ota_err\":true,\"target\":\"manifest\",\"reason\":\"bad_json\"}\n");
      return "OTA err: bad JSON";
    }
  } // Free manifest TLS buffers and sockets before binary downloads

  const String fwVer = doc["fw_version"] | (doc["version"] | "");
  const String fwUrl = doc["fw_url"] | (doc["url"] | "");
  const String fwSha = doc["fw_sha256"] | (doc["sha256"] | "");

  const String fsVer = doc["fs_version"] | "";
  const String fsUrl = doc["fs_url"] | "";
  const String fsSha = doc["fs_sha256"] | "";

  const bool hasValidFw =
      fwVer.length() > 0 && fwUrl.length() > 0 && fwSha.length() == 64;
  const bool hasValidFs =
      fsVer.length() > 0 && fsUrl.length() > 0 && fsSha.length() == 64;

  if (!hasValidFw && !hasValidFs) {
    Serial.println("{\"ota_err\":true,\"target\":\"manifest\",\"reason\":\"bad_manifest\"}");
    return "OTA err: bad manifest";
  }

  const String currentFsVer =
      (nvsConfig != nullptr && nvsConfig->fsVersion().length() > 0)
          ? nvsConfig->fsVersion()
          : String(currentVer);

  const bool needFw = hasValidFw && isNewerVersion(fwVer, currentVer);
  const bool needFs = hasValidFs && isNewerVersion(fsVer, currentFsVer);

  Serial.printf(
      "{\"ota_check\":true,\"fw_cur\":\"%s\",\"fw_new\":\"%s\",\"need_fw\":%s,"
      "\"fs_cur\":\"%s\",\"fs_new\":\"%s\",\"need_fs\":%s}\n",
      currentVer, fwVer.c_str(), needFw ? "true" : "false",
      currentFsVer.c_str(), fsVer.c_str(), needFs ? "true" : "false");

  if (!needFw && !needFs) {
    return "Up to date (" + String(currentVer) + ")";
  }

  // Safe dual-update ordering: flash LittleFS (U_SPIFFS) first, persist fs_version
  // in NVS, then flash firmware (U_FLASH) and reboot.
  if (needFs) {
    String fsErr;
    if (!downloadAndFlashPartition(fsUrl, fsSha, U_SPIFFS, fsErr)) {
      return fsErr;
    }
    if (nvsConfig != nullptr) {
      nvsConfig->setFsVersion(fsVer);
    }
    Serial.printf("{\"ota_fs_ok\":true,\"version\":\"%s\"}\n", fsVer.c_str());
  }

  if (needFw) {
    String fwErr;
    if (!downloadAndFlashPartition(fwUrl, fwSha, U_FLASH, fwErr)) {
      return fwErr;
    }
    Serial.printf("{\"ota_fw_ok\":true,\"version\":\"%s\"}\n", fwVer.c_str());
    delay(500);
    ESP.restart();
    return "Rebooting...";
  }

  // Only LittleFS updated: reboot so CardRegistry reloads /cards.json and /pet/*.bin.
  delay(500);
  ESP.restart();
  return "FS updated, rebooting";
}