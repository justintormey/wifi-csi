#!/usr/bin/env bash
# Build, flash and watch one board.
#
#   firmware/flash-board.sh tx f1-tx   auto    # ESP32-CAM sender
#   firmware/flash-board.sh rx f1-rx-a auto    # XIAO ESP32-S3 receiver
#
# "auto" picks the one USB serial port that is plugged in; or give the port.
# Plug in one board at a time.
#
# Builds on the hub over ssh (BUILD_HOST, default jmini, where ESP-IDF v5.2.5
# lives on /Volumes/jDrive/esp) and flashes from this Mac with esptool, so
# this Mac needs no ESP-IDF. BUILD_HOST=local builds here with idf.py from
# `. ~/esp/esp-idf/export.sh`.
#
# Asks for the WiFi name and password unless CSI_WIFI_SSID and
# CSI_WIFI_PASSWORD are set, and fetches the broker address and the board
# password from the hub. Secrets live in private temp folders, here and on
# the build host, deleted on exit (they are also inside the flashed board).
#
# Optional: CSI_WIFI_BSSID (the mesh node every board on the floor joins;
# without it boards pick the strongest AP on CSI_CHANNEL), CSI_TARGET
# (default esp32 for tx, esp32s3 for rx), CSI_FLOOR
# (1 to 3, default 1), CSI_CHANNEL (default 1), HUB_SSH (default jmini),
# MONITOR_SECONDS (default 30, 0 skips the log), BUILD_ONLY=1.
set -euo pipefail

usage="usage: flash-board.sh <tx|rx> <board-id> <serial-port|auto>"
role=${1:?$usage} board=${2:?$usage} port=${3:-}
case "$role" in tx|rx) ;; *) echo "$usage" >&2; exit 2 ;; esac
[ -n "$port" ] || [ -n "${BUILD_ONLY:-}" ] || { echo "$usage" >&2; exit 2; }

if [ "$role" = tx ]; then target=${CSI_TARGET:-esp32}; else target=${CSI_TARGET:-esp32s3}; fi
hub=${HUB_SSH:-jmini}
build_host=${BUILD_HOST:-jmini}
remote_idf=${REMOTE_IDF:-/Volumes/jDrive/esp/esp-idf}
remote_tools=${REMOTE_IDF_TOOLS:-/Volumes/jDrive/esp/.espressif}
remote_bin=${REMOTE_BIN:-/Volumes/jDrive/esp/py}
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# esptool and pyserial in a small venv beside the repo (gitignored).
flash_py="$here/../.venv-flash/bin/python"
if [ -z "${BUILD_ONLY:-}" ] && ! "$flash_py" -c 'import esptool, serial' 2>/dev/null; then
    python3 -m venv "$here/../.venv-flash"
    "$flash_py" -m pip install --quiet --disable-pip-version-check 'esptool>=4.7,<5' pyserial
fi

if [ "$port" = auto ]; then
    ports=(/dev/cu.usbmodem* /dev/cu.usbserial* /dev/cu.wchusbserial*)
    found=()
    for p in "${ports[@]}"; do [ -e "$p" ] && found+=("$p"); done
    [ "${#found[@]}" -eq 1 ] || { echo "Plug in exactly one board (found: ${found[*]:-none})" >&2; exit 1; }
    port=${found[0]}
    echo "Board on $port"
fi

ssid=${CSI_WIFI_SSID:-}
wifi_password=${CSI_WIFI_PASSWORD:-}
[ -n "$ssid" ] || read -rp "WiFi name (2.4 GHz): " ssid
[ -n "$wifi_password" ] || { read -rsp "WiFi password: " wifi_password; echo; }

