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

## 2. When the boards arrive

Start with two ESP32-S3-DevKitC-1 (N16R8) boards: one sender and one receiver. Use a USB data cable, not a charge-only one.

### Once: install the ESP32 tools on this Mac

About 2.6 GB on disk.

```bash
mkdir -p ~/esp && cd ~/esp
git clone --depth 1 --branch v5.2.5 --recursive --shallow-submodules https://github.com/espressif/esp-idf.git
cd esp-idf && ./install.sh esp32s3
```

### Find the port

Plug in **one board at a time** (the port labelled UART, if there are two), then:

```bash
ls /dev/cu.usb*
```

Use the name it prints in place of `/dev/cu.usbserial-XXXX` below. It can change from board to board.

### Flash the sender, then the receiver

```bash
. ~/esp/esp-idf/export.sh
cd ~/PROJECTS/wifi-csi
firmware/flash-board.sh tx f1-tx   /dev/cu.usbserial-XXXX   # board 1, the sender
firmware/flash-board.sh rx f1-rx-a /dev/cu.usbserial-XXXX   # board 2, the receiver
```

Each run asks for the 2.4 GHz WiFi name and password, builds, flashes, and then shows the board's log. Leave the log with `Ctrl+]`. The receiver run also fetches the hub's address and the broker password over ssh, so there is nothing to type or copy for MQTT.

- **Channel:** the board follows the access point. If the 2.4 GHz network is not on channel 1, put `CSI_CHANNEL=6` (or 11) in front of the command.
- **If flashing fails:** try another cable, or hold BOOT while it connects.

### What to look for

| Board | Line in its log |
|---|---|
| Both | `WiFi connected`, then `MAC address: ...` (write it down) |
| Sender | `TX rate: ... pps` every 10 seconds |
| Receiver | `Connected to MQTT broker`, then `CSI stats: accepted=...` with a growing count |

A receiver warning `Expected 114 subcarriers` means the frames are not 40 MHz wide. Note it: the rest of the pipeline assumes 114.

Then check the hub:

```bash
# One heartbeat from the receiver (senders do not publish)
ssh jmini "/opt/homebrew/bin/mosquitto_sub -h 127.0.0.1 -t 'status/#' -v -C 1 -W 30"
# The receiver should be listed with "online": true
curl -s http://jmini.local:8770/api/sensors | python3 -m json.tool
```

The dashboard should change from **NO SENSORS** to **LIVE**.

### Record the MAC addresses

Put the real addresses into `backend/config/sensors.yaml` in place of the `aa:bb:cc:dd:...` placeholders, then run `deploy/mac/deploy-mac-hub.sh` again. This repo is public, so decide whether you want real MAC addresses in it before you commit that file; the deploy script does not need a commit.

### The other receivers

```bash
firmware/flash-board.sh rx f1-rx-b /dev/cu.usbserial-XXXX
firmware/flash-board.sh rx f1-rx-c /dev/cu.usbserial-XXXX
```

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
- [ ] One sender and one receiver flashed; dashboard says LIVE
- [ ] Two more receivers flashed
- [ ] Real MACs and measured positions in `sensors.yaml`
- [ ] Boards mounted
- [ ] Known gaps in section 4 closed
- [ ] Calibration walk completed
- [ ] Vitals benchmark run against real data (`python tools/vitals_benchmark.py`)
