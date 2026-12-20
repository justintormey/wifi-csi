"""Simulated or missing data must never look like live sensor data."""

from __future__ import annotations

import asyncio
import dataclasses
import time

import pytest

from backend.main import (
    SENSOR_TIMEOUT_S,
    FloorPipeline,
    Pipeline,
    SyntheticCSIGenerator,
    _load_config,
)

REAL_MAC = "12:34:56:78:9a:bc"


@pytest.fixture
def floor():
    return FloorPipeline(floor_id=1, house_config=_load_config("house.yaml"))


def _packets(count, rx_mac=None):
    gen = SyntheticCSIGenerator()
    for _ in range(count):
        pkt = gen.generate()
        yield dataclasses.replace(pkt, rx_mac=rx_mac) if rx_mac else pkt


def _feed(floor, count, rx_mac=None):
    for pkt in _packets(count, rx_mac):
        floor.process_packet(pkt)


def test_no_data_is_labelled_none(floor):
    frame = floor.build_tracking_frame()
    assert frame.source == "none"
    assert frame.people == []


def test_generated_packets_are_labelled_simulated(floor):
    _feed(floor, 20)
    assert floor.build_tracking_frame().source == "simulated"


def test_real_boards_are_labelled_live(floor):
    _feed(floor, 20, REAL_MAC)
    assert floor.build_tracking_frame().source == "live"


def test_real_data_clears_simulated_state(floor):
    _feed(floor, 50)
    _feed(floor, 1, REAL_MAC)
    assert floor.source == "live"
    assert floor._frame_count == 1


def test_simulated_packets_are_ignored_while_live(floor):
    _feed(floor, 10, REAL_MAC)
    _feed(floor, 10)
    assert floor.source == "live"
    assert floor._frame_count == 10


def test_stale_readings_are_dropped(floor):
    _feed(floor, 50)
    floor.reset_if_stale(time.time())
    assert floor.source == "simulated"

    floor.reset_if_stale(time.time() + SENSOR_TIMEOUT_S + 1)
    frame = floor.build_tracking_frame()
    assert frame.source == "none"
    assert frame.people == []
    assert floor._frame_count == 0


@pytest.mark.asyncio
async def test_no_simulator_fallback_when_sensors_go_quiet(monkeypatch):
    """The old pipeline switched itself to made-up data after 5 s of silence."""
    monkeypatch.setattr("backend.main.QUEUE_POLL_S", 0.02)
    monkeypatch.setattr("backend.main.SENSOR_TIMEOUT_S", 0.1)
    pipeline = Pipeline(_load_config("house.yaml"), {"mqtt": {}})
    queue = asyncio.Queue()

    def fake_start(loop=None):
        pipeline.mqtt_listener._queue = queue

    monkeypatch.setattr(pipeline.mqtt_listener, "start", fake_start)
    await pipeline.start()
    try:
        for pkt in _packets(5, REAL_MAC):
            queue.put_nowait(pkt)
        await asyncio.sleep(0.05)
        assert pipeline.floor_pipelines[1].source == "live"

        await asyncio.sleep(0.5)
        assert pipeline.simulate is False
        for fp in pipeline.floor_pipelines.values():
            assert fp.source == "none"
    finally:
        await pipeline.stop()
