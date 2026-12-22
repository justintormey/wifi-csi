/**
 * Over-the-air updates from the hub.
 *
 * Every OTA_CHECK_INTERVAL_S the board fetches
 *   <ota_url>/manifest.json?board=<id>&mac=<mac>&version=<running>
 * which lists one image per role and chip:
 *   {"rx-esp32s3": {"version": "0.15.0", "file": "rx-esp32s3.bin"}, ...}
 * If the listed version differs from the running one, it downloads the image
 * into the other app slot and reboots into it. The new image is on trial:
 * once it joins WiFi it marks itself good; if it crashes or never joins, the
 * WiFi watchdog restarts the board and the bootloader goes back to the old
 * image. A version that failed that way is not tried again.
 */
#include "ota_update.h"

#include "board_config.h"
#include "config.h"

#include "cJSON.h"
#include "esp_app_desc.h"
#include "esp_http_client.h"
#include "esp_https_ota.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#include <stdio.h>
#include <string.h>

static const char *TAG = "ota";

#define OTA_FIRST_CHECK_S     20
#define OTA_CHECK_INTERVAL_S  180
#define MANIFEST_MAX          2048

#if BOARD_ROLE_TX
#define OTA_ROLE "tx"
#else
#define OTA_ROLE "rx"
#endif
#define OTA_KEY OTA_ROLE "-" CONFIG_IDF_TARGET

void ota_update_mark_valid(void) {
    esp_ota_img_states_t st;
    const esp_partition_t *running = esp_ota_get_running_partition();
    if (esp_ota_get_state_partition(running, &st) == ESP_OK &&
        st == ESP_OTA_IMG_PENDING_VERIFY) {
        esp_ota_mark_app_valid_cancel_rollback();
        ESP_LOGI(TAG, "New firmware %s joined WiFi: keeping it",
                 esp_app_get_description()->version);
    }
}

/* Version of an image that was tried and rolled back, or "". */
static void failed_version(char *out, size_t len) {
    out[0] = '\0';
    const esp_partition_t *bad = esp_ota_get_last_invalid_partition();
    esp_app_desc_t desc;
    if (bad && esp_ota_get_partition_description(bad, &desc) == ESP_OK) {
        snprintf(out, len, "%s", desc.version);
    }
}

static esp_err_t fetch_manifest(char *buf, size_t cap) {
    uint8_t mac[6];
    esp_wifi_get_mac(WIFI_IF_STA, mac);
    char url[320];
    snprintf(url, sizeof(url),
             "%s/manifest.json?board=%s&mac=%02x:%02x:%02x:%02x:%02x:%02x&key=%s&version=%s",
             g_cfg.ota_url, g_cfg.board_id,
             mac[0], mac[1], mac[2], mac[3], mac[4], mac[5],
             OTA_KEY, esp_app_get_description()->version);

    esp_http_client_config_t cfg = { .url = url, .timeout_ms = 5000 };
    esp_http_client_handle_t c = esp_http_client_init(&cfg);
    if (!c) return ESP_FAIL;
    esp_err_t err = esp_http_client_open(c, 0);
    int total = 0;
    if (err == ESP_OK) {
        esp_http_client_fetch_headers(c);
        int status = esp_http_client_get_status_code(c);
        if (status != 200) {
            err = ESP_FAIL;
            ESP_LOGW(TAG, "Manifest: HTTP %d", status);
        } else {
            int n;
            while ((n = esp_http_client_read(c, buf + total, cap - 1 - total)) > 0) {
                total += n;
                if (total >= (int)cap - 1) break;
            }
        }
    }
    buf[total] = '\0';
    esp_http_client_close(c);
    esp_http_client_cleanup(c);
    return err;
}

static void install(const char *url, const char *want) {
    ESP_LOGW(TAG, "Updating %s -> %s from %s",
             esp_app_get_description()->version, want, url);
    esp_http_client_config_t http = { .url = url, .timeout_ms = 15000, .keep_alive_enable = true };
    esp_https_ota_config_t cfg = { .http_config = &http };
    esp_https_ota_handle_t h = NULL;
    if (esp_https_ota_begin(&cfg, &h) != ESP_OK) {
        ESP_LOGE(TAG, "Could not start the download");
        return;
    }
    esp_app_desc_t desc;
    if (esp_https_ota_get_img_desc(h, &desc) != ESP_OK || strcmp(desc.version, want) != 0) {
        ESP_LOGE(TAG, "Image says version %s, manifest says %s: not installing",
                 desc.version, want);
        esp_https_ota_abort(h);
        return;
    }
    esp_err_t err;
    while ((err = esp_https_ota_perform(h)) == ESP_ERR_HTTPS_OTA_IN_PROGRESS) {
    }
    if (err != ESP_OK || !esp_https_ota_is_complete_data_received(h)) {
        ESP_LOGE(TAG, "Download failed (%s)", esp_err_to_name(err));
        esp_https_ota_abort(h);
        return;
    }
    if ((err = esp_https_ota_finish(h)) != ESP_OK) {
        ESP_LOGE(TAG, "Image rejected (%s)", esp_err_to_name(err));
        return;
    }
    ESP_LOGW(TAG, "Installed %s, restarting", want);
    vTaskDelay(pdMS_TO_TICKS(500));
    esp_restart();
}

static void check_once(void) {
    static char buf[MANIFEST_MAX];
    if (fetch_manifest(buf, sizeof(buf)) != ESP_OK) return;

    cJSON *root = cJSON_Parse(buf);
    cJSON *entry = root ? cJSON_GetObjectItem(root, OTA_KEY) : NULL;
    const char *ver = cJSON_GetStringValue(cJSON_GetObjectItem(entry, "version"));
    const char *file = cJSON_GetStringValue(cJSON_GetObjectItem(entry, "file"));
    if (ver && file) {
        char bad[32];
        failed_version(bad, sizeof(bad));
        if (strcmp(ver, esp_app_get_description()->version) == 0) {
            /* up to date */
        } else if (strcmp(ver, bad) == 0) {
            ESP_LOGW(TAG, "Firmware %s failed here before: not trying it again", ver);
        } else if (strchr(file, '/') || strstr(file, "..")) {
            ESP_LOGE(TAG, "Bad file name in manifest");
        } else {
            char url[320];
            snprintf(url, sizeof(url), "%s/%s", g_cfg.ota_url, file);
            char want[32];
            snprintf(want, sizeof(want), "%s", ver);
            cJSON_Delete(root);
            install(url, want);
            return;
        }
    }
    cJSON_Delete(root);
}

static void ota_task(void *arg) {
    vTaskDelay(pdMS_TO_TICKS(OTA_FIRST_CHECK_S * 1000));
    while (1) {
        check_once();
        vTaskDelay(pdMS_TO_TICKS(OTA_CHECK_INTERVAL_S * 1000));
    }
}

void ota_update_start(void) {
    if (g_cfg.ota_url[0] == '\0') {
        ESP_LOGI(TAG, "No update URL set: over-the-air updates off");
        return;
    }
    ESP_LOGI(TAG, "Checking %s for %s updates every %d s",
             g_cfg.ota_url, OTA_KEY, OTA_CHECK_INTERVAL_S);
    xTaskCreatePinnedToCore(ota_task, "ota", 8192, NULL, 2, NULL, 0);
}
