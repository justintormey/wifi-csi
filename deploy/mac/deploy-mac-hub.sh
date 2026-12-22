#!/usr/bin/env bash
# Deploy the hub (MQTT broker + backend + dashboard) to an always-on Mac.
#
#   deploy/mac/deploy-mac-hub.sh            # to the ssh host "jmini"
#   HUB_SSH=other deploy/mac/deploy-mac-hub.sh
#
# Copies this checkout, so board MACs edited into backend/config/sensors.yaml
# go live with it. Safe to run again: it keeps the calibration data and the
# board password. Needs on the hub: passwordless sudo, Homebrew's mosquitto,
# and the Python named in PYTHON below.
set -euo pipefail

HUB_SSH="${HUB_SSH:-jmini}"
PYTHON="${HUB_PYTHON:-/opt/homeserver/runtimes/python-3.12.15/bin/python3.12}"
ROOT=/opt/homeserver/wifi-csi
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

ssh "$HUB_SSH" "mkdir -p $ROOT/app $ROOT/log $ROOT/broker && chmod 700 $ROOT/broker"
# The editor page saves floor plans, room boxes and board positions straight
# into the hub's copies of the overlay files. Bring back any hub copy that is
# newer than the local one first, so this deploy does not undo those edits.
if [ -d "$REPO/.local/overlay" ]; then
    (cd "$REPO/.local/overlay" && find . -type f ! -name .DS_Store | sed 's|^\./||') | while read -r f; do
        before=$(stat -f %m "$REPO/.local/overlay/$f")
        rsync -a --update "$HUB_SSH:$ROOT/app/$f" "$REPO/.local/overlay/$f" 2>/dev/null || true
        if [ "$(stat -f %m "$REPO/.local/overlay/$f")" != "$before" ]; then
            echo "Kept the hub's newer $f (edited in the editor)"
        fi
    done
fi
rsync -a --delete --exclude __pycache__ --exclude .DS_Store --exclude node_modules \
    --exclude 'dashboard/tests' --exclude 'backend/tests' --exclude '/data' \
    "$REPO/VERSION" "$REPO/backend" "$REPO/dashboard" "$REPO/tools" "$REPO/deploy" \
    "$HUB_SSH:$ROOT/app/"
# House-specific files that must stay out of this public repo (the real floor
# plans, room geometry and board positions) live in the gitignored
# .local/overlay/, mirroring repo paths. Each one replaces the repo's
# placeholder on the hub.
if [ -d "$REPO/.local/overlay" ]; then
    rsync -a --exclude .DS_Store "$REPO/.local/overlay/" "$HUB_SSH:$ROOT/app/"
    echo "Applied the local overlay: $(cd "$REPO/.local/overlay" && find . -type f | sed 's|^\./||' | tr '\n' ' ')"
fi

ssh "$HUB_SSH" "PYTHON='$PYTHON' ROOT='$ROOT' bash -s" <<'REMOTE'
set -euo pipefail
src=$ROOT/app/deploy/mac
mosquitto=/opt/homebrew/opt/mosquitto
[ -x $mosquitto/sbin/mosquitto ] || { echo "mosquitto is missing: brew install mosquitto" >&2; exit 1; }

iface=$(route -n get default | awk '/interface:/{print $2}')
lan_ip=$(ipconfig getifaddr "$iface")

[ -d "$ROOT/venv" ] || "$PYTHON" -m venv "$ROOT/venv"
"$ROOT/venv/bin/pip" install --quiet --disable-pip-version-check -r "$ROOT/app/backend/requirements.txt" </dev/null

# The board password: made once, readable by root only, never printed.
# The broker itself keeps only a salted hash in broker/passwd.
secret=$ROOT/secrets/board-password
if ! sudo test -s "$secret"; then
    sudo install -d -m 700 -o root -g wheel "$ROOT/secrets"
    sudo sh -c "umask 077; openssl rand -hex 24 > '$secret'"
fi
hash_file=$(mktemp)
sudo sh -c "printf 'csi-board:'; cat '$secret'" > "$hash_file"
$mosquitto/bin/mosquitto_passwd -U "$hash_file"
install -m 600 "$hash_file" "$ROOT/broker/passwd"
rm -f "$hash_file"

install -m 600 "$src/acl" "$ROOT/broker/acl"
sed "s/@LAN_IP@/$lan_ip/" "$src/mosquitto.conf" > "$ROOT/broker/mosquitto.conf"

for label in com.homeserver.wifi-csi-broker com.homeserver.wifi-csi-hub; do
    plist=/Library/LaunchDaemons/$label.plist
    sed "s/@LAN_IP@/$lan_ip/" "$src/$label.plist" | sudo tee "$plist" >/dev/null
    sudo chown root:wheel "$plist"
    sudo chmod 644 "$plist"
    plutil -lint -s "$plist"
    if sudo launchctl print "system/$label" >/dev/null 2>&1; then
        sudo launchctl bootout "system/$label"
        while sudo launchctl print "system/$label" >/dev/null 2>&1; do sleep 0.5; done
    fi
    sudo launchctl bootstrap system "$plist"
done

want=$(cat "$ROOT/app/VERSION")
for _ in $(seq 30); do
    health=$(curl -sf "http://$lan_ip:8770/health" || true)
    case "$health" in *"\"version\":\"$want\""*)
        echo "Hub $want is up: http://$lan_ip:8770"; exit 0 ;;
    esac
    sleep 1
done
echo "The hub did not come up. See $ROOT/log/" >&2
exit 1
REMOTE
