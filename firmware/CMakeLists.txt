# WiFi CSI People Tracking — ESP32 / ESP32-S3 Firmware
# Top-level ESP-IDF project CMakeLists.txt
#
# Build for TX or RX mode via menuconfig or sdkconfig.defaults:
#   CONFIG_CSI_BOARD_ROLE_TX=y   (TX board)
#   CONFIG_CSI_BOARD_ROLE_RX=y   (RX board, default)

cmake_minimum_required(VERSION 3.16)

# The firmware reports the repo's version (VERSION at the root) at boot.
file(STRINGS "${CMAKE_CURRENT_LIST_DIR}/../VERSION" PROJECT_VER LIMIT_COUNT 1)
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(wifi_csi_firmware)
