"""Calibration walk and live tracker, on a made-up room with three receivers."""

from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.collector.csi_packet import CsiPacket
from backend.main import FloorPipeline, _load_config
from backend.server import app as app_module
from backend.tracker.live_fingerprint import (
    EMPTY_SECONDS,
    SPOT_SECONDS,
    CalibrationStore,
    FingerprintService,
    FloorTracker,
)

RX = ["02:00:00:00:00:01", "02:00:00:00:00:02", "02:00:00:00:00:03"]
RATE = 50.0  # packets a second per receiver
SPOTS = [(2.0, 2.0), (8.0, 2.0), (2.0, 7.0), (8.0, 7.0)]


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class Room:
    """Each receiver sees a fixed multipath shape; a person adds a bump that
    depends smoothly on where they stand."""

    def __init__(self, seed: int = 1) -> None:
        rng = np.random.default_rng(seed)
        self.base = {m: 40 + 10 * rng.random(52) for m in RX}
        self.bumps = {m: rng.normal(0, 1, (3, 52)) for m in RX}
        self.rng = np.random.default_rng(seed + 1)

    def amplitude(self, mac: str, person: tuple[float, float] | None) -> np.ndarray:
        amp = self.base[mac].copy()
        if person is not None:
            x, y = person
            b = self.bumps[mac]
            amp += 6 * (np.sin(x / 3) * b[0] + np.cos(y / 3) * b[1] + 0.5 * b[2])
        return amp + self.rng.normal(0, 0.3, 52)


def feed(tracker: FloorTracker, clock: Clock, room: Room, seconds: float, person, macs=RX):
    steps = int(seconds * RATE)
    for _ in range(steps):
        clock.t += 1.0 / RATE
        for mac in macs:
            tracker.add(clock.t, mac, room.amplitude(mac, person))


def run(tracker, clock, room, seconds, person, macs=RX):
    """Feed packets and ask for the state 10 times a second, like the hub does."""
    st = None
    for _ in range(int(seconds * 10)):
        feed(tracker, clock, room, 0.1, person, macs)
        st = tracker.state()
    return st


def calibrate(tracker, clock, room):
    tracker.start_recording("empty", None, None, delay_s=0)
    feed(tracker, clock, room, EMPTY_SECONDS + 0.5, None)
    assert tracker.recording.state == "done", tracker.recording.message
    for x, y in SPOTS:
        tracker.start_recording("spot", x, y, delay_s=1)
        feed(tracker, clock, room, 1 + SPOT_SECONDS + 0.5, (x, y))
        assert tracker.recording.state == "done", tracker.recording.message


@pytest.fixture
def setup(tmp_path):
    clock = Clock()
    room = Room()
    tracker = FloorTracker(1, CalibrationStore(tmp_path), clock)
    return tracker, clock, room, tmp_path


def test_uncalibrated_floor_says_so(setup):
    tracker, clock, room, _ = setup
    feed(tracker, clock, room, 3, (2.0, 2.0))
    st = tracker.state()
    assert st.status == "uncalibrated"
    assert st.location is None


def test_finds_the_spot_someone_stands_on(setup):
    tracker, clock, room, _ = setup
    calibrate(tracker, clock, room)
    assert tracker.model is not None
    assert tracker.model.presence_separable

    st = run(tracker, clock, room, 5, (8.0, 7.0))
    assert st.status == "tracking"
    assert st.present
    assert np.hypot(st.location.x - 8.0, st.location.y - 7.0) < 1.5


def test_empty_floor_shows_nobody(setup):
    tracker, clock, room, _ = setup
    calibrate(tracker, clock, room)
    assert run(tracker, clock, room, 4, (2.0, 2.0)).present
    st = run(tracker, clock, room, 3, None)
    assert st.present  # holds for a few seconds before saying the floor is empty
    st = run(tracker, clock, room, 5, None)
    assert st.status == "tracking"
    assert not st.present
    assert st.location is None


class FlippingRoom(Room):
    """Boards whose gain flips between two settings 2x apart, like the real
    ones, and a person who can walk about."""

    walking = False

    def amplitude(self, mac, person):
        amp = super().amplitude(mac, person)
        if self.walking:
            amp = amp * (1 + 0.15 * self.rng.normal(0, 1, 52))
        return amp * self.rng.choice([1.0, 2.0])


