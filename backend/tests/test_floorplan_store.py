"""Tests for saving editor changes back into the hub's floor plan files."""

from pathlib import Path

import pytest
import yaml
from starlette.testclient import TestClient

from backend.server import app as app_module
from backend.server.floorplan_store import (
    FloorplanError,
    check_svg,
    replace_floor_rooms,
    update_sensor_positions,
)

REPO = Path(__file__).resolve().parent.parent.parent

CONFIG_JS = """export const CONFIG = {
  floors: [
    {
      id: 1,
      name: 'One',
      rooms: {
        kitchen: { x: 0, y: 0, w: 4, h: 3, label: 'Kitchen' },
      },
      waypoints: {
        a: { x: 1, y: 1, connections: [] },
      },
    },
    {
      id: 2,
      name: 'Two',
      rooms: {
        loft: { x: 0, y: 0, w: 5, h: 5, label: 'Loft' },
      },
    },
  ],
};
"""

SENSORS_YAML = """# header comment
sensors:
  - mac: "aa:bb:cc:dd:ee:01"
    role: tx
    floor: 1
    position:
      x: 1.0    # hallway ceiling
      y: 2.0
    label: "TX"

  - mac: "aa:bb:cc:dd:ee:02"
    role: rx
    floor: 1
    position:
      x: 3.0
      y: 4.0
"""


class TestReplaceFloorRooms:
    def test_replaces_only_that_floor(self):
        out = replace_floor_rooms(
            CONFIG_JS, 1,
            [{"key": "parlor", "label": "Parlor", "x": 0.5, "y": 0.25, "w": 3.75, "h": 5.5}],
        )
        assert "parlor: { x: 0.5, y: 0.25, w: 3.75, h: 5.5, label: 'Parlor' }," in out
        assert "kitchen" not in out
        assert "loft: { x: 0, y: 0, w: 5, h: 5, label: 'Loft' }" in out
        assert "waypoints: {\n        a:" in out

    def test_second_floor(self):
        out = replace_floor_rooms(CONFIG_JS, 2, [{"key": "den", "x": 1, "y": 1, "w": 2, "h": 2}])
        assert "den: { x: 1, y: 1, w: 2, h: 2, label: 'Den' }," in out
        assert "kitchen: { x: 0" in out

    def test_escapes_quotes_in_labels(self):
        out = replace_floor_rooms(
            CONFIG_JS, 1, [{"key": "kids", "label": "Kid's Room", "x": 0, "y": 0, "w": 1, "h": 1}]
        )
        assert "label: 'Kid\\'s Room'" in out

    @pytest.mark.parametrize("key", ["bad key", "1st", "a-b", "x'}"])
    def test_rejects_bad_keys(self, key):
        with pytest.raises(FloorplanError):
            replace_floor_rooms(CONFIG_JS, 1, [{"key": key, "x": 0, "y": 0, "w": 1, "h": 1}])

    def test_rejects_duplicate_keys(self):
        room = {"key": "a", "x": 0, "y": 0, "w": 1, "h": 1}
        with pytest.raises(FloorplanError):
            replace_floor_rooms(CONFIG_JS, 1, [room, room])

    def test_unknown_floor(self):
        with pytest.raises(FloorplanError):
            replace_floor_rooms(CONFIG_JS, 3, [])

    def test_real_config_round_trips(self):
        text = (REPO / "dashboard" / "js" / "config.js").read_text()
        out = replace_floor_rooms(text, 1, [{"key": "only", "x": 1, "y": 1, "w": 1, "h": 1}])
        assert out.count("rooms: {") == text.count("rooms: {")
        assert "only: { x: 1, y: 1, w: 1, h: 1, label: 'Only' }" in out


class TestUpdateSensorPositions:
    def test_moves_one_board_and_keeps_comments(self):
        out = update_sensor_positions(SENSORS_YAML, {"AA:BB:CC:DD:EE:02": (7.25, 0.3)})
        assert "# header comment" in out
        assert "x: 1.0    # hallway ceiling" in out
        data = yaml.safe_load(out)["sensors"]
        assert data[0]["position"] == {"x": 1.0, "y": 2.0}
        assert data[1]["position"] == {"x": 7.25, "y": 0.3}

    def test_keeps_trailing_comment_on_moved_line(self):
        out = update_sensor_positions(SENSORS_YAML, {"aa:bb:cc:dd:ee:01": (9, 8)})
        assert "x: 9    # hallway ceiling" in out

    def test_unknown_mac_raises(self):
        with pytest.raises(FloorplanError):
            update_sensor_positions(SENSORS_YAML, {"aa:bb:cc:dd:ee:99": (1, 1)})


