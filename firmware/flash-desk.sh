#!/usr/bin/env bash
# Flash the floor 1 desk kit: the ESP32-CAM sender, then three XIAO ESP32-S3
# receivers. Asks for the WiFi once, then for each board in turn. Boards
# already flashed can stay plugged in (they just need power): the script
# flashes whichever port appeared after you pressed Enter.
#
#   firmware/flash-desk.sh                 # all four
#   firmware/flash-desk.sh rx:f1-rx-b      # just one
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

boards=("$@")
[ "${#boards[@]}" -gt 0 ] || boards=(tx:f1-tx rx:f1-rx-a rx:f1-rx-b rx:f1-rx-c)

# House-specific settings that must stay out of this public repo, such as
# CSI_WIFI_SSID and CSI_WIFI_BSSID (a BSSID can locate the house):
# ../.local/flash.env, which .gitignore covers.
# shellcheck disable=SC1091
[ ! -f ../.local/flash.env ] || . ../.local/flash.env
[ -n "${CSI_WIFI_BSSID:-}" ] && export CSI_WIFI_BSSID && echo "Boards will join AP $CSI_WIFI_BSSID"

list_ports() { ls /dev/cu.usbmodem* /dev/cu.usbserial* /dev/cu.wchusbserial* 2>/dev/null | sort || true; }

[ -n "${CSI_WIFI_SSID:-}" ] || read -rp "WiFi name (2.4 GHz): " CSI_WIFI_SSID
[ -n "${CSI_WIFI_PASSWORD:-}" ] || { read -rsp "WiFi password: " CSI_WIFI_PASSWORD; echo; }
export CSI_WIFI_SSID CSI_WIFI_PASSWORD

for entry in "${boards[@]}"; do
    role=${entry%%:*} board=${entry#*:}
    kind="XIAO ESP32-S3"; [ "$role" = tx ] && kind="ESP32-CAM (on its USB-C base)"
    before=$(list_ports)
    read -rp "Plug in the $kind for $board (or have it be the only board on USB), wait 2 seconds, press Enter: "
    new=$(comm -13 <(echo "$before") <(list_ports))
    # Plugged in before Enter: fine, if it is the only board on USB.
    [ -n "$new" ] || [ "$(list_ports | grep -c .)" -ne 1 ] || new=$(list_ports)
    if [ "$(echo "$new" | grep -c .)" -ne 1 ]; then
        echo "Could not tell which board to flash (new: ${new:-none}). Leave only $board on USB and run: firmware/flash-desk.sh $entry" >&2
        exit 1
    fi
    ./flash-board.sh "$role" "$board" "$new"
    echo "$board done. Leave it plugged in (or on any USB power)."
done