def test_movement_shows_through_gain_flips(tmp_path):
    clock, room = Clock(), FlippingRoom()
    tracker = FloorTracker(1, CalibrationStore(tmp_path), clock)
    calibrate(tracker, clock, room)
    st = run(tracker, clock, room, 45, (8.0, 7.0))
    assert not st.moving
    assert st.stationary_s > 5
    room.walking = True
    st = run(tracker, clock, room, 3, (8.0, 7.0))
    assert st.moving
    assert st.stationary_s == 0


def test_no_position_when_readings_match_no_spot(setup):
    tracker, clock, room, _ = setup
    calibrate(tracker, clock, room)
    assert run(tracker, clock, room, 5, (8.0, 7.0)).location is not None
    for mac in RX:  # the links change, as when furniture or a board moves
        room.base[mac] = room.base[mac] * np.linspace(1.6, 0.4, 52)
    st = run(tracker, clock, room, 12, (8.0, 7.0))
    assert st.present
    assert st.location is None
    assert st.presence_confidence <= 0.5


def test_missing_receiver_stops_tracking(setup):
    tracker, clock, room, _ = setup
    calibrate(tracker, clock, room)
    feed(tracker, clock, room, 3, (2.0, 2.0), macs=RX[:2])
    st = tracker.state()
    assert st.status == "receiver_missing"
    assert st.missing == [RX[2]]


def test_receiver_change_fails_the_recording(setup):
    tracker, clock, room, _ = setup
    calibrate(tracker, clock, room)
    tracker.start_recording("spot", 5, 5, delay_s=0)
    feed(tracker, clock, room, SPOT_SECONDS + 0.5, (5.0, 5.0), macs=RX[:2])
    assert tracker.recording.state == "failed"
    assert RX[2] in tracker.recording.message
    assert len(tracker.cal.spots) == len(SPOTS)


def test_calibration_survives_a_restart_and_spots_can_be_deleted(setup):
    tracker, clock, room, tmp_path = setup
    calibrate(tracker, clock, room)
    again = FloorTracker(1, CalibrationStore(tmp_path), clock)
    assert [s.id for s in again.cal.spots] == [s.id for s in tracker.cal.spots]
    assert again.model is not None

    assert again.delete_spot(again.cal.spots[0].id)
    assert again.delete_spot(again.cal.spots[0].id)
    assert again.model is None  # two spots left, below the minimum
    assert not again.delete_spot("nope")


def test_one_recording_at_a_time(setup):
    tracker, _, _, _ = setup
    tracker.start_recording("empty", None, None, 10)
    with pytest.raises(RuntimeError):
        tracker.start_recording("spot", 1, 1, 0)
    assert tracker.cancel_recording()
    tracker.start_recording("spot", 1, 1, 0)


def test_live_frame_has_no_made_up_people(setup):
    tracker, clock, room, _ = setup
    floor = FloorPipeline(1, _load_config("house.yaml"), tracker=tracker)
    pkt = CsiPacket(timestamp_us=1, tx_mac="02:00:00:00:00:00", rx_mac=RX[0], rssi=-50,
                    floor_id=0, iq_pairs=[10, 0] * 52)
    for _ in range(300):
        floor.process_packet(pkt)
    frame = floor.build_tracking_frame()
    assert frame.source == "live"
    assert frame.status == "uncalibrated"
    assert frame.people == []
    assert frame.occupancy_estimate == 0
    assert frame.zone_signal_quality == {}


def test_record_endpoints(tmp_path, monkeypatch):
    service = FingerprintService([1], tmp_path)
    monkeypatch.setattr(app_module._state, "fingerprints", service)
    client = TestClient(app_module.app)

    r = client.get("/api/fingerprints/1")
    assert r.status_code == 200
    assert r.json()["ready"] is False
    assert client.get("/api/fingerprints/9").status_code == 404

    r = client.post("/api/fingerprints/1/record", json={"kind": "spot", "x": 3, "y": 4, "delay_s": 30})
    assert r.status_code == 200
    assert r.json()["recording"]["state"] == "waiting"
    r = client.post("/api/fingerprints/1/record", json={"kind": "empty"})
    assert r.status_code == 409
    r = client.post("/api/fingerprints/1/record/cancel")
    assert r.json()["recording"]["state"] == "cancelled"
    r = client.post("/api/fingerprints/1/record", json={"kind": "spot"})
    assert r.status_code == 400
    assert client.delete("/api/fingerprints/1/spots/nope").status_code == 404
    assert client.delete("/api/fingerprints/1").status_code == 200
