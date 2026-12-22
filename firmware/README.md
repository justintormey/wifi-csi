# WiFi CSI Firmware (ESP32 / ESP32-S3)

ESP-IDF v5.2.5 firmware for the WiFi CSI people tracking system. Each board runs in either **TX** (transmitter) or **RX** (receiver) mode.

- **TX boards** broadcast ESP-NOW frames at 100 Hz at an 802.11n rate (MCS0, HT40 if the AP's channel is 40 MHz wide, else HT20). The frames go straight from the sender to the receivers, not through the AP.
- **RX boards** stay connected to the AP for MQTT, learn the sender's MAC from its first frame, keep CSI only from that sender, and publish binary packets via MQTT: 52 data subcarriers (-26..-1, 1..26, in frequency order) for HT20 frames, 114 for HT40.
- **All boards on a floor join one AP**: pinned by `CSI_WIFI_BSSID` (the floor's mesh node; keep real values in the gitignored `.local/flash.env`), or else the strongest AP on `CSI_WIFI_CHANNEL`.

## Boards in use (floor 1 desk kit)

| Role | Board | Target | LED | Port on a Mac |
|---|---|---|---|---|
| TX | ESP32-CAM on its USB-C/CH340 base | `esp32` | GPIO 33, active low (GPIO 4 is the flash LED, never used) | `/dev/cu.usbserial-*` |
| RX ×3 | Seeed XIAO ESP32-S3, external antenna | `esp32s3` | GPIO 21, active low | `/dev/cu.usbmodem*` (USB Serial/JTAG) |

Per-target settings live in `sdkconfig.defaults.esp32` and `sdkconfig.defaults.esp32s3`; ESP-IDF loads the one for the target after `sdkconfig.defaults`. PSRAM is off on both (the firmware never uses it). An ESP32-S3-DevKitC works as a receiver with the same image; set the LED GPIO to suit.

## Prerequisites

- ESP-IDF v5.2.5 with the `esp32` and `esp32s3` targets. `flash-board.sh` builds on jmini by default (`/Volumes/jDrive/esp`), so the Mac doing the flashing needs only esptool, which the script installs into `.venv-flash/`.
- A USB data cable

## Quick Start

```bash
# Source ESP-IDF environment
. $HOME/esp/esp-idf/export.sh

# Build with defaults (RX mode, floor 0, channel 1)
cd firmware
idf.py set-target esp32s3
idf.py build

# Flash and monitor
idf.py -p /dev/ttyUSB0 flash monitor
```

**Easier:** `firmware/flash-desk.sh` flashes the whole desk kit, one board at a time, asking for the WiFi once. `firmware/flash-board.sh tx|rx <board-id> <serial-port|auto>` does one board. Both set everything for one board, including the hub address and broker password, without leaving secrets in this folder. See [`docs/deployment-runbook.md`](../docs/deployment-runbook.md).

## Configuration

All settings are configurable via `idf.py menuconfig` under **WiFi CSI Configuration**:

| Setting | Default | Description |
|---------|---------|-------------|
| Board role | RX | `TX` or `RX` — set per board |
| WiFi SSID | `MyHomeWiFi` | House WiFi network |
| WiFi Password | `changeme` | House WiFi password |
| WiFi Channel | `1` | Floor channel: 1, 6, or 11 |
| Floor ID | `0` | 0 = Ground, 1 = Second, 2 = Third |
| MQTT Broker IP | `192.168.1.100` | Hub IP |
| MQTT Broker Port | `1883` | Mosquitto default |
| MQTT Username / Password | empty | Broker login; leave empty for an open broker |
| TX Rate | `100` Hz | ESP-NOW broadcast rate (TX boards only) |
| Board ID | `board-01` | Human-readable label |
| Status LED GPIO | `21` (S3), `33` (ESP32) | `-1` for no LED |
| Status LED active low | yes | Both boards light the LED on a low pin |

### Per-Board Flashing

Each board needs its own config. The fastest workflow:

```bash
# Board 1: Floor 1 TX
idf.py menuconfig   # Set role=TX, floor=0, channel=1, board-id=f1-tx
idf.py build flash -p /dev/ttyUSB0

# Board 2: Floor 1 RX-A
idf.py menuconfig   # Set role=RX, floor=0, channel=1, board-id=f1-rx-a
idf.py build flash -p /dev/ttyUSB1
```

Alternatively, override settings without menuconfig by editing `sdkconfig.defaults` and running `idf.py fullclean && idf.py build`.

## Over-the-air updates (0.15.0)

Boards flashed over USB with 0.15.0 or later update themselves from the hub:

```bash
firmware/ota-publish.sh                 # build and publish rx-esp32s3 and tx-esp32
firmware/ota-publish.sh rx-esp32s3      # receivers only
curl -s http://jmini.local:8770/api/firmware   # published versions, and what each board runs
```

- Every board fetches `http://<hub>:8770/firmware/manifest.json` 20 s after boot and every 3 minutes. If its image's version differs from the running one, it downloads it into the other app slot (`partitions.csv`: two 1.875 MB slots, fits the ESP32-CAM's 4 MB) and reboots.
- The new image is on trial until it joins WiFi. If it crashes or never joins, the WiFi watchdog restarts the board and the bootloader goes back to the previous image; that version is then skipped.
- OTA images carry no WiFi, broker or board settings (`CONFIG_CSI_PROVISION=n`). A USB flash compiles them in and saves them to NVS (`main/board_config.c`); every later image reads them from there. To change WiFi or the broker, USB-flash the board again.
- Changing the partition layout or bootloader still needs USB.

## Binary Packet Format

RX boards publish 478-byte binary packets to MQTT topic `csi/{floor}/{rx_mac}`. The topic counts floors from 1; the floor ID byte in the packet counts from 0.

| Offset | Size | Type | Field |
|--------|------|------|-------|
| 0 | 8 | uint64_t | Timestamp (microseconds) |
| 8 | 6 | uint8_t[6] | TX MAC address |
| 14 | 6 | uint8_t[6] | RX MAC address |
| 20 | 1 | int8_t | RSSI (dBm) |
| 21 | 1 | uint8_t | Floor ID |
| 22 | 456 | int16_t[228] | I/Q pairs (114 subcarriers × 2) |

All values are little-endian. Matches `backend/collector/csi_packet.py`.

## Project Structure

```
firmware/
├── CMakeLists.txt          # ESP-IDF project file
├── sdkconfig.defaults      # Default build config
├── partitions.csv          # Two app slots for over-the-air updates
├── ota-publish.sh          # Build OTA images and publish them on the hub
├── README.md               # This file
└── main/
    ├── CMakeLists.txt      # Component registration
    ├── Kconfig.projbuild   # Menuconfig definitions
    ├── config.h            # Compile-time constants from Kconfig
    ├── main.c              # WiFi init, role dispatch (TX/RX)
    ├── board_config.c/h    # WiFi/broker/board settings: compiled in, saved to NVS
    ├── ota_update.c/h      # Over-the-air updates from the hub
    ├── csi_handler.c/h     # CSI callback + binary serialization
    └── mqtt_client.c       # MQTT publish (QoS 0)
    └── mqtt_client_csi.h   # MQTT client header
```
