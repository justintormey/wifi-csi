/**
 * WiFi CSI Firmware — Main entry point.
 *
 * Initializes NVS, WiFi (STA mode), and dispatches to TX or RX mode
 * based on compile-time configuration (Kconfig / sdkconfig).
 *
 * TX mode: Broadcasts ESP-NOW frames at the configured rate (default 100Hz).
 * RX mode: Registers CSI callback, serializes I/Q data, publishes via MQTT.
 */

#include "config.h"
#include "board_config.h"
#include "csi_handler.h"
#include "ota_update.h"
#include "mqtt_client_csi.h"
#include "status_led.h"

#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "esp_app_desc.h"
#include "esp_now.h"
#include "nvs_flash.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

static const char *TAG = "csi_main";

/* Event group for WiFi connection status. */
static EventGroupHandle_t s_wifi_event_group;
#define WIFI_CONNECTED_BIT BIT0

/* Timestamp (microseconds) when WiFi last disconnected. 0 = connected.
 * Starts at boot time, so a board that never connects also restarts (and a
 * new firmware image on trial that never connects gets rolled back). */
static int64_t s_disconnect_time_us = 0;

/* ── WiFi event handler ────────────────────────────────────────────── */

static void wifi_event_handler(void *arg, esp_event_base_t base,
                               int32_t id, void *data) {
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        ESP_LOGW(TAG, "WiFi disconnected, reconnecting...");
        status_led_set(LED_STATE_ERROR);
        if (s_disconnect_time_us == 0) {
            s_disconnect_time_us = esp_timer_get_time();
        }
        esp_wifi_connect();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *event = (ip_event_got_ip_t *)data;
        ESP_LOGI(TAG, "Got IP: " IPSTR, IP2STR(&event->ip_info.ip));
        s_disconnect_time_us = 0;
        ota_update_mark_valid();
        status_led_set(LED_STATE_CONNECTED);
        xEventGroupSetBits(s_wifi_event_group, WIFI_CONNECTED_BIT);
    }
}

/* ── WiFi initialization (STA mode) ───────────────────────────────── */

static void wifi_init_sta(void) {
    s_wifi_event_group = xEventGroupCreate();

    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();

    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));

    ESP_ERROR_CHECK(esp_event_handler_instance_register(
        WIFI_EVENT, ESP_EVENT_ANY_ID, &wifi_event_handler, NULL, NULL));
    ESP_ERROR_CHECK(esp_event_handler_instance_register(
        IP_EVENT, IP_EVENT_STA_GOT_IP, &wifi_event_handler, NULL, NULL));

    wifi_config_t wifi_config = {
        .sta = {
            .threshold.authmode = WIFI_AUTH_WPA2_PSK,
            .channel = WIFI_CHANNEL,
        },
    };
    /* Copy SSID and password (strncpy for safety). */
    strncpy((char *)wifi_config.sta.ssid, WIFI_SSID, sizeof(wifi_config.sta.ssid));
    strncpy((char *)wifi_config.sta.password, WIFI_PASSWORD, sizeof(wifi_config.sta.password));

    /* All boards on a floor must share one AP, or the sender's ESP-NOW
     * frames go out on a channel the receivers are not on. A mesh router has
     * the same SSID on several nodes and channels (seen 2026-12-21: f1-rx-c
     * joined the channel 6 node while the sender was on channel 1), and eero
     * moves nodes between channels on its own.
     *
     * Best: pin the floor's node by BSSID; the boards follow it to any
     * channel. Otherwise: scan only this floor's channel and take the
     * strongest AP there. Either way, if the AP is missing the board never
     * connects and the WiFi watchdog keeps restarting it. */
    uint8_t bssid[6];
    bool pin_bssid = sscanf(WIFI_BSSID, "%hhx:%hhx:%hhx:%hhx:%hhx:%hhx",
                            &bssid[0], &bssid[1], &bssid[2],
                            &bssid[3], &bssid[4], &bssid[5]) == 6;
    wifi_config.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;
    wifi_config.sta.sort_method = WIFI_CONNECT_AP_BY_SIGNAL;

    /* ESP-IDF saves the country setting in flash, and neither an update nor a
     * USB flash clears it. Set the channels on every boot in both cases, or a
     * board once limited to one channel can never follow its AP to another. */
    wifi_country_t country = {
        .cc     = "US",
        .schan  = pin_bssid ? 1 : WIFI_CHANNEL,
        .nchan  = pin_bssid ? 11 : 1,
        .policy = WIFI_COUNTRY_POLICY_MANUAL,
    };

    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_country(&country));
    if (pin_bssid) {
        memcpy(wifi_config.sta.bssid, bssid, 6);
        wifi_config.sta.bssid_set = true;
        wifi_config.sta.channel = 0;  /* any channel */
        ESP_LOGI(TAG, "Joining only AP %s", WIFI_BSSID);
    } else {
        ESP_LOGI(TAG, "Joining the strongest AP on channel %d", WIFI_CHANNEL);
    }
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wifi_config));

    /* Enable HT40 for 114 subcarriers. */
    ESP_ERROR_CHECK(esp_wifi_set_bandwidth(WIFI_IF_STA, WIFI_BW_HT40));

    ESP_ERROR_CHECK(esp_wifi_start());

    /* No modem sleep: a sleeping receiver misses most of the 100 Hz frames,
     * and the sender's timing gets bursty. */
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));

    ESP_LOGI(TAG, "WiFi STA init complete, connecting to %s (ch %d)...",
             WIFI_SSID, WIFI_CHANNEL);

    /* Block until connected. */
    xEventGroupWaitBits(s_wifi_event_group, WIFI_CONNECTED_BIT,
                        pdFALSE, pdTRUE, portMAX_DELAY);
    ESP_LOGI(TAG, "WiFi connected");
}

