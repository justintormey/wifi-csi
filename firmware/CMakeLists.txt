# WiFi CSI People Tracking — ESP32 / ESP32-S3 Firmware
# Top-level ESP-IDF project CMakeLists.txt
#
# Build for TX or RX mode via menuconfig or sdkconfig.defaults:
#   CONFIG_CSI_BOARD_ROLE_TX=y   (TX board)
#   CONFIG_CSI_BOARD_ROLE_RX=y   (RX board, default)

cmake_minimum_required(VERSION 3.16)

# The firmware reports the repo's version (VERSION at the root) at boot.
file(STRINGS "${CMAKE_CURRENT_LIST_DIR}/../VERSION" PROJECT_VER LIMIT_COUNT 1)
# A test build can carry its own version (e.g. 0.15.0-test.1), so a board
# sees it as different and updates to it.
if(DEFINED ENV{CSI_FW_VERSION})
    set(PROJECT_VER "$ENV{CSI_FW_VERSION}")
endif()
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(wifi_csi_firmware)