class TestCheckSvg:
    def test_sets_floor_number(self):
        out = check_svg('<svg data-floor="1"><g/></svg>', 3)
        assert 'data-floor="3"' in out

    @pytest.mark.parametrize("svg", [
        "<div/>",
        '<svg><script>alert(1)</script></svg>',
        '<svg><rect onclick="x()"/></svg>',
        "<svg>" + "x" * 600_000 + "</svg>",
    ])
    def test_rejects(self, svg):
        with pytest.raises(FloorplanError):
            check_svg(svg, 1)


class TestSaveEndpoint:
    @pytest.fixture
    def hub(self, tmp_path, monkeypatch):
        dash = tmp_path / "dashboard"
        (dash / "assets" / "floorplans").mkdir(parents=True)
        (dash / "js").mkdir()
        (dash / "js" / "config.js").write_text(CONFIG_JS)
        (dash / "assets" / "floorplans" / "floor1.svg").write_text("<svg/>")
        cfg = tmp_path / "backend" / "config"
        cfg.mkdir(parents=True)
        (cfg / "sensors.yaml").write_text(SENSORS_YAML)
        monkeypatch.setattr(app_module, "DASHBOARD_DIR", dash)
        monkeypatch.setattr(app_module, "CONFIG_DIR", cfg)
        monkeypatch.setattr(app_module._state, "sensors_config", yaml.safe_load(SENSORS_YAML))
        monkeypatch.setattr(app_module._state, "sensor_metrics", dict)
        return tmp_path

    def body(self, **over):
        b = {
            "svg": '<svg data-floor="1"><g class="rooms"/></svg>',
            "rooms": [{"key": "parlor", "label": "Parlor", "x": 0, "y": 0, "w": 4, "h": 5}],
            "sensors": [{"mac": "aa:bb:cc:dd:ee:02", "x": 6.5, "y": 1.2}],
        }
        b.update(over)
        return b

    def test_saves_all_three_files(self, hub):
        client = TestClient(app_module.app)
        resp = client.put("/api/floorplan/1", json=self.body())
        assert resp.status_code == 200, resp.text
        assert (hub / "dashboard/assets/floorplans/floor1.svg").read_text().startswith('<svg data-floor="1">')
        assert "parlor: { x: 0" in (hub / "dashboard/js/config.js").read_text()
        saved = yaml.safe_load((hub / "backend/config/sensors.yaml").read_text())
        assert saved["sensors"][1]["position"] == {"x": 6.5, "y": 1.2}

        listed = {s["mac"]: s for s in client.get("/api/sensors").json()}
        assert (listed["aa:bb:cc:dd:ee:02"]["x"], listed["aa:bb:cc:dd:ee:02"]["y"]) == (6.5, 1.2)
        assert listed["aa:bb:cc:dd:ee:01"]["label"] == "TX"

    def test_unknown_board_writes_nothing(self, hub):
        client = TestClient(app_module.app)
        resp = client.put("/api/floorplan/1", json=self.body(
            sensors=[{"mac": "aa:bb:cc:dd:ee:99", "x": 1, "y": 1}]))
        assert resp.status_code == 400
        assert (hub / "dashboard/assets/floorplans/floor1.svg").read_text() == "<svg/>"

    def test_bad_room_writes_nothing(self, hub):
        client = TestClient(app_module.app)
        resp = client.put("/api/floorplan/1", json=self.body(
            rooms=[{"key": "bad key", "x": 0, "y": 0, "w": 1, "h": 1}]))
        assert resp.status_code == 400
        assert (hub / "dashboard/assets/floorplans/floor1.svg").read_text() == "<svg/>"
        assert "kitchen" in (hub / "dashboard/js/config.js").read_text()

    def test_unknown_floor(self, hub):
        resp = TestClient(app_module.app).put("/api/floorplan/7", json=self.body())
        assert resp.status_code == 404
