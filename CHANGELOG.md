# Changelog

This project follows [Semantic Versioning](https://semver.org/).

## [0.17.4] - 2026-12-23

### Fixed
- Boards can follow their access point to another channel. Firmware 0.11.0 limited boards to one channel, ESP-IDF kept that limit in flash, and later firmware never cleared it. Boards now set the allowed channels on every start.

## [0.17.3] - 2026-12-22

### Fixed
- "Stationary" showed even while people moved. The boards' gain flips between two settings 2x apart many times a second, and that hid real movement. Movement now ignores gain and is judged against each receiver's own quiet level.
- "Stationary" also resets when the estimated position wanders more than 1 m.
- The dot no longer wanders when the readings match no recorded spot. The dashboard says "Position unknown" instead, and confidence that someone is here is capped at 50%.

## [0.17.2] - 2026-12-22

### Fixed
- After an update, a browser could keep using styles or scripts it saved weeks earlier. The hub now serves them from a new address for each version.

## [0.17.1] - 2026-12-22

### Added
- The dashboard footer shows the version the page was loaded as. If the hub has been updated since, it turns amber and offers a reload (click it).

## [0.17.0] - 2026-12-22

Better positions from the same calibration walk, and a map that respects walls.

### Added
- `dashboard/js/walls.js`: on hub data, a person's dot stays inside rooms and changes rooms only along the floor's doorway waypoints, at walking pace (faster on long routes). If the waypoints have no route, the dot jumps and its trail restarts instead of crossing a wall.

### Changed
- Live matching compares each receiver's signal in 8 bands, scaled by how much each band varies over the calibration, and averages the 5 nearest recordings. Leaving out one spot at a time on the first real walk (25 spots), median error went from 3.2 m to 2.3 m and the right room from 37% to 51%. Saved calibrations are reused; no new walk is needed.
- Confidence now also drops when the nearest recordings are far apart.
- The circle around a person mirrors confidence: 0.5 m at 100%, about 4.5 m at 10%.

## [0.16.0] - 2026-12-22

Live data no longer makes things up, and floors can be calibrated from a phone.

### Added
- Calibration walk page, `/calibrate.html` on the hub. Tap where you stand, press Record spot, stand still 10 s; record the empty floor once. Shows spots per room (aim for 3), which receivers are sending, and whether tracking is on.
- `backend/tracker/live_fingerprint.py`: keeps each receiver's packets apart, turns 2-second windows into fingerprints (per-subcarrier mean amplitude over the receiver's level), finds the nearest recorded spots, and tells presence from the empty-floor recording. Calibrations are saved per floor in the hub's `data/calibration/` (gitignored: real positions).
- `GET /api/fingerprints/<floor>`, `POST .../record` (spot or empty, with a delay), `POST .../record/cancel`, `DELETE .../spots/<id>`, `DELETE /api/fingerprints/<floor>`.
- Tracking frames carry `status` (`uncalibrated`, `recording`, `receiver_missing`, `tracking`, or the source for simulated and empty data), `presence`, and `missing_receivers`.

### Changed
- Live packets no longer feed the made-up path. Before calibration, a live floor shows no people, no occupancy count, no breathing and no signal bars; it says "not calibrated" and links to the calibration page. Once calibrated it shows at most one person ("someone here" or "nobody here"), because three links cannot count people.
- Breathing on live data runs per receiver at that receiver's measured packet rate, shows only after 20 s standing still, and only above 40% confidence. Heart rate stays hidden on live data.
- The dashboard's Signal Quality panel shows calibration coverage per room on live data (spots out of 3).
- Positions up to 30 m are valid (the house is 24.7 m long; the limit was 16 m).

### Unchanged
- Simulated data still runs the old demo path, and the old grid-calibration endpoints (`/api/calibration/...`) are left as they were.

## [0.15.0] - 2026-12-22

Boards update their firmware over WiFi from the hub. One more USB flash installs this; after it, no more.

### Added
- Firmware: over-the-air updates (`main/ota_update.c`). Boards check `http://<hub>:8770/firmware/manifest.json` 20 s after boot and every 3 minutes, install a different version into the second app slot and reboot. The bootloader rolls back an image that crashes or never joins WiFi, and that version is not tried again.
- Firmware: two-slot partition table (`partitions.csv`) and bootloader rollback.
- Firmware: WiFi, floor, broker and board settings live in NVS (`main/board_config.c`). USB flashes save them; OTA images carry none, so one image per role fits every board and no secrets go to the build host.
- `firmware/ota-publish.sh` builds the `rx-esp32s3` and `tx-esp32` images on jmini and publishes them; `CSI_FW_VERSION` sets a test version.
- Hub: `/firmware/` serves the images, `/firmware/manifest.json` records each board's check-in, `GET /api/firmware` lists published versions and what each board runs.
- Receivers' MQTT status messages include `fw`, the running version.

