idf_component_register(
    SRCS "main.c" "csi_handler.c" "mqtt_client.c" "status_led.c" "board_config.c" "ota_update.c"
    INCLUDE_DIRS "."
    REQUIRES esp_wifi esp_event esp_netif mqtt nvs_flash esp_timer driver esp_app_format app_update esp_http_client esp_https_ota json
)
