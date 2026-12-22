#pragma once
/** Start checking the hub for new firmware (call once WiFi is up). */
void ota_update_start(void);
/** Mark the running image good, so the bootloader keeps it. */
void ota_update_mark_valid(void);
