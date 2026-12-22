# Deployment Runbook: Phase 1 (Floor 1)

The short checklist: hub, boards, mounting, first data. Details live in [`hardware-setup.md`](hardware-setup.md) (placement) and [`firmware/README.md`](../firmware/README.md).

The hub is **jmini**, an always-on Mac on the home network. It runs the MQTT broker, the backend and the dashboard. No Raspberry Pi is needed. To use a Pi anyway, follow [`installation.md`](installation.md) Part 1; its dashboard is then on port 8000 and its broker has no password.

**What is proven so far:** the hub works end to end with simulated packets sent over the LAN. The firmware compiles for both roles. No ESP32 board has ever been flashed, so nothing here has met real radio data.

---

## 1. Hub (done, and repeatable)

```bash
deploy/mac/deploy-mac-hub.sh
```

It copies this checkout to the hub, starts two LaunchDaemons and prints the dashboard address. Run it again after any change, including to `sensors.yaml`. See [`deploy/README.md`](../deploy/README.md).

Open the dashboard at `http://jmini.local:8770`. With no boards it must say **NO SENSORS**. If it says **SIMULATED**, someone is running the simulator. **LIVE** appears only for packets from real boards.

---

## 2. Flash the boards

Done for floor 1 on 2026-12-21 with the boards on hand: an ESP32-CAM sender and three Seeed XIAO ESP32-S3 receivers (`docs/hardware-bom.md`). Use USB data cables.

### Where it builds

