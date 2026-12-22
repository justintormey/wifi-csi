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

- **Channel:** boards scan only `CSI_CHANNEL` (default 1, the floor's channel) and join the strongest AP there. With a mesh router this keeps a floor's boards on one node: f1-rx-c first joined the channel 6 node and never heard the sender. If no AP uses that channel, the board never connects and keeps restarting.
- **If flashing fails:** hold BOOT while plugging in. On a XIAO it is the tiny "B" button.

### What to look for

| Board | Line in its log |
|---|---|
| Both | `WiFi connected`, then `MAC address: ...` |
| Sender | `TX started: ESP-NOW broadcast, 100 Hz, HT20 MCS0`, then `TX rate: 100.0 pps` every 10 seconds |
| Receiver | `Sender found: <sender MAC>`, `Connected to MQTT broker`, then `CSI stats: accepted=...` growing by about 930 every 10 seconds |

`HT40 rate refused ... using HT20` on the sender and `Expected 114 subcarriers ... got 64` on the receivers are expected while the router's 2.4 GHz channel is 20 MHz wide (see section 4).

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

---

## 3. Mount the boards (~30 min)

| Board | Location | Height | Antenna |
|-------|----------|--------|---------|
| f1-tx | Ceiling center | Ceiling (~2.5m) | Antenna edge down |
| f1-rx-a | NW corner wall | ~1.5m | Antenna edge into room |
| f1-rx-b | NE corner wall | ~1.5m | Antenna edge into room |
| f1-rx-c | South wall center | ~1.5m | Antenna edge into room |

Keep boards 30cm from wall corners, 3m from the microwave, 50cm from LED fixtures and away from large metal surfaces. Measure the real positions and put them in `sensors.yaml`.

---

## 4. Known gaps before tracking can work

Found while moving the hub, not fixed yet:

- **Calibration is not connected to live packets.** The REST endpoints exist, but nothing feeds received packets into a calibration session, and the tracker never loads the fingerprint database. Until that is written, a person is always drawn at the center of the floor with 10% confidence.
- **One person is always shown** while packets arrive, even in an empty room.
- **64 subcarriers, not 114.** The router runs its 2.4 GHz channel 1 at 20 MHz, so the sender's frames are HT20 and each receiver reports 64 subcarriers; the firmware zero-fills the other 50 of the 114 the backend expects. Either set the router's 2.4 GHz to 40 MHz or teach the backend 64-subcarrier packets.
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