/* ── TX mode: ESP-NOW broadcast sender (esp_timer-based) ───────────── */

#if BOARD_ROLE_TX

/*
 * Why ESP-NOW and not UDP: a UDP packet from one station to another goes
 * through the access point, so receivers would measure the AP's signal, not
 * this board's, and broadcasts are resent by the AP at a legacy rate with no
 * HT training field. An ESP-NOW broadcast goes straight over the air from
 * this board at an HT rate on the AP's channel, which is what Espressif's own
 * esp-csi sender does. Receivers stay connected to the AP for MQTT.
 */

/** TX rate logging interval in seconds. */
#define TX_LOG_INTERVAL_S  10

static const uint8_t s_broadcast[ESP_NOW_ETH_ALEN] =
    {0xff, 0xff, 0xff, 0xff, 0xff, 0xff};

typedef struct __attribute__((packed)) {
    char     magic[TX_FRAME_MAGIC_LEN];
    uint32_t seq;
} tx_frame_t;

static uint32_t s_tx_seq = 0;
static volatile uint32_t s_tx_count = 0;       /* Frames queued since last log. */
static volatile uint32_t s_tx_errors = 0;      /* Send errors since last log. */

/**
 * esp_timer callback: fires every TX_INTERVAL_US (10,000 us for 100 Hz).
 * Runs in the esp_timer task, so esp_now_send() is safe here.
 */
static void tx_timer_callback(void *arg) {
    tx_frame_t frame = { .seq = ++s_tx_seq };
    memcpy(frame.magic, TX_FRAME_MAGIC, TX_FRAME_MAGIC_LEN);
    if (esp_now_send(s_broadcast, (const uint8_t *)&frame, sizeof(frame)) == ESP_OK) {
        s_tx_count++;
    } else {
        s_tx_errors++;
    }
}

/**
 * Rate-logging task: prints actual TX rate every TX_LOG_INTERVAL_S seconds.
 */
static void tx_rate_log_task(void *arg) {
    while (1) {
        vTaskDelay(pdMS_TO_TICKS(TX_LOG_INTERVAL_S * 1000));
        uint32_t sent = s_tx_count;
        uint32_t errs = s_tx_errors;
        s_tx_count = 0;
        s_tx_errors = 0;
        float rate = (float)sent / TX_LOG_INTERVAL_S;
        ESP_LOGI(TAG, "TX rate: %.1f pps (sent=%"PRIu32" errors=%"PRIu32" seq=%"PRIu32")",
                 rate, sent, errs, s_tx_seq);
    }
}

/**
 * Initialize TX mode: ESP-NOW broadcast peer at an HT rate, start the timer
 * and the rate logger.
 */
