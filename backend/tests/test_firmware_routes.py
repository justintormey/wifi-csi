"""Tests for the over-the-air firmware manifest and board check-ins."""

import json

import pytest
from starlette.testclient import TestClient

from backend.server import app as app_module


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "FIRMWARE_DIR", tmp_path)
    monkeypatch.setattr(app_module._state, "firmware_checkins", {})
    return TestClient(app_module.app), tmp_path


def test_empty_manifest_when_nothing_published(client):
    c, _ = client
    assert c.get("/firmware/manifest.json").json() == {}


def test_manifest_and_checkin(client):
    c, fw = client
    manifest = {"rx-esp32s3": {"version": "0.15.0", "file": "rx-esp32s3.bin"}}
    (fw / "manifest.json").write_text(json.dumps(manifest))
    resp = c.get("/firmware/manifest.json", params={
        "board": "f1-rx-a", "mac": "AA:BB:CC:DD:EE:01", "key": "rx-esp32s3", "version": "0.14.9"})
    assert resp.json() == manifest

    status = c.get("/api/firmware").json()
    assert status["published"] == manifest
    board = status["boards"]["aa:bb:cc:dd:ee:01"]
    assert (board["board"], board["version"], board["key"]) == ("f1-rx-a", "0.14.9", "rx-esp32s3")
    assert board["seconds_ago"] >= 0