ESP-IDF v5.2.5 lives on jmini at `/Volumes/jDrive/esp` (targets `esp32` and `esp32s3`; its Python env uses `/Volumes/jDrive/esp/py/python3`, a link to jmini's Python 3.12, because macOS's own 3.9 fails ESP-IDF's package checks). The scripts build there over ssh and flash from this Mac with esptool, which they install into `.venv-flash/`. Nothing big lands on the laptop. `BUILD_HOST=local` builds with a local ESP-IDF instead.

### Flash

```bash
cd ~/PROJECTS/wifi-csi
firmware/flash-desk.sh                    # sender, then the three receivers
firmware/flash-desk.sh rx:f1-rx-c         # just one board again
```

It asks for the 2.4 GHz WiFi name and password once, then for each board: plug it in (or have it be the only board on USB) and press Enter. Flashed boards can stay plugged in or go on any USB power; the sender must stay powered. Receivers also fetch the hub's address and the broker password over ssh.

- **One AP per floor:** every board on a floor must join the same AP, or the sender's ESP-NOW frames go out on a channel the receivers are not on (f1-rx-c first joined another eero node and never heard the sender). Put `CSI_WIFI_BSSID=<the floor's eero 2.4 GHz BSSID>` and `CSI_WIFI_SSID=...` in `.local/flash.env` (gitignored: a BSSID can locate the house); boards then follow that node to whatever channel eero gives it. Floor 1 uses the office eero, which the router hears at -15 dBm. List the nodes from the router: `ssh router 'iwpriv ra0 set SiteSurvey=1; sleep 6; iwpriv ra0 get_site_survey'`. Without a BSSID, boards scan only `CSI_CHANNEL` and join the strongest AP there.
- **If flashing fails:** hold BOOT while plugging in. On a XIAO it is the tiny "B" button.

### What to look for

| Board | Line in its log |
|---|---|
| Both | `WiFi connected`, then `MAC address: ...` |
| Sender | `TX started: ESP-NOW broadcast, 100 Hz, HT20 MCS0`, then `TX rate: 100.0 pps` every 10 seconds |
| Receiver | `Sender found: <sender MAC>`, `Connected to MQTT broker`, then `CSI stats: accepted=...` growing by about 930 every 10 seconds |

`HT40 rate refused ... using HT20` on the sender is expected: the eeros run 2.4 GHz at 20 MHz, so receivers send 52 subcarriers.

Then check the hub:

```bash
curl -s http://jmini.local:8770/api/sensors | python3 -m json.tool   # receivers: "online": true, ~95 packets_per_sec
```

The dashboard should change from **NO SENSORS** to **LIVE**. The sender never publishes, so it is always listed offline.

### Floor 1 boards

| Board | MAC | Board type |
|---|---|---|
| f1-tx | `8c:4f:00:d0:69:a0` | ESP32-CAM |
| f1-rx-a | `8c:bf:ea:8e:9a:88` | XIAO ESP32-S3 |
| f1-rx-b | `d8:3b:da:74:82:14` | XIAO ESP32-S3 |
| f1-rx-c | `d8:3b:da:74:f4:24` | XIAO ESP32-S3 |

They are in `backend/config/sensors.yaml`; after editing that file run `deploy/mac/deploy-mac-hub.sh`.

### Later firmware updates: no USB

From 0.15.0 the boards update themselves. Run `firmware/ota-publish.sh`, and within about 3 minutes every board downloads the new image, reboots into it, and keeps it once it rejoins WiFi (otherwise it goes back to the old one). `curl -s http://jmini.local:8770/api/firmware` shows what each board runs. USB is only needed to change the WiFi password, broker or partition layout.

---

## 3. Mount the boards (~30 min)

Plan from 2026-12-21. The garage is left out: a car and a metal door ruin the signal. Each sender-to-receiver path crosses rooms people use and is about 9 m long. Coordinates for these spots are in the hub's local overlay (`.local/overlay/backend/config/sensors.yaml`): the real floor plans stay off this public repo.

| Board | Where | Height | Its path covers |
|---|---|---|---|
| f1-tx (ESP32-CAM) | Hallway ceiling at the dining room doorway | ceiling, hanging about 10 cm | center of the floor |
| f1-rx-a (XIAO) | Parlor, NW corner | about 1.2 m | parlor, hallway |
| f1-rx-b (XIAO) | Family room, middle of the east (garage) wall | about 1.0 m, seated chest height | dining room, family room seating |
| f1-rx-c (XIAO) | Office, SW corner | about 1.2 m | office, utility, back hall |

- XIAO: FPC antenna flat on the wall, long side vertical, at least 5 cm from metal and wiring.
- ESP32-CAM: hang it vertically with the antenna end (away from the camera) clear of the base board and pointing into the room.
- All antennas the same orientation (vertical). 30 cm out of corners, 3 m from the microwave, away from the fridge and TV.
- Breathing reads best for a person near a path: put f1-rx-b so its path crosses the couch.

Measure where they actually went and put those positions in the overlay's `sensors.yaml`, then redeploy the hub.

---

## 4. Known gaps before tracking can work

Found while moving the hub, not fixed yet:

- **Calibration is not connected to live packets.** The REST endpoints exist, but nothing feeds received packets into a calibration session, and the tracker never loads the fingerprint database. Until that is written, a person is always drawn at the center of the floor with 10% confidence.
- **One person is always shown** while packets arrive, even in an empty room.
- **52 subcarriers, by decision.** The eeros run 2.4 GHz at 20 MHz with no setting to change it, and nodes sit on channels 1, 6 and 11. A 40 MHz channel would overlap two of them for every 2.4 GHz device in the house, so the system runs HT20: receivers send the 52 data subcarriers in frequency order and the backend accepts them. Packets with 114 (HT40) still parse.
- **Breathing and heart rate assume one receiver at 100 packets a second.** With three receivers the packets share one buffer, so the rates come out wrong. Trust them with one receiver only.

---

## 5. Test the hub without boards

```bash
export CSI_MQTT_USERNAME=csi-board
export CSI_MQTT_PASSWORD="$(ssh jmini sudo cat /opt/homeserver/wifi-csi/secrets/board-password)"
python -m tools.csi_simulator --host jmini.local --seconds 60
```

The dashboard says **SIMULATED** while it runs and goes back to **NO SENSORS** about 5 seconds after it stops.

---

## Completion Checklist

- [x] Hub running on jmini, proven with simulated packets
- [x] One sender and one receiver flashed; dashboard says LIVE (2026-12-21)
- [x] Two more receivers flashed (2026-12-21)
- [x] Real MACs in `sensors.yaml`
- [ ] Measured positions in `sensors.yaml`
- [ ] Boards mounted
- [ ] Known gaps in section 4 closed
- [ ] Calibration walk completed
- [ ] Vitals benchmark run against real data (`python tools/vitals_benchmark.py`)