static void tx_start(void) {
    ESP_ERROR_CHECK(esp_now_init());

    esp_now_peer_info_t peer = {
        .channel = 0,            /* 0 = the channel the STA is on now */
        .ifidx   = WIFI_IF_STA,
        .encrypt = false,
    };
    memcpy(peer.peer_addr, s_broadcast, ESP_NOW_ETH_ALEN);
    ESP_ERROR_CHECK(esp_now_add_peer(&peer));

    /* An HT (802.11n) frame carries the HT-LTF that gives receivers the full
     * set of subcarriers; the default ESP-NOW rate is 1 Mbps 802.11b, which
     * gives no usable CSI. HT40 only works if the AP's channel is 40 MHz
     * wide; otherwise fall back to HT20. */
    esp_now_rate_config_t rate = {
        .phymode = WIFI_PHY_MODE_HT40,
        .rate    = WIFI_PHY_RATE_MCS0_LGI,
    };
    esp_err_t err = esp_now_set_peer_rate_config(s_broadcast, &rate);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "HT40 rate refused (%s), using HT20", esp_err_to_name(err));
        rate.phymode = WIFI_PHY_MODE_HT20;
        ESP_ERROR_CHECK(esp_now_set_peer_rate_config(s_broadcast, &rate));
    }

    const esp_timer_create_args_t timer_args = {
        .callback = tx_timer_callback,
        .name = "tx_timer",
    };
    esp_timer_handle_t tx_timer;
    ESP_ERROR_CHECK(esp_timer_create(&timer_args, &tx_timer));
    ESP_ERROR_CHECK(esp_timer_start_periodic(tx_timer, TX_INTERVAL_US));

    ESP_LOGI(TAG, "TX started: ESP-NOW broadcast, %d Hz, %s MCS0",
             TX_RATE_HZ, rate.phymode == WIFI_PHY_MODE_HT40 ? "HT40" : "HT20");

    /* Start rate-logging task on core 0 (low priority). */
    xTaskCreatePinnedToCore(tx_rate_log_task, "tx_log", 2048, NULL, 2, NULL, 0);
}

#endif /* BOARD_ROLE_TX */

/* ── WiFi watchdog task ────────────────────────────────────────────── */

/**
 * Monitors WiFi connection health. If disconnected for longer than
 * WIFI_WATCHDOG_TIMEOUT_S, restarts the board to recover from
 * persistent connection failures.
 */
static void wifi_watchdog_task(void *arg) {
    const int64_t timeout_us = (int64_t)WIFI_WATCHDOG_TIMEOUT_S * 1000000LL;

    while (1) {
        vTaskDelay(pdMS_TO_TICKS(5000));  /* Check every 5s. */

        int64_t disc = s_disconnect_time_us;
        if (disc != 0) {
            int64_t elapsed = esp_timer_get_time() - disc;
            if (elapsed > timeout_us) {
                ESP_LOGE(TAG, "WiFi disconnected for %lld s (limit %d s) — restarting",
                         elapsed / 1000000LL, WIFI_WATCHDOG_TIMEOUT_S);
                esp_restart();
            }
        }
    }
}

/* ── App main ──────────────────────────────────────────────────────── */

void app_main(void) {
    ESP_LOGI(TAG, "WiFi CSI Firmware %s", esp_app_get_description()->version);

    /* Initialize status LED (starts in CONNECTING pattern). */
    status_led_init();

    /* Initialize NVS (required for WiFi). */
    esp_err_t ret = nvs_flash_init();
    if (ret == ESP_ERR_NVS_NO_FREE_PAGES || ret == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        ret = nvs_flash_init();
    }
    ESP_ERROR_CHECK(ret);

    /* WiFi, floor, broker and board id: compiled in or saved in NVS. */
    if (board_config_load() != ESP_OK) {
        status_led_set(LED_STATE_ERROR);
        vTaskDelay(pdMS_TO_TICKS(10000));
        esp_restart();  /* an OTA image with no saved settings rolls back */
    }
    ESP_LOGI(TAG, "Board: %s | Role: %s | Floor: %d | Channel: %d",
             BOARD_ID,
             BOARD_ROLE_TX ? "TX" : "RX",
             FLOOR_ID,
             WIFI_CHANNEL);

    /* Start the WiFi watchdog before connecting: if the first connection
     * never comes, the board restarts. */
    s_disconnect_time_us = esp_timer_get_time() + 1;
    xTaskCreatePinnedToCore(wifi_watchdog_task, "wifi_wd", 2048, NULL, 3, NULL, 0);

    /* Connect to house WiFi. */
    wifi_init_sta();

    /* Log MAC address for sensor registration. */
    uint8_t mac[6];
    esp_wifi_get_mac(WIFI_IF_STA, mac);
    ESP_LOGI(TAG, "MAC address: %02x:%02x:%02x:%02x:%02x:%02x",
             mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);

    /* Check the hub for new firmware from now on. */
    ota_update_start();

#if BOARD_ROLE_TX
    /* TX mode: start esp_timer-driven ESP-NOW sender. */
    ESP_LOGI(TAG, "Starting TX mode (%d Hz)", TX_RATE_HZ);
    tx_start();
#else
    /* RX mode: initialize MQTT, then start CSI collection. */
    ESP_LOGI(TAG, "Starting RX mode (CSI → MQTT)");
    ESP_ERROR_CHECK(mqtt_client_init());
    ESP_ERROR_CHECK(csi_handler_init());
#endif

    ESP_LOGI(TAG, "Initialization complete");
}
