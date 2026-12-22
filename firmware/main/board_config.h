/**
 * Per-board settings kept in NVS, so one firmware image fits every board of
 * a role and over-the-air updates carry no WiFi or broker secrets.
 *
 * A USB-flashed image is built with CONFIG_CSI_PROVISION=y and the board's
 * settings compiled in: at boot it writes them to NVS and uses them. An OTA
 * image is built with CONFIG_CSI_PROVISION=n and reads them back from NVS.
 */
#pragma once

#include "esp_err.h"

typedef struct {
    char wifi_ssid[33];
    char wifi_pass[65];
    char wifi_bssid[18];   /* "" = pick the AP by channel */
    int  wifi_channel;
    int  floor_id;         /* 0-based */
    char board_id[32];
    char mqtt_ip[40];
    int  mqtt_port;
    char mqtt_user[32];
    char mqtt_pass[65];
    char ota_url[96];      /* "" = no OTA, else e.g. http://hub:8770/firmware */
} board_config_t;

extern board_config_t g_cfg;

/** Call after nvs_flash_init(), before anything reads g_cfg. */
esp_err_t board_config_load(void);
