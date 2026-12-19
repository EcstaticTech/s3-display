#pragma once

#if defined(PROFILE_HOMELAB) && !defined(PROFILE_PORTABLE)
#if __has_include("secrets.h")
#include "secrets.h"
#endif
#endif

#ifndef WIFI_SSID
#define WIFI_SSID ""
#endif

#ifndef WIFI_PASS
#define WIFI_PASS ""
#endif

#ifndef WIFI_PASSWORD
#define WIFI_PASSWORD WIFI_PASS
#endif

#ifndef KUMA_BASE_URL
#define KUMA_BASE_URL ""
#endif

#ifndef KUMA_SLUG
#define KUMA_SLUG ""
#endif

#ifndef FW_PROFILE_NAME
#if defined(PROFILE_PORTABLE)
#define FW_PROFILE_NAME "portable"
#else
#define FW_PROFILE_NAME "homelab"
#endif
#endif

#if defined(PROFILE_PORTABLE)
#ifndef DEFAULT_PORTABLE_OTA_URL
#define DEFAULT_PORTABLE_OTA_URL "https://github.com/EcstaticTech/s3-display/releases/latest/download/ota-manifest.json"
#endif
#endif
