"""Tests for the FastAPI application (REST endpoints + WebSocket)."""

import re
import asyncio
import time

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.collector.mqtt_listener import SensorMetrics
from backend.server.app import VERSION, app, _state


# ── Fixtures ────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _reset_state():
    """Reset application state before each test."""
    _state.start_time = time.time()
    _state.house_config = {
        "floors": {
            1: {
                "name": "Ground Floor",
                "tx_channel": 1,
                "dimensions": {"width_m": 15.0, "depth_m": 12.0, "height_m": 2.7},
                "rooms": [{"name": "Kitchen"}, {"name": "Living Room"}],
            },
            2: {
                "name": "Second Floor",
                "tx_channel": 6,
                "dimensions": {"width_m": 15.0, "depth_m": 12.0, "height_m": 2.7},
                "rooms": [{"name": "Bedroom"}],
            },
            3: {
                "name": "Third Floor",
                "tx_channel": 11,
                "dimensions": {"width_m": 12.0, "depth_m": 10.0, "height_m": 2.4},
                "rooms": [{"name": "Office"}],
            },
        }
    }
    _state.sensors_config = {
        "sensors": [
            {"mac": f"aa:bb:cc:dd:0{floor}:0{i}", "role": "rx" if i else "tx", "floor": floor}
            for floor in (1, 2, 3)
            for i in range(4)
        ]
    }
    _state.sensor_metrics = dict
    _state.calibrating = {1: False, 2: False, 3: False}
    _state.tracking_fps = 0.0
    yield


@pytest.fixture
def client():
    """Synchronous test client for REST endpoints."""
    return TestClient(app)


# ── GET /health ─────────────────────────────────────────────────


