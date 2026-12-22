#!/usr/bin/env bash
# Build the over-the-air images and put them on the hub. Every board that was
# USB-flashed with 0.15.0 or later checks the hub every 3 minutes and updates
# itself to what is published here.
#
#   firmware/ota-publish.sh                    # rx-esp32s3 and tx-esp32
#   firmware/ota-publish.sh rx-esp32s3         # just the receivers
#   CSI_FW_VERSION=0.15.0-test.1 firmware/ota-publish.sh rx-esp32s3
#
# The images carry no WiFi or broker settings (CONFIG_CSI_PROVISION=n): each
# board keeps using the ones its last USB flash saved. Builds run on the hub
# (HUB_SSH, default jmini), where ESP-IDF lives.
set -euo pipefail

keys=("$@")
[ "${#keys[@]}" -gt 0 ] || keys=(rx-esp32s3 tx-esp32)
hub=${HUB_SSH:-jmini}
remote_idf=${REMOTE_IDF:-/Volumes/jDrive/esp/esp-idf}
remote_tools=${REMOTE_IDF_TOOLS:-/Volumes/jDrive/esp/.espressif}
remote_bin=${REMOTE_BIN:-/Volumes/jDrive/esp/py}
fw_dir=/opt/homeserver/wifi-csi/app/data/firmware
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
version=${CSI_FW_VERSION:-$(head -1 "$here/../VERSION")}

remote_work=$(ssh "$hub" 'mktemp -d')
trap 'ssh "$hub" "rm -rf '"'$remote_work'"'" || true' EXIT
ssh "$hub" "mkdir -p '$remote_work/firmware' '$fw_dir'"
rsync -a "$here/../VERSION" "$hub:$remote_work/"
rsync -a --exclude build --exclude sdkconfig --exclude sdkconfig.old "$here/" "$hub:$remote_work/firmware/"

for key in "${keys[@]}"; do
    role=${key%%-*} target=${key#*-}
    case "$role" in rx|tx) ;; *) echo "Unknown image $key (want rx-esp32s3 or tx-esp32)" >&2; exit 2 ;; esac
    echo "Building $key $version on $hub"
    ssh "$hub" "set -e; export PATH='$remote_bin':\$PATH IDF_TOOLS_PATH='$remote_tools' CSI_FW_VERSION='$version'
        . '$remote_idf/export.sh' > '$remote_work/export.log' 2>&1 || { tail -20 '$remote_work/export.log'; exit 1; }
        cd '$remote_work/firmware'
        printf 'CONFIG_CSI_BOARD_ROLE_%s=y\nCONFIG_CSI_PROVISION=n\n' '$(echo "$role" | tr a-z A-Z)' > ota.defaults
        idf.py -B build-$key -D SDKCONFIG=build-$key/sdkconfig -D IDF_TARGET=$target \
            -D 'SDKCONFIG_DEFAULTS=sdkconfig.defaults;ota.defaults' build > build-$key.log 2>&1 \
            || { grep -E 'error|Compilation failed' build-$key.log | tail -20; exit 1; }
        cp build-$key/wifi_csi_firmware.bin '$fw_dir/.$key.bin.new'
        mv '$fw_dir/.$key.bin.new' '$fw_dir/$key.bin'
        ls -l '$fw_dir/$key.bin'"
done

# Update the manifest last, so a board never sees a version without its image
ssh "$hub" "python3 - '$fw_dir' '$version' ${keys[*]}" <<'PY'
import json, os, sys, time
fw_dir, version, keys = sys.argv[1], sys.argv[2], sys.argv[3:]
path = os.path.join(fw_dir, "manifest.json")
manifest = json.load(open(path)) if os.path.exists(path) else {}
for key in keys:
    manifest[key] = {"version": version, "file": f"{key}.bin",
                     "published": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
tmp = path + ".new"
with open(tmp, "w") as f:
    json.dump(manifest, f, indent=2)
os.replace(tmp, path)
print(json.dumps(manifest, indent=2))
PY
echo "Published $version for ${keys[*]}. Boards pick it up within 3 minutes; check with: curl -s http://jmini.local:8770/api/firmware"