# sdkconfig strings need \ and " escaped
esc() { local s=${1//\\/\\\\}; printf '%s' "${s//\"/\\\"}"; }

work=$(mktemp -d)
remote_work=""
cleanup() {
    rm -rf "$work"
    [ -z "$remote_work" ] || ssh "$build_host" "rm -rf '$remote_work'" || true
}
trap cleanup EXIT
umask 077
{
    echo "CONFIG_CSI_BOARD_ROLE_$(echo "$role" | tr a-z A-Z)=y"
    echo "CONFIG_CSI_BOARD_ID=\"$(esc "$board")\""
    echo "CONFIG_CSI_WIFI_SSID=\"$(esc "$ssid")\""
    echo "CONFIG_CSI_WIFI_PASSWORD=\"$(esc "$wifi_password")\""
    echo "CONFIG_CSI_WIFI_CHANNEL=${CSI_CHANNEL:-1}"
    echo "CONFIG_CSI_WIFI_BSSID=\"$(esc "${CSI_WIFI_BSSID:-}")\""
    echo "CONFIG_CSI_FLOOR_ID=$(( ${CSI_FLOOR:-1} - 1 ))"
    ip=$(ssh "$hub" 'ipconfig getifaddr "$(route -n get default | awk "/interface:/{print \$2}")"')
    # Every board checks the hub for new firmware (firmware/ota-publish.sh)
    echo "CONFIG_CSI_OTA_URL=\"http://$ip:8770/firmware\""
    if [ "$role" = rx ]; then  # only receivers talk to the broker
        password=$(ssh "$hub" sudo -n cat /opt/homeserver/wifi-csi/secrets/board-password)
        echo "CONFIG_CSI_MQTT_BROKER_IP=\"$ip\""
        echo "CONFIG_CSI_MQTT_USERNAME=\"csi-board\""
        echo "CONFIG_CSI_MQTT_PASSWORD=\"$password\""
    fi
} > "$work/board.defaults"

idf_args='-B build -D SDKCONFIG=build/sdkconfig -D IDF_TARGET='"$target"' -D "SDKCONFIG_DEFAULTS=sdkconfig.defaults;board.defaults"'
echo "Building $role ($target) for $board on $build_host"
if [ "$build_host" = local ]; then
    command -v idf.py >/dev/null || { echo "Run first: . ~/esp/esp-idf/export.sh" >&2; exit 1; }
    mkdir -p "$work/src"
    cp "$here/../VERSION" "$work/src/"
    rsync -a --exclude build --exclude sdkconfig --exclude sdkconfig.old "$here/" "$work/src/firmware/"
    cp "$work/board.defaults" "$work/src/firmware/"
    (cd "$work/src/firmware" && eval idf.py "$idf_args" build >"$work/build.log" 2>&1) \
        || { tail -40 "$work/build.log"; exit 1; }
    out="$work/src/firmware/build"
else
    remote_work=$(ssh "$build_host" 'umask 077; mktemp -d')
    ssh "$build_host" "mkdir -p '$remote_work/firmware'"
    rsync -a "$here/../VERSION" "$build_host:$remote_work/"
    rsync -a --exclude build --exclude sdkconfig --exclude sdkconfig.old \
        "$here/" "$build_host:$remote_work/firmware/"
    ssh "$build_host" "umask 077; cat > '$remote_work/firmware/board.defaults'" < "$work/board.defaults"
    # $remote_bin holds a python3 link to a Python new enough for ESP-IDF's
    # package checks (macOS's own 3.9 fails them).
    ssh "$build_host" "set -e; export PATH='$remote_bin':\$PATH IDF_TOOLS_PATH='$remote_tools'
        . '$remote_idf/export.sh' > '$remote_work/export.log' 2>&1 || { tail -20 '$remote_work/export.log'; exit 1; }
        cd '$remote_work/firmware' && idf.py $idf_args build > build.log 2>&1 || { grep -E 'error|warning:|Compilation failed' build.log | tail -20; exit 1; }"
    mkdir -p "$work/out"
    rsync -a --prune-empty-dirs --exclude='esp-idf/' --exclude='CMakeFiles/' \
        --include='*/' --include='*.bin' --include='flash_args' --exclude='*' \
        "$build_host:$remote_work/firmware/build/" "$work/out/"
    out="$work/out"
fi
echo "Built: $(du -h "$out/wifi_csi_firmware.bin" | cut -f1) app image"
[ -z "${BUILD_ONLY:-}" ] || exit 0

echo "Flashing. If it cannot connect, hold BOOT, tap RESET, let go of BOOT, and run again."
(cd "$out" && "$flash_py" -m esptool --chip "$target" -p "$port" -b 460800 \
    --before default_reset --after hard_reset write_flash @flash_args) | tee "$work/flash.log"
mac=$(awk '/^MAC:/{print $2; exit}' "$work/flash.log")
echo "== $board MAC: $mac =="

secs=${MONITOR_SECONDS:-30}
[ "$secs" -gt 0 ] || exit 0
echo "Board log for ${secs}s:"
"$flash_py" - "$port" "$secs" <<'PY'
import sys, time, serial
port, secs = sys.argv[1], float(sys.argv[2])
end = time.time() + secs
s = None
while time.time() < end:
    try:
        if s is None:
            s = serial.Serial(port, 115200, timeout=0.5)
        line = s.readline()
        if line:
            sys.stdout.write(line.decode(errors="replace"))
            sys.stdout.flush()
    except (serial.SerialException, OSError):
        s = None  # USB re-enumerates after a reset; try again
        time.sleep(0.3)
PY
