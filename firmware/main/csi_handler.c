/**
 * WiFi CSI Handler — CSI callback and binary packet serialization.
 *
 * When a frame is received, the ESP32 CSI callback fires with I/Q data
 * (52 usable subcarriers for HT20, 114 for HT40). This module serializes the data into the
 * binary packet format expected by the Python backend:
 *
 *   Offset  Size  Field
 *   0       8     uint64_t timestamp_us
 *   8       6     uint8_t  tx_mac[6]
 *   14      6     uint8_t  rx_mac[6]
 *   20      1     int8_t   rssi
 *   21      1     uint8_t  floor_id
 *   22      4N    int16_t  iq_pairs[2N]  (N × I,Q; N = 52 HT20 or 114 HT40)
 *   ─────────────────────────────────────────
 *   Total:  230 (HT20) or 478 (HT40) bytes, little-endian
 *
 * The callback writes packets into a ring buffer. A separate FreeRTOS
 * task drains the buffer and publishes via MQTT, so the callback
 * never blocks on network I/O.
 *
 * Rate limiting: at most CSI_MAX_RATE_HZ packets per second are
 * accepted by the callback; excess frames are silently dropped.
 */

#include "csi_handler.h"
#include "config.h"
#include "mqtt_client_csi.h"

#include "esp_log.h"
#include "esp_now.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "esp_wifi_types.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include <string.h>

/* CSI support must be compiled into the WiFi driver. Without this option
 * the firmware builds cleanly but esp_wifi_set_csi() fails at runtime and
 * no CSI callbacks ever fire. sdkconfig.defaults sets it; this guard
 * catches a regenerated or hand-edited sdkconfig that lost it. */
#ifndef CONFIG_ESP_WIFI_CSI_ENABLED
#error "CONFIG_ESP_WIFI_CSI_ENABLED is not set. Enable 'WiFi CSI' in menuconfig (Component config -> Wi-Fi) or restore sdkconfig.defaults."
#endif

static const char *TAG = "csi_handler";

/* ── Rate limiting ────────────────────────────────────────────────── */

/** Maximum packets per second accepted from the CSI callback. */
#define CSI_MAX_RATE_HZ       120  /* headroom over the 100 Hz sender so timing jitter does not drop frames */

/** Minimum interval between accepted packets (microseconds). */
#define CSI_MIN_INTERVAL_US   (1000000 / CSI_MAX_RATE_HZ)

/** Timestamp (us) of the last accepted CSI packet. */
static int64_t s_last_accept_us = 0;

/** Cached RX MAC address (set once at init, read in callback). */
static uint8_t s_rx_mac[6] = {0};

/* ── Sender filter ────────────────────────────────────────────────── */

/**
 * The receiver measures only the sender board. It learns the sender's MAC
 * from the first ESP-NOW frame that starts with TX_FRAME_MAGIC, and drops
 * CSI from every other frame (the AP's beacons, phones, neighbours). Until
 * a sender is heard nothing is published.
 *
 * Both callbacks run in the WiFi task, so no lock is needed.
 */
static uint8_t s_tx_mac[6] = {0};
static bool s_tx_known = false;

static void espnow_rx_callback(const esp_now_recv_info_t *info,
                               const uint8_t *data, int len) {
    if (s_tx_known || len < TX_FRAME_MAGIC_LEN ||
        memcmp(data, TX_FRAME_MAGIC, TX_FRAME_MAGIC_LEN) != 0) {
        return;
    }
    memcpy(s_tx_mac, info->src_addr, 6);
    s_tx_known = true;
    ESP_LOGI(TAG, "Sender found: %02x:%02x:%02x:%02x:%02x:%02x",
             s_tx_mac[0], s_tx_mac[1], s_tx_mac[2],
             s_tx_mac[3], s_tx_mac[4], s_tx_mac[5]);
}

/* ── Ring buffer ──────────────────────────────────────────────────── */

/**
 * Simple single-producer / single-consumer ring buffer.
 *
 * Producer: csi_rx_callback (WiFi driver task)
 * Consumer: csi_publish_task (dedicated FreeRTOS task)
 *
 * head is written only by the producer; tail only by the consumer.
 * Both are read by both sides. Memory barriers ensure data visibility
 * across the dual-core ESP32-S3 (Xtensa LX7): the producer issues a
 * full fence after writing data and before advancing head; the consumer
 * issues a full fence after reading data and before advancing tail.
 */
static uint8_t s_ring[CSI_RING_BUF_SIZE][CSI_PACKET_SIZE];
static size_t  s_ring_len[CSI_RING_BUF_SIZE];  /* bytes used in each slot */
static volatile uint32_t s_ring_head = 0;  /* next write slot  */
static volatile uint32_t s_ring_tail = 0;  /* next read slot   */

