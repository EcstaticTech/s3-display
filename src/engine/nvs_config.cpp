#include "nvs_config.h"
#include <Preferences.h>
#include "config/profile_config.h"
#include "board_config.h"

namespace {
constexpr const char* NVS_NS = "ronlab_cfg";
}

void NvsConfigStore::loadFallbacks() {
#ifdef WIFI_SSID
  if (_cfg.wifiSsid.length() == 0) _cfg.wifiSsid = WIFI_SSID;
#endif
#ifdef WIFI_PASSWORD
  if (_cfg.wifiPass.length() == 0) _cfg.wifiPass = WIFI_PASSWORD;
#endif
#ifdef OTA_MANIFEST_URL
  if (_cfg.otaManifestUrl.length() == 0) _cfg.otaManifestUrl = OTA_MANIFEST_URL;
#endif
#if defined(PROFILE_PORTABLE) && defined(DEFAULT_PORTABLE_OTA_URL)
  if (_cfg.otaManifestUrl.length() == 0) _cfg.otaManifestUrl = DEFAULT_PORTABLE_OTA_URL;
#endif
#ifdef KUMA_PUSH_URL
  if (_cfg.kumaPushUrl.length() == 0) _cfg.kumaPushUrl = KUMA_PUSH_URL;
#endif
}

void NvsConfigStore::begin() {
  Preferences prefs;
  if (prefs.begin(NVS_NS, true)) {
    _cfg.wifiSsid       = prefs.getString("ssid", "");
    _cfg.wifiPass       = prefs.getString("pass", "");
    _cfg.otaManifestUrl = prefs.getString("ota_url", "");
    _cfg.kumaPushUrl    = prefs.getString("kuma_push", "");
    _cfg.wifiSkip       = prefs.getBool("wifi_skip", false);
    _cfg.fsVersion      = prefs.getString("fs_version", "");
    prefs.end();
  }
  if (_cfg.fsVersion.length() == 0) {
    _cfg.fsVersion = FW_VERSION;
  }
  loadFallbacks();
}

bool NvsConfigStore::setWifi(const String& ssid, const String& pass) {
  Preferences prefs;
  if (!prefs.begin(NVS_NS, false)) return false;
  size_t ssidWritten = prefs.putString("ssid", ssid);
  size_t passWritten = prefs.putString("pass", pass);
  bool clearSkip = ssid.length() > 0;
  size_t skipWritten = clearSkip ? prefs.putBool("wifi_skip", false) : 1;
  prefs.end();
  if (ssidWritten != ssid.length() + 1 || passWritten != pass.length() + 1 ||
      skipWritten == 0) {
    return false;
  }

  _cfg.wifiSsid = ssid;
  _cfg.wifiPass = pass;
  if (clearSkip) _cfg.wifiSkip = false;
  return true;
}

bool NvsConfigStore::setWifiSkip(bool skip) {
  Preferences prefs;
  if (!prefs.begin(NVS_NS, false)) return false;
  size_t written = prefs.putBool("wifi_skip", skip);
  prefs.end();
  if (written == 0) return false;

  _cfg.wifiSkip = skip;
  return true;
}

bool NvsConfigStore::setUrls(const String& otaUrl, const String& kumaPushUrl) {
  Preferences prefs;
  if (!prefs.begin(NVS_NS, false)) return false;
  bool stored = true;
  if (otaUrl.length() > 0) {
    stored = prefs.putString("ota_url", otaUrl) == otaUrl.length() + 1 && stored;
  }
  if (kumaPushUrl.length() > 0) {
    stored = prefs.putString("kuma_push", kumaPushUrl) == kumaPushUrl.length() + 1 && stored;
  }
  prefs.end();
  if (!stored) return false;

  if (otaUrl.length() > 0) _cfg.otaManifestUrl = otaUrl;
  if (kumaPushUrl.length() > 0) _cfg.kumaPushUrl = kumaPushUrl;
  return true;
}

bool NvsConfigStore::setFsVersion(const String& version) {
  if (version.length() == 0) return false;
  Preferences prefs;
  if (!prefs.begin(NVS_NS, false)) return false;
  size_t written = prefs.putString("fs_version", version);
  prefs.end();
  if (written != version.length() + 1) return false;

  _cfg.fsVersion = version;
  return true;
}

void NvsConfigStore::requestPortalOnNextBoot(bool enable) {
  Preferences prefs;
  if (prefs.begin(NVS_NS, false)) {
    prefs.putBool("force_ap", enable);
    prefs.end();
  }
}

bool NvsConfigStore::consumePortalRequest() {
  Preferences prefs;
  bool requested = false;
  if (prefs.begin(NVS_NS, false)) {
    requested = prefs.getBool("force_ap", false);
    if (requested) {
      prefs.putBool("force_ap", false);
    }
    prefs.end();
  }
  return requested;
}

bool NvsConfigStore::clearAll() {
  Preferences prefs;
  if (!prefs.begin(NVS_NS, false)) return false;
  bool cleared = prefs.clear();
  prefs.end();
  if (!cleared) return false;

  _cfg = DeviceConfig{};
  return true;
}