### Fixed
- Receivers sent 478-byte packets with 114 mixed-up subcarriers (20 of them zero) on 20 MHz channels. With L-LTF and HT-LTF both on, an HT20 frame's CSI is 256 values (L-LTF, then HT-LTF), not 128; the 52 subcarriers now come from the HT-LTF half. Checked on f1-rx-a: 230-byte packets, all 52 carrying signal.
- The WiFi watchdog started only after the first connection, so a board that never connected (wrong password, missing AP) hung instead of restarting. It now runs from boot. Found by the OTA rollback test.

### Changed
- `flash-board.sh` sets the update URL for every board, sender included.

## [0.14.0] - 2026-12-22

The editor page edits the floor the dashboard shows and saves it to the hub.

### Added
- Editor: Floor picker with Load from hub and Save to hub. A floor loads as the dashboard shows it: the drawn plan is a fixed background, and rooms, labels and boards are editable. Boards come from `/api/sensors` with their names and positions.
- Editor: drag to move anything in Select mode.
- `PUT /api/floorplan/<floor>` saves the floor's SVG, its room boxes in `dashboard/js/config.js` and board positions in `backend/config/sensors.yaml` (text edits; comments stay). It checks everything before writing anything.
- `/api/sensors` includes each board's label and x/y from `sensors.yaml`.

### Changed
- The editor starts from the hub's floor 1, not an old drawing kept in the browser. Unsaved edits are still restored.
- The hub tells browsers to revalidate `.svg`, `.js`, `.css` and `.html` files, so a saved plan shows up on reload.
- `deploy-mac-hub.sh` first copies back any hub overlay file newer than the local one, so a deploy keeps edits made in the editor.

## [0.13.0] - 2026-12-21

The hub can show the real house while this public repo keeps placeholder plans.

### Added
- `deploy/mac/deploy-mac-hub.sh` copies a gitignored `.local/overlay/` (same paths as the repo) onto the hub after the code, so house-specific files (real floor plan SVGs, `dashboard/js/config.js` room geometry, `house.yaml`, `sensors.yaml` positions) replace the placeholders there and never reach GitHub. An overlay file replaces the repo file wholesale: after changing a file the overlay also holds, change the overlay copy too.

## [0.12.0] - 2026-12-21

Runs at 20 MHz on purpose, and each floor's boards share one access point.

### Changed (breaking)
- Receivers send the 52 HT20 data subcarriers (-26..-1, 1..26, in frequency order) in a 230-byte packet instead of padding 64 raw values with 50 zeros to 114. The backend accepts 52 or 114 subcarriers, decided by payload length. Older backends reject the 230-byte packets.
- Boards pin the floor's access point by BSSID (`CSI_WIFI_BSSID`) and follow it to any channel, since eero moves its nodes between channels on its own. Without a BSSID they still scan only `CSI_WIFI_CHANNEL`. Real BSSIDs go in the gitignored `.local/flash.env`, which `flash-desk.sh` reads, along with the WiFi name.

### Decided
- No 40 MHz on 2.4 GHz: the eeros fix 2.4 GHz at 20 MHz with nodes on channels 1, 6 and 11, and the router's own 40 MHz setting falls back to 20 MHz beside them. Forcing 40 MHz would overlap two eero channels for every 2.4 GHz device in the house.
- Floor 1 placement plan: sender on the hallway ceiling at the dining room doorway, receivers in the parlor NW corner, on the family room east wall, and in the office SW corner. The garage is out. Runbook section 3 has the details.

## [0.11.0] - 2026-12-21

First real boards. Floor 1 runs on boards already on hand: an ESP32-CAM sender and three Seeed XIAO ESP32-S3 receivers. All three receivers publish live CSI to the hub on jmini at about 95 packets a second each.

### Changed (breaking)
- The sender broadcasts ESP-NOW frames at an 802.11n rate (MCS0) instead of UDP packets. UDP between two stations goes through the access point, so receivers measured the AP, and the AP resends broadcasts at a legacy rate. ESP-NOW goes straight from sender to receivers. A sender on older firmware is not heard by these receivers.
- Receivers keep CSI only from the sender: they learn its MAC from its first frame and drop everything else (AP beacons, phones, neighbours). Nothing is published until a sender is heard.
- Boards scan only their floor's channel and join the strongest AP on it, so a mesh router cannot split a floor's boards across nodes.
- `flash-board.sh` builds on jmini over ssh (ESP-IDF v5.2.5 on `/Volumes/jDrive/esp`) and flashes from this Mac with esptool from `.venv-flash/`. `BUILD_HOST=local` keeps the old local build. The port can be `auto`.
- Removed the TX target IP and UDP port settings.

### Added
- `esp32` build target for the ESP32-CAM sender (4 MB flash, LED on GPIO 33; the GPIO 4 flash LED is never used). Per-target settings in `sdkconfig.defaults.esp32` and `sdkconfig.defaults.esp32s3`.
- XIAO ESP32-S3 receivers: 8 MB flash, logs over the USB-C port (USB Serial/JTAG), LED on GPIO 21.
- Status LED can be active low or off (`-1`).
- `firmware/flash-desk.sh`: flashes the sender and three receivers one at a time, asking for the WiFi once.
- The firmware reports the repo version at boot.
- Real floor 1 MACs in `sensors.yaml`.