/** Counters for diagnostics (logged periodically). */
static uint32_t s_packets_accepted  = 0;
static uint32_t s_packets_dropped   = 0;
static uint32_t s_packets_published = 0;

static inline uint32_t ring_next(uint32_t idx) {
    return (idx + 1) % CSI_RING_BUF_SIZE;
}

static inline bool ring_full(void) {
    return ring_next(s_ring_head) == s_ring_tail;
}

static inline bool ring_empty(void) {
    return s_ring_head == s_ring_tail;
}

/* ── Subcarrier layout ─────────────────────────────────────────────── */

/** Track whether we've already logged an unexpected CSI length. */
static bool s_len_warned = false;

/* An HT20 frame gives 64 subcarriers (128 int8 values) in the order
 * 0..31, -32..-1 (ESP-IDF Wi-Fi guide, CSI section). Only -26..-1 and
 * 1..26 carry signal; DC and the guard bands are always zero. Receivers
 * send those 52 in frequency order, -26 first, so the backend's phase fit
 * runs across a straight frequency axis.
 *
 * With both L-LTF and HT-LTF enabled, an HT20 frame arrives as 256 values:
 * the L-LTF's 64 subcarriers, then the HT-LTF's 64 (seen on the XIAO
 * ESP32-S3, 2026-12-22). The HT-LTF half is used: with ltf_merge_en it is
 * the average of both. A legacy frame has only the L-LTF (128 values). An
 * HT40 frame (other lengths, 228 or more) keeps the 114-subcarrier layout. */
#define CSI_HT20_RAW_LEN  128
#define CSI_HT20_LLTF_HTLTF_LEN 256

/** Source index (complex) in the raw HT20 buffer for output subcarrier k. */
static inline int ht20_source_index(int k) {
    /* k = 0..25 -> subcarriers -26..-1 (raw 38..63);
     * k = 26..51 -> subcarriers 1..26 (raw 1..26). */
    return (k < 26) ? (38 + k) : (k - 25);
}

/* ── Packet serialization ──────────────────────────────────────────── */

/**
 * Serialize CSI data into a binary packet of 22 + 4N bytes (N = 52 or 114).
 * Layout matches backend/collector/csi_packet.py exactly.
 *
 * @return packet length in bytes, or 0 if this CSI length is not supported.
 */
static size_t serialize_csi_packet(
    uint8_t *buf,
    uint64_t timestamp_us,
    const uint8_t *tx_mac,
    const uint8_t *rx_mac,
    int8_t rssi,
    uint8_t floor_id,
    const int8_t *iq_data,
    int iq_len
) {
    int n;
    if (iq_len == CSI_HT20_LLTF_HTLTF_LEN) {
        iq_data += CSI_HT20_RAW_LEN;  /* skip the L-LTF half */
        n = CSI_HT20_SUBCARRIERS;
    } else if (iq_len == CSI_HT20_RAW_LEN) {
        n = CSI_HT20_SUBCARRIERS;
    } else if (iq_len >= CSI_NUM_SUBCARRIERS * 2) {
        n = CSI_NUM_SUBCARRIERS;
    } else {
        return 0;
    }

    /* All fields are little-endian (ESP32 and ESP32-S3 are LE natively). */
    memcpy(buf, &timestamp_us, 8);
    memcpy(buf + 8, tx_mac, 6);
    memcpy(buf + 14, rx_mac, 6);
    buf[20] = (uint8_t)rssi;
    buf[21] = floor_id;

    /* int8 I/Q from the driver, int16 on the wire. */
    int16_t *out = (int16_t *)(buf + CSI_HEADER_SIZE);
    for (int k = 0; k < n; k++) {
        int src = (n == CSI_HT20_SUBCARRIERS) ? ht20_source_index(k) : k;
        int16_t i_val = iq_data[2 * src];
        int16_t q_val = iq_data[2 * src + 1];
        memcpy(&out[2 * k], &i_val, 2);
        memcpy(&out[2 * k + 1], &q_val, 2);
    }
    return CSI_HEADER_SIZE + (size_t)n * 4;
}

/* ── CSI receive callback ──────────────────────────────────────────── */

