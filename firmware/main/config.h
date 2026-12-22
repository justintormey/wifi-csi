/**
 * WiFi CSI Firmware — Compile-time Configuration
 *
 * All values are pulled from Kconfig (menuconfig / sdkconfig.defaults).
 * Override per board by running `idf.py menuconfig` or editing sdkconfig.
 */

#pragma once

#include "sdkconfig.h"

/* ── Board Role ─────────────────────────────────────────────────────── */

#ifdef CONFIG_CSI_BOARD_ROLE_TX
#define BOARD_ROLE_TX  1
#define BOARD_ROLE_RX  0
#else
#define BOARD_ROLE_TX  0
#define BOARD_ROLE_RX  1
#endif

/* ── WiFi ───────────────────────────────────────────────────────────── */

#define WIFI_SSID          CONFIG_CSI_WIFI_SSID
#define WIFI_PASSWORD      CONFIG_CSI_WIFI_PASSWORD
#define WIFI_CHANNEL       CONFIG_CSI_WIFI_CHANNEL
#define WIFI_BSSID         CONFIG_CSI_WIFI_BSSID   /* "" = pick by channel */

/* ── Floor ──────────────────────────────────────────────────────────── */

#define FLOOR_ID           CONFIG_CSI_FLOOR_ID

/* ── MQTT ───────────────────────────────────────────────────────────── */

#define MQTT_BROKER_IP     CONFIG_CSI_MQTT_BROKER_IP
#define MQTT_BROKER_PORT   CONFIG_CSI_MQTT_BROKER_PORT
#define MQTT_USERNAME      CONFIG_CSI_MQTT_USERNAME
#define MQTT_PASSWORD      CONFIG_CSI_MQTT_PASSWORD

/* ── TX Mode ────────────────────────────────────────────────────────── */

#define TX_RATE_HZ         CONFIG_CSI_TX_RATE_HZ
#define TX_INTERVAL_US     (1000000 / TX_RATE_HZ)

/** First bytes of every sender frame, so receivers know which ESP-NOW
 *  sender to measure (they learn its MAC from the first frame they hear). */
#define TX_FRAME_MAGIC     "WCSI"
#define TX_FRAME_MAGIC_LEN 4

/* ── Board Identity ─────────────────────────────────────────────────── */

#define BOARD_ID           CONFIG_CSI_BOARD_ID

/* ── Status LED ─────────────────────────────────────────────────────── */

#define STATUS_LED_GPIO    CONFIG_CSI_STATUS_LED_GPIO   /* -1 = no LED */
#ifdef CONFIG_CSI_STATUS_LED_ACTIVE_LOW
#define STATUS_LED_ON_LEVEL  0
#else
#define STATUS_LED_ON_LEVEL  1
#endif

/* ── WiFi Watchdog ─────────────────────────────────────────────────── */

/** Restart the board if WiFi stays disconnected longer than this (seconds). */
#define WIFI_WATCHDOG_TIMEOUT_S  CONFIG_CSI_WIFI_WATCHDOG_TIMEOUT_S

/* ── CSI Constants ──────────────────────────────────────────────────── */

/** HT40 mode provides 114 subcarriers of I/Q data per frame. */
#define CSI_NUM_SUBCARRIERS  114
/** HT20 frames: the 52 data subcarriers -26..-1, 1..26 are sent. */
#define CSI_HT20_SUBCARRIERS 52

/**
 * Largest binary packet sent over MQTT (HT40). HT20 packets are
 * 22 + 52 * 4 = 230 bytes.
 * Header: uint64 timestamp (8) + 6B tx_mac + 6B rx_mac + int8 rssi (1) + uint8 floor_id (1) = 22
 * I/Q:    114 subcarriers × 2 (I,Q) × 2 bytes (int16) = 456
 * Total:  478 bytes
 */
#define CSI_PACKET_SIZE      478
#define CSI_HEADER_SIZE      22
#define CSI_IQ_SIZE          456
