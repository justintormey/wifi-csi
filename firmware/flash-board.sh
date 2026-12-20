#!/usr/bin/env bash
# Build, flash and watch one ESP32-S3 board.
#
#   . ~/esp/esp-idf/export.sh
#   firmware/flash-board.sh tx f1-tx   /dev/cu.usbserial-XXXX
#   firmware/flash-board.sh rx f1-rx-a /dev/cu.usbserial-XXXX
#
# Asks for the WiFi name and password, and fetches the broker address and the
# board password from the hub over ssh. The secrets live in a private temp
# folder that is deleted on exit (they are also inside the flashed board).
#
# Optional: CSI_FLOOR (1 to 3, default 1), CSI_CHANNEL (default 1),
# HUB_SSH (default jmini), BUILD_ONLY=1 to compile without a board.
set -euo pipefail

usage="usage: flash-board.sh <tx|rx> <board-id> <serial-port>"
role=${1:?$usage} board=${2:?$usage} port=${3:-}
case "$role" in tx|rx) ;; *) echo "$usage" >&2; exit 2 ;; esac
[ -n "$port" ] || [ -n "${BUILD_ONLY:-}" ] || { echo "$usage" >&2; exit 2; }
command -v idf.py >/dev/null || { echo "Run first: . ~/esp/esp-idf/export.sh" >&2; exit 1; }

hub=${HUB_SSH:-jmini}
read -rp "WiFi name (2.4 GHz): " ssid
read -rsp "WiFi password: " wifi_password; echo

# sdkconfig strings need \ and " escaped
esc() { local s=${1//\\/\\\\}; printf '%s' "${s//\"/\\\"}"; }

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
umask 077
{
    echo "CONFIG_CSI_BOARD_ROLE_$(echo "$role" | tr a-z A-Z)=y"
    echo "CONFIG_CSI_BOARD_ID=\"$(esc "$board")\""
    echo "CONFIG_CSI_WIFI_SSID=\"$(esc "$ssid")\""
    echo "CONFIG_CSI_WIFI_PASSWORD=\"$(esc "$wifi_password")\""
    echo "CONFIG_CSI_WIFI_CHANNEL=${CSI_CHANNEL:-1}"
    echo "CONFIG_CSI_FLOOR_ID=$(( ${CSI_FLOOR:-1} - 1 ))"
    if [ "$role" = rx ]; then  # only receivers talk to the broker
        ip=$(ssh "$hub" 'ipconfig getifaddr "$(route -n get default | awk "/interface:/{print \$2}")"')
        password=$(ssh "$hub" sudo -n cat /opt/homeserver/wifi-csi/secrets/board-password)
        echo "CONFIG_CSI_MQTT_BROKER_IP=\"$ip\""
        echo "CONFIG_CSI_MQTT_USERNAME=\"csi-board\""
        echo "CONFIG_CSI_MQTT_PASSWORD=\"$password\""
    fi
} > "$work/board.defaults"

cd "$(dirname "${BASH_SOURCE[0]}")"
idf=(idf.py -B "$work/build" -D "SDKCONFIG=$work/sdkconfig"
     -D "SDKCONFIG_DEFAULTS=sdkconfig.defaults;$work/board.defaults")
"${idf[@]}" build
if [ -z "${BUILD_ONLY:-}" ]; then
    echo "Flashing. Write down the MAC address from the log. Ctrl+] leaves the log."
    "${idf[@]}" -p "$port" flash monitor
fi