class TestHealth:
    def test_returns_ok(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert "uptime_s" in body

    def test_uptime_increases(self, client):
        _state.start_time = time.time() - 42.0
        resp = client.get("/health")
        assert resp.json()["uptime_s"] >= 42.0


# ── GET /api/status ─────────────────────────────────────────────


class TestSystemStatus:
    def test_returns_200(self, client):
        resp = client.get("/api/status")
        assert resp.status_code == 200

    def test_online_flag(self, client):
        body = client.get("/api/status").json()
        assert body["online"] is True

    def test_contains_sensors(self, client):
        body = client.get("/api/status").json()
        # 3 floors × (1 TX + 3 RX) = 12 sensors
        assert len(body["sensors"]) == 12

    def test_contains_calibration(self, client):
        body = client.get("/api/status").json()
        assert len(body["calibration"]) == 3
        floors = {c["floor"] for c in body["calibration"]}
        assert floors == {1, 2, 3}

    def test_active_connections_zero(self, client):
        body = client.get("/api/status").json()
        assert body["active_connections"] == 0


# ── GET /api/sensors ────────────────────────────────────────────


class TestSensors:
    def test_returns_list(self, client):
        resp = client.get("/api/sensors")
        assert resp.status_code == 200
        sensors = resp.json()
        assert isinstance(sensors, list)
        assert len(sensors) == 12

    def test_sensor_roles(self, client):
        sensors = client.get("/api/sensors").json()
        tx_count = sum(1 for s in sensors if s["role"] == "tx")
        rx_count = sum(1 for s in sensors if s["role"] == "rx")
        assert tx_count == 3  # 1 per floor
        assert rx_count == 9  # 3 per floor

    def test_sensor_fields(self, client):
        sensor = client.get("/api/sensors").json()[0]
        assert "mac" in sensor
        assert "floor" in sensor
        assert "online" in sensor
        assert "rssi" in sensor
        assert "packets_per_sec" in sensor

    def test_boards_never_heard_from_are_offline(self, client):
        for sensor in client.get("/api/sensors").json():
            assert sensor["online"] is False
            assert sensor["last_seen_s"] is None
            assert sensor["rssi"] is None
            assert sensor["packets_per_sec"] == 0.0

    def test_status_comes_from_received_packets(self, client):
        now = time.monotonic()
        live = SensorMetrics(rx_mac="aa:bb:cc:dd:01:01", floor_id=1, rssi=-52)
        quiet = SensorMetrics(rx_mac="aa:bb:cc:dd:01:02", floor_id=1, rssi=-60)
        unlisted = SensorMetrics(rx_mac="12:34:56:78:9a:bc", floor_id=2, rssi=-70)
        for m, age in ((live, 0), (quiet, 60), (unlisted, 0)):
            m.record_packet(now - age - 0.01)
            m.record_packet(now - age)
        _state.sensor_metrics = lambda: {m.rx_mac: m for m in (live, quiet, unlisted)}

        by_mac = {s["mac"]: s for s in client.get("/api/sensors").json()}
        assert len(by_mac) == 13
        assert by_mac[live.rx_mac]["online"] is True
        assert by_mac[live.rx_mac]["rssi"] == -52
        assert by_mac[quiet.rx_mac]["online"] is False
        assert by_mac[quiet.rx_mac]["packets_per_sec"] == 0.0
        assert by_mac[unlisted.rx_mac]["online"] is True
        assert by_mac[unlisted.rx_mac]["floor"] == 2


# ── Dashboard ───────────────────────────────────────────────────


class TestDashboard:
    def test_index_is_marked_live(self, client):
        for path in ("/", "/index.html"):
            resp = client.get(path)
            assert resp.status_code == 200
            assert '<meta name="csi-mode" content="live">' in resp.text
            assert f'<meta name="csi-version" content="{VERSION}">' in resp.text

    @pytest.mark.parametrize("page", ["/", "/editor.html", "/calibrate.html"])
    def test_scripts_and_styles_get_a_new_address_each_version(self, client, page):
        html = client.get(page).text
        assets = re.findall(r'(?:href|src)="([^"]*(?:css|js)/[^"]+)"', html)
        assert assets
        for url in assets:
            assert url.startswith(f"/v{VERSION}/")
            assert client.get(url).status_code == 200

    def test_assets_are_served(self, client):
        assert client.get("/js/app.js").status_code == 200

    def test_api_wins_over_the_dashboard_mount(self, client):
        assert client.get("/health").json()["version"] == VERSION


# ── GET /api/calibration/status ─────────────────────────────────


class TestCalibrationStatus:
    def test_returns_list(self, client):
        resp = client.get("/api/calibration/status")
        assert resp.status_code == 200
        cals = resp.json()
        assert len(cals) == 3

    def test_not_calibrated_by_default(self, client):
        cals = client.get("/api/calibration/status").json()
        for cal in cals:
            assert cal["is_calibrated"] is False
            assert cal["fingerprint_count"] == 0
            assert cal["coverage_pct"] == 0.0


# ── POST /api/calibration/start ─────────────────────────────────


class TestCalibrationStart:
    def test_start_calibration(self, client):
        resp = client.post(
            "/api/calibration/start",
            json={"floor": 1, "grid_resolution_m": 1.0, "frames_per_point": 300},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["floor"] == 1
        assert body["active"] is True
        assert body["total_points"] > 0

    def test_already_calibrating(self, client):
        client.post(
            "/api/calibration/start",
            json={"floor": 2, "grid_resolution_m": 1.0, "frames_per_point": 300},
        )
        resp = client.post(
            "/api/calibration/start",
            json={"floor": 2, "grid_resolution_m": 1.0, "frames_per_point": 300},
        )
        assert resp.status_code == 409
        assert "already in progress" in resp.json()["detail"]

    def test_invalid_floor(self, client):
        resp = client.post(
            "/api/calibration/start",
            json={"floor": 99},
        )
        # Pydantic validation may reject floor=99 (max 3) before reaching handler
        assert resp.status_code in (400, 422)


# ── WebSocket /ws/tracking ──────────────────────────────────────


class TestWebSocket:
    def test_connect_and_disconnect(self, client):
        with client.websocket_connect("/ws/tracking") as ws:
            assert _state.ws_manager.active_connections == 1
        # After context exit, disconnect fires
        assert _state.ws_manager.active_connections == 0

    def test_multiple_connections(self, client):
        with client.websocket_connect("/ws/tracking"):
            assert _state.ws_manager.active_connections == 1
            with client.websocket_connect("/ws/tracking"):
                assert _state.ws_manager.active_connections == 2
            assert _state.ws_manager.active_connections == 1

    def test_broadcast_reaches_client(self, client):
        """Verify broadcast sends data to connected client."""
        import asyncio

        with client.websocket_connect("/ws/tracking") as ws:
            frame_data = {
                "timestamp": time.time(),
                "floor": 1,
                "people": [],
                "occupancy_estimate": 0,
                "occupancy_confidence": 0.0,
                "zone_signal_quality": {},
            }
            # Run broadcast in the event loop
            loop = asyncio.new_event_loop()
            loop.run_until_complete(_state.ws_manager.broadcast(frame_data))
            loop.close()

            data = ws.receive_json()
            assert data["floor"] == 1
            assert data["people"] == []


# ── CORS ────────────────────────────────────────────────────────


class TestCORS:
    def test_cors_headers_present(self, client):
        resp = client.options(
            "/health",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert "access-control-allow-origin" in resp.headers


# ── Error handling ──────────────────────────────────────────────


class TestErrorHandling:
    def test_404_for_unknown_route(self, client):
        resp = client.get("/api/nonexistent")
        assert resp.status_code == 404
