#include "board_config.h"

#include "esp_log.h"
#include "nvs.h"
#include "sdkconfig.h"

#include <stdio.h>
#include <string.h>

static const char *TAG = "board_cfg";
static const char *NS = "csi_cfg";

board_config_t g_cfg;

typedef struct {
    const char *key;
    char *str; size_t len;   /* string setting */
    int *num;                /* or int setting */
    const char *def_str;
    int def_num;
} setting_t;

static setting_t s_settings[] = {
    { "ssid",   g_cfg.wifi_ssid,  sizeof(g_cfg.wifi_ssid),  NULL, CONFIG_CSI_WIFI_SSID, 0 },
    { "pass",   g_cfg.wifi_pass,  sizeof(g_cfg.wifi_pass),  NULL, CONFIG_CSI_WIFI_PASSWORD, 0 },
    { "bssid",  g_cfg.wifi_bssid, sizeof(g_cfg.wifi_bssid), NULL, CONFIG_CSI_WIFI_BSSID, 0 },
    { "chan",   NULL, 0, &g_cfg.wifi_channel, NULL, CONFIG_CSI_WIFI_CHANNEL },
    { "floor",  NULL, 0, &g_cfg.floor_id,     NULL, CONFIG_CSI_FLOOR_ID },
    { "board",  g_cfg.board_id,   sizeof(g_cfg.board_id),   NULL, CONFIG_CSI_BOARD_ID, 0 },
    { "mq_ip",  g_cfg.mqtt_ip,    sizeof(g_cfg.mqtt_ip),    NULL, CONFIG_CSI_MQTT_BROKER_IP, 0 },
    { "mq_port",NULL, 0, &g_cfg.mqtt_port,    NULL, CONFIG_CSI_MQTT_BROKER_PORT },
    { "mq_user",g_cfg.mqtt_user,  sizeof(g_cfg.mqtt_user),  NULL, CONFIG_CSI_MQTT_USERNAME, 0 },
    { "mq_pass",g_cfg.mqtt_pass,  sizeof(g_cfg.mqtt_pass),  NULL, CONFIG_CSI_MQTT_PASSWORD, 0 },
    { "ota",    g_cfg.ota_url,    sizeof(g_cfg.ota_url),    NULL, CONFIG_CSI_OTA_URL, 0 },
};
#define N_SETTINGS (sizeof(s_settings) / sizeof(s_settings[0]))

static void use_defaults(void) {
    for (size_t i = 0; i < N_SETTINGS; i++) {
        setting_t *s = &s_settings[i];
        if (s->str) snprintf(s->str, s->len, "%s", s->def_str);
        else *s->num = s->def_num;
    }
}

esp_err_t board_config_load(void) {
    use_defaults();
    nvs_handle_t h;
#ifdef CONFIG_CSI_PROVISION
    /* USB-flashed image: its compiled settings are the truth; save them. */
    esp_err_t err = nvs_open(NS, NVS_READWRITE, &h);
    if (err != ESP_OK) return err;
    for (size_t i = 0; i < N_SETTINGS; i++) {
        setting_t *s = &s_settings[i];
        err = s->str ? nvs_set_str(h, s->key, s->str) : nvs_set_i32(h, s->key, *s->num);
        if (err != ESP_OK) { nvs_close(h); return err; }
    }
    err = nvs_commit(h);
    nvs_close(h);
    ESP_LOGI(TAG, "Board settings saved for %s", g_cfg.board_id);
    return err;
#else
    /* OTA image: no settings compiled in; read the saved ones. */
    esp_err_t err = nvs_open(NS, NVS_READONLY, &h);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "No saved board settings (%s): flash this board over USB first",
                 esp_err_to_name(err));
        return err;
    }
    for (size_t i = 0; i < N_SETTINGS; i++) {
        setting_t *s = &s_settings[i];
        size_t len = s->len;
        int32_t v;
        err = s->str ? nvs_get_str(h, s->key, s->str, &len) : nvs_get_i32(h, s->key, &v);
        if (err != ESP_OK) {
            ESP_LOGE(TAG, "Saved setting %s missing (%s)", s->key, esp_err_to_name(err));
            nvs_close(h);
            return err;
        }
        if (!s->str) *s->num = v;
    }
    nvs_close(h);
    ESP_LOGI(TAG, "Board settings loaded for %s", g_cfg.board_id);
    return ESP_OK;
#endif
}