### Fixed
- WiFi modem sleep is off on all boards; a sleeping receiver misses most of the 100 Hz frames.
- PSRAM is off: the firmware never used it, and a board without it would fail at boot.

### Known
- The router's 2.4 GHz channel is 20 MHz wide, so frames are HT20 and receivers report 64 subcarriers; the other 50 of the 114 the backend expects are zero.
- Positions and occupancy shown while packets arrive are not real yet: calibration is not wired to live packets (unchanged from 0.9.0).

## [0.10.0] - 2026-12-21

### Added
- Zero-crossing breathing-rate fallback in `backend/vitals/breathing.py`. When the FFT path rejects a window (low SNR, poor concentration, no peak in range, degenerate spectrum), a hysteresis-gated zero-crossing count is used on the same bandpassed waveform. Produces a reading where there was silence; marked distinctly.
- `BreathingResult.method: str` field (default `"fft"`). Set to `"zero_crossing"` on fallback readings so consumers can tell them from confident FFT readings. Backward-compatible (default value).

## [0.9.0] - 2026-12-20

The hub runs on an always-on Mac. A Raspberry Pi is optional.

### Added
- `deploy/mac/`: one script sets up Mosquitto, the backend and the dashboard as LaunchDaemons, LAN only, with a board login on the broker.
- The backend serves the dashboard at `/`, and `/health` reports the version.
- Every tracking frame has a `source`: `live`, `simulated` or `none`. The dashboard shows it as LIVE, SIMULATED or NO SENSORS.
- `tools/csi_simulator.py`: publishes made-up packets to a hub, always labelled as simulated.
- `firmware/flash-board.sh`: builds and flashes one board. Compiled for both roles; never run against a real board.
- Firmware options for an MQTT username and password.

### Changed (breaking)
- The backend no longer switches to made-up data when sensors go quiet. Use `--simulate` to ask for it.
- `/api/sensors` lists the boards in `sensors.yaml` with their real state. `last_seen_s` and `rssi` can be null. It used to report 12 boards as online that were never heard.
- The dashboard served by the backend never falls back to its demo.
- Readings are cleared after 5 seconds without packets.

### Fixed
- Firmware published floor 1 as `csi/0/...`; it now uses `csi/1/...` as the backend and docs expect.
- Breathing is estimated once per second, not on every packet. Three receivers at 100 packets a second used to overload the hub.

## [0.8.2] - 2026-12-01

Privacy cleanup of the public repo.

- Rewrote the full git history to remove the home street address from config comments, the dashboard README and commit messages. Those lines now say "the house".
- Replaced the real floor plan SVGs (`dashboard/assets/floorplans/floor1-3.svg`) with the original placeholder drawings in every commit. Zone labels and room geometry in `house.yaml` and `config.js` are unchanged, so the placeholder art no longer lines up exactly with the zone overlay. Custom floor plans stay local; see `docs/custom-floor-plans.md`.
- Commit SHAs changed for the whole history; tags v0.8.0 and v0.8.1 were moved to the rewritten commits.

## [0.8.1] - 2026-08-28

Pre-deployment firmware hardening (RuView backlog items 1 and 2).

- Added compile-time guard in `firmware/main/csi_handler.c`: build now fails with a clear `#error` if `CONFIG_ESP_WIFI_CSI_ENABLED` is missing from sdkconfig, instead of producing firmware that boots but never receives CSI callbacks. Verified both ways in the ESP-IDF v5.2 container: clean build with the option set, hard failure at the guard with it stripped.
- Confirmed the send-rate limiter (RuView item 2) was already implemented: the CSI callback is capped at 100Hz and never touches the network; a ring buffer plus a dedicated FreeRTOS publish task already isolates lwIP from callback bursts. No change needed.
- Added `firmware/.gitignore` for generated build artifacts (`build/`, `sdkconfig`).

## [0.8.0] - 2026-08-18

SemVer baseline established.

- 2026-03-15 through 2026-03-19: intensive build sprint — firmware (ESP32-S3 CSI extraction, STA mode, HT40), backend (phase sanitization, KNN localization, particle filter, floor detection, NMF occupancy, breathing/heart-rate vitals), and dashboard (sci-fi HUD, simulator, floor plans, calibration UI) all built out with 653 passing tests
- 2026-03-19: RPi deployment tooling (Mosquitto, systemd, mDNS) and S3/CloudFront dashboard deploy infrastructure added
- 2026-04-12: MIT license added; RuView competitive/technique research completed (half-bakery #60)
- Status: software feature-complete for Phase 1 (single floor) but never validated against real hardware or live CSI data — everything to date has run against synthetic/simulated data; hardware deployment is the remaining blocker before a 1.0 release