static void csi_rx_callback(void *ctx, wifi_csi_info_t *info) {
    if (!info || !info->buf) {
        return;
    }
    if (!s_tx_known || memcmp(info->mac, s_tx_mac, 6) != 0) {
        return;  /* Not the sender board. */
    }

    /* ── Rate limiting ── */
    int64_t now_us = esp_timer_get_time();
    if ((now_us - s_last_accept_us) < CSI_MIN_INTERVAL_US) {
        return;  /* Too soon — drop this frame. */
    }
    s_last_accept_us = now_us;

    /* ── Ring buffer write ── */
    if (ring_full()) {
        s_packets_dropped++;
        return;  /* Buffer full — drop oldest-unwritten packet. */
    }

    uint8_t *slot = s_ring[s_ring_head];

    size_t len = serialize_csi_packet(
        slot,
        (uint64_t)now_us,
        info->mac,
        s_rx_mac,  /* cached at init — no lock acquisition in callback */
        info->rx_ctrl.rssi,
        (uint8_t)FLOOR_ID,
        info->buf,
        info->len
    );
    if (len == 0) {
        if (!s_len_warned) {
            ESP_LOGW(TAG, "Dropping CSI with unexpected length %d "
                     "(expected 128 or 256 for HT20, >= 228 for HT40)", info->len);
            s_len_warned = true;
        }
        return;
    }
    s_ring_len[s_ring_head] = len;

    /* Full memory barrier: ensure all data writes to slot are visible
     * to the consumer core before we advance the head index. */
    __sync_synchronize();

    /* Publish head advance (atomic 32-bit write). */
    s_ring_head = ring_next(s_ring_head);
    s_packets_accepted++;
}

/* ── Publish task ──────────────────────────────────────────────────── */

/**
 * FreeRTOS task that drains the ring buffer and publishes packets
 * via MQTT. Runs on core 0 to avoid contending with WiFi on core 1.
 */
static void csi_publish_task(void *arg) {
    TickType_t last_stats_tick = xTaskGetTickCount();

    while (1) {
        if (ring_empty()) {
            /* Yield briefly — avoids busy-spin while keeping latency low. */
            vTaskDelay(1);
            continue;
        }

        /* Memory barrier: ensure we see the complete data written by the
         * producer before we read from the slot. */
        __sync_synchronize();

        const uint8_t *slot = s_ring[s_ring_tail];
        mqtt_client_publish_csi(slot, s_ring_len[s_ring_tail]);
        s_packets_published++;

        /* Full memory barrier before advancing tail, so the producer
         * does not overwrite this slot before we finish reading. */
        __sync_synchronize();

        /* Advance tail (atomic 32-bit write). */
        s_ring_tail = ring_next(s_ring_tail);

        /* Log stats every ~10 seconds. */
        TickType_t now_tick = xTaskGetTickCount();
        if ((now_tick - last_stats_tick) >= pdMS_TO_TICKS(10000)) {
            ESP_LOGI(TAG, "CSI stats: accepted=%lu published=%lu dropped=%lu ring_depth=%lu",
                     (unsigned long)s_packets_accepted,
                     (unsigned long)s_packets_published,
                     (unsigned long)s_packets_dropped,
                     (unsigned long)((s_ring_head - s_ring_tail + CSI_RING_BUF_SIZE) % CSI_RING_BUF_SIZE));
            last_stats_tick = now_tick;
        }
    }
}

/* ── Public API ────────────────────────────────────────────────────── */

esp_err_t csi_handler_init(void) {
    /* Cache the RX MAC address once — avoids calling esp_wifi_get_mac()
     * (which acquires the WiFi internal lock) at 100Hz in the callback. */
    esp_wifi_get_mac(WIFI_IF_STA, s_rx_mac);

    wifi_csi_config_t csi_config = {
        .lltf_en           = true,   /* L-LTF (legacy long training field) */
        .htltf_en          = true,   /* HT-LTF for HT40 subcarriers */
        .stbc_htltf2_en    = true,   /* STBC HT-LTF2 */
        .ltf_merge_en      = true,   /* Merge multiple LTF */
        .channel_filter_en = false,  /* Raw CSI, no hardware filtering */
        .manu_scale        = false,  /* No manual scaling */
        .shift             = false,  /* No bit shift */
    };

    /* ESP-NOW only to hear the sender's frames and learn its MAC. */
    ESP_ERROR_CHECK(esp_now_init());
    ESP_ERROR_CHECK(esp_now_register_recv_cb(espnow_rx_callback));

    /* Promiscuous mode on the AP's channel, as in Espressif's esp-csi
     * receiver, so CSI is reported for frames not addressed to this board.
     * The station stays connected. */
    ESP_ERROR_CHECK(esp_wifi_set_promiscuous(true));

    ESP_ERROR_CHECK(esp_wifi_set_csi_config(&csi_config));
    ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(csi_rx_callback, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_csi(true));

    /* Start the publish task on core 0 (WiFi runs on core 1). */
    BaseType_t ret = xTaskCreatePinnedToCore(
        csi_publish_task, "csi_pub", 4096, NULL, 5, NULL, 0);
    if (ret != pdPASS) {
        ESP_LOGE(TAG, "Failed to create CSI publish task");
        return ESP_FAIL;
    }

    ESP_LOGI(TAG, "CSI handler initialized (%d subcarriers for HT20, %d for HT40, "
             "floor %d, rate limit %d Hz, ring buf %d slots)",
             CSI_HT20_SUBCARRIERS, CSI_NUM_SUBCARRIERS, FLOOR_ID,
             CSI_MAX_RATE_HZ, CSI_RING_BUF_SIZE);
    return ESP_OK;
}
