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
rsync -a --delete --exclude __pycache__ --exclude .DS_Store --exclude node_modules \
    --exclude 'dashboard/tests' --exclude 'backend/tests' --exclude '/data' \
    "$REPO/VERSION" "$REPO/backend" "$REPO/dashboard" "$REPO/tools" "$REPO/deploy" \
    "$HUB_SSH:$ROOT/app/"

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
