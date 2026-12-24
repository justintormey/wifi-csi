# WiFi CSI People Tracking & Vital Signs

Real-time indoor people tracking and vital signs monitoring using WiFi Channel State Information (CSI). An experiment in finding people in a house from passive WiFi signal analysis.

> **Finished as a proof of concept (December 2026), no longer in active development.** It ran on one real floor with one sender and three receivers. It could place a person roughly, but not well enough to rely on. See [What we learned](#what-we-learned).

<!-- TODO: Add dashboard screenshot/GIF here -->
<!-- ![Dashboard](docs/assets/dashboard-screenshot.png) -->

## What It Does

WiFi signals are distorted by everything in their path — walls, furniture, and human bodies. This system measures those distortions (CSI) at 100Hz. The design goals were to:

- **Track people** room by room (tested on one floor: 2.3 m median error, right room about half the time)
- **Count occupants** per zone using Non-negative Matrix Factorization
- **Measure breathing rate** (not validated on real hardware) via 0.1–0.5Hz CSI amplitude oscillations
- **Estimate heart rate** (not validated on real hardware) when a person is stationary >30s
- **Visualize everything** on a sci-fi HUD dashboard with confidence-driven rendering

No cameras. No wearables. Just WiFi.

## How It Works

```
ESP32-S3 TX ──WiFi frames @ 100Hz──→ ESP32-S3 RX (CSI extraction)
                                          │
                                     MQTT publish (binary: ts|macs|rssi|114×I,Q)
                                          │
                                          ▼
                                 Mosquitto on the hub (a Mac or a Pi)
                                          │
                                          ▼
                              Python Signal Processing Pipeline
                                │                          │
                           Tracker                     Vitals
                           KNN + particle filter       Breathing: bandpass + FFT
                           → (x, y, floor)             Heart rate: CWT (Morlet)
                                │                          │
                                └──────────┬───────────────┘
                                           ▼
                                  FastAPI WebSocket @ 10Hz
                                           ▼
                                  Browser Dashboard (HUD)
```

**End-to-end latency:** ~30–50ms on local network.

### Key Algorithms

| Algorithm | Purpose | Method |
|-----------|---------|--------|
| **Phase Sanitization** | Remove clock offset artifacts | SpotFi linear fit subtraction |
| **Localization** | Position estimation | Fingerprint KNN (K=5, cosine distance) |
| **Trajectory Smoothing** | Reduce jitter | Particle filter (200 particles) |
| **Floor Detection** | Which floor is the person on | Cross-floor CSI energy comparison |
| **Occupancy** | Multi-person detection | NMF source separation |
| **Breathing** | Respiratory rate | Bandpass 0.1–0.5Hz → FFT peak |
| **Heart Rate** | Cardiac rate (conditional) | Bandpass 0.8–2Hz → CWT Morlet wavelet |

## Hardware Requirements

| Component | Qty | Per-Unit Cost | Purpose |
|-----------|-----|---------------|---------|
| ESP32-S3-DevKitC-1 (N16R8) | 4 (Phase 1) / 12 (full) | ~$8 | CSI extraction (1 TX + 3 RX per floor) |
| Hub: any always-on Mac | 1 | $0 if you have one | MQTT broker, Python backend, dashboard |
| Raspberry Pi 4 (4GB), optional | 0 or 1 | ~$80 | Hub, if you have no always-on Mac |
| USB-C cables + power supplies | Per board | ~$5 | Power delivery |
| Mounting hardware | Per board | ~$3 | Ceiling/wall mount |

**Phase 1 cost (single floor):** ~$65, or ~$153 with a Raspberry Pi
**Full system (3 floors):** ~$182, or ~$270 with a Raspberry Pi

Each floor uses a dedicated WiFi channel (1, 6, 11) to avoid interference. TX boards mount on the ceiling center; RX boards mount on walls/corners for triangulation.

See [`docs/hardware-bom.md`](docs/hardware-bom.md) for the complete bill of materials with links and mounting details.

## Quick Start

### 1. Clone and set up the backend

```bash
git clone https://github.com/justintormey/wifi-csi.git
cd wifi-csi
python3 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt
```

### 2. Run the backend (simulation mode)

```bash
python -m backend.main --simulate
```

This starts the FastAPI server with synthetic CSI data — no hardware needed.

### 3. View the dashboard

```bash
# Open http://localhost:8000
```

The backend serves the dashboard. The badge at the top says where the data comes from: LIVE (real boards), SIMULATED (test packets) or NO SENSORS. To see the built-in demo scenarios without a backend, serve the `dashboard/` folder with any static web server.

### 4. Flash firmware (when you have hardware)

```bash
# Builds on jmini (ESP-IDF v5.2.5 on /Volumes/jDrive/esp), flashes from this Mac.
firmware/flash-desk.sh   # ESP32-CAM sender + 3 XIAO ESP32-S3 receivers, one at a time
```

### 5. Deploy the hub

```bash
# To an always-on Mac, from your own machine:
deploy/mac/deploy-mac-hub.sh

# Or on a Raspberry Pi:
sudo bash deploy/setup-rpi.sh
```

The Mac script sets up Mosquitto with a board login, the backend and the dashboard as LaunchDaemons, LAN only. The Pi script installs Mosquitto, creates a Python venv, configures systemd auto-start, sets up mDNS (`csi-hub.local`), log rotation, and daily fingerprint backups.

See [`deploy/README.md`](deploy/README.md) for the full deployment guide.

## Project Structure

```
wifi-csi/
├── firmware/               # ESP-IDF (C) — ESP32-S3 CSI extraction + MQTT
│   └── main/               #   main.c, csi_handler, mqtt_client, config.h
├── backend/                # Python 3.9+ — Signal processing pipeline
│   ├── collector/          #   MQTT listener, binary packet deserializer
│   ├── processor/          #   Phase sanitizer, bandpass filter, subcarrier selector
│   ├── tracker/            #   KNN localization, particle filter, floor detection, occupancy
│   ├── vitals/             #   Breathing (FFT), heart rate (CWT), motion detection
│   ├── server/             #   FastAPI + WebSocket broadcast at 10Hz
│   ├── config/             #   house.yaml, sensors.yaml
│   └── tests/              #   440+ tests across 21 test files
├── dashboard/              # Vanilla JS — Sci-fi HUD web frontend
│   ├── css/                #   Dark theme, cyan/green glow, scanline effects
│   ├── js/                 #   App, simulator, WebSocket client, floor plans
│   └── assets/floorplans/  #   SVG floor plans (3 floors)
├── deploy/                 # Hub deployment (mac/ for a Mac, the rest for a Pi)
├── docs/                   # Architecture and hardware documentation
│   ├── architecture.md     #   System design, algorithms, data flow
│   └── hardware-bom.md     #   Bill of materials with costs and links
└── research/               # Research notes on CSI, signal processing, algorithms
```

## Configuration

**Backend** — Edit `backend/config/house.yaml` for your floor dimensions, room definitions, and stairwell zones. Edit `backend/config/sensors.yaml` for your board MAC addresses and positions.

**Firmware** — Use `idf.py menuconfig` to set board role (TX/RX), WiFi channel (1/6/11), floor ID, MQTT broker IP, and TX rate.

**Dashboard** — Edit `dashboard/js/config.js` for floor layout, room zones, and waypoint graph.

## What We Learned

Tested in December 2026 on one floor of a real house: one ESP32-CAM sender, three single-antenna ESP32-S3 receivers, and a calibration walk of 25 spots plus the empty floor.

**What worked**

- Real CSI packets from all three receivers, about 91 to 96 a second each, through to a live dashboard
- Rough position after calibration: 2.3 m median error and the right room 51% of the time (each spot tested against the others from the same walk, so slightly optimistic)
- Over-the-air firmware updates, calibration from a phone, and map editing in the browser

**What did not**

- **Calibration went stale fast.** The live signal had moved far from the recorded one within about an hour. The cause was not found.
- **It never showed more than one person,** even with several in the house.
- **Receiver gain flips** between two levels many times a second, which looks like movement or hides it. Normalizing each frame helps.
- **Boards depend on the WiFi channel.** They went offline together, probably because a mesh access point changed channel. 0.17.4 is meant to fix that but was never tested on a board. Use an access point with a fixed channel.
- Breathing, heart rate and multi-floor tracking were only tested with simulated data.

**Why we stopped:** better accuracy needs more boards in every room and repeated calibration walks, which is not practical in a lived-in home. If you pick this up, showing which area has movement is a more realistic goal than a dot on a map. For true positions, look at mmWave radar sensors.

## Running Tests

```bash
source .venv/bin/activate
pytest backend/tests/ -v
```

## Documentation

| Document | Description |
|----------|-------------|
| [`docs/installation.md`](docs/installation.md) | **Start here** — Full setup guide (Pi hub + ESP32 flashing) |
| [`docs/deployment-runbook.md`](docs/deployment-runbook.md) | Short checklist for the Mac hub and the first two boards |
| [`docs/architecture.md`](docs/architecture.md) | System architecture, algorithms, and data flow |
| [`docs/hardware-bom.md`](docs/hardware-bom.md) | Bill of materials, power delivery, board placement |
| [`docs/hardware-setup.md`](docs/hardware-setup.md) | Board placement, antenna orientation, interference mitigation, multi-floor deployment |
| [`docs/calibration-guide.md`](docs/calibration-guide.md) | Fingerprint calibration, per-floor procedure, stairwell zone calibration |
| [`dashboard/README.md`](dashboard/README.md) | Dashboard features, simulator API, WebSocket schema |
| [`firmware/README.md`](firmware/README.md) | Firmware build, flash, and configuration |
| [`deploy/README.md`](deploy/README.md) | Hub deployment and service management (Mac or Pi) |

## Contributing

This project is finished and not actively maintained. Forks are welcome.

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/your-feature`)
3. Run the test suite (`pytest backend/tests/ -v`)
4. Submit a pull request

## References

- [ESP32 CSI Documentation](https://docs.espressif.com/projects/esp-idf/en/latest/esp32s3/api-guides/wifi.html#wi-fi-channel-state-information)
- [SpotFi: Decimeter Level Localization Using WiFi](https://web.stanford.edu/~skatti/pubs/sigcomm15-spotfi.pdf) — Phase sanitization algorithm
- [WiFi CSI-based Vital Signs Monitoring](https://ieeexplore.ieee.org/document/9296754) — Breathing and heart rate extraction from CSI

## License

This project is licensed under the [MIT License](LICENSE).
