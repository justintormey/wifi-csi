"""Pydantic models for the WiFi CSI tracking WebSocket and REST API.

WebSocket payload (TrackingFrame) is broadcast at 10Hz to connected dashboards.
REST response models cover system status, calibration, and sensor health.

All confidence values are clamped to [0, 1]. Coordinate values are validated
against floor dimension bounds loaded from house.yaml.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


# ── Floor dimension bounds (from house.yaml) ────────────────────
# Largest floor is 15m x 12m.  We allow a small margin for tracking
# noise that places dots slightly outside the strict floor boundary.
MAX_X = 30.0
MAX_Y = 30.0


# ── WebSocket payload models ────────────────────────────────────


class BreathingData(BaseModel):
    """Breathing rate extracted via 0.1-0.5 Hz bandpass + FFT."""

    model_config = ConfigDict(from_attributes=True)

    rate_bpm: int = Field(..., ge=0, le=60, description="Breaths per minute")
    confidence: float = Field(..., ge=0.0, le=1.0)


class HeartrateData(BaseModel):
    """Heart rate extracted via 0.8-2.0 Hz CWT (Morlet wavelet).

    The ``display`` flag is the authoritative gate for UI rendering —
    it is True only when the person is stationary, confidence exceeds
    a threshold, and zone signal quality is sufficient.
    """

    model_config = ConfigDict(from_attributes=True)

    rate_bpm: int = Field(..., ge=0, le=250, description="Beats per minute")
    confidence: float = Field(..., ge=0.0, le=1.0)
    display: bool = Field(
        ..., description="True when conditions are met for reliable HR display"
    )


class PersonPosition(BaseModel):
    """Tracked individual within a single floor."""

    model_config = ConfigDict(from_attributes=True)

    id: str = Field(..., description="Person identifier (e.g. 'p1')")
    x: float = Field(..., ge=-1.0, le=MAX_X, description="X position in meters")
    y: float = Field(..., ge=-1.0, le=MAX_Y, description="Y position in meters")
    position_confidence: float = Field(..., ge=0.0, le=1.0)
    uncertainty_radius_m: float = Field(
        ..., ge=0.0, le=10.0, description="Position uncertainty radius in meters"
    )
    is_stationary: bool
    stationary_duration_s: float = Field(
        ..., ge=0.0, description="Seconds the person has been stationary"
    )
    breathing: BreathingData
    heartrate: HeartrateData


class TrackingFrame(BaseModel):
    """Single WebSocket broadcast frame (sent at 10 Hz).

    This is the top-level payload that the dashboard receives over
    ``/ws/tracking``.
    """

    model_config = ConfigDict(from_attributes=True)

    timestamp: float = Field(..., description="Unix epoch seconds (float)")
    floor: int = Field(..., ge=1, le=3, description="Floor number (1-indexed)")
    source: Literal["live", "simulated", "none"] = Field(
        "none",
        description="Where the readings come from; 'none' means no sensor data",
    )
    status: Literal[
        "none", "simulated", "uncalibrated", "recording", "receiver_missing", "tracking"
    ] = Field(
        "none",
        description=(
            "What the readings can be trusted for. Live data shows people only "
            "when 'tracking' (calibrated, every receiver sending)."
        ),
    )
    presence: Optional[bool] = Field(
        None, description="Someone on the floor; null when it cannot be told"
    )
    missing_receivers: list[str] = Field(default_factory=list)
    people: list[PersonPosition] = Field(default_factory=list)
    occupancy_estimate: int = Field(..., ge=0)
    occupancy_confidence: float = Field(..., ge=0.0, le=1.0)
    zone_signal_quality: dict[str, float] = Field(
        default_factory=dict,
        description="Room/zone name → signal quality (0-1)",
    )

    @model_validator(mode="after")
    def _validate_zone_signal_quality(self) -> TrackingFrame:
        for zone, quality in self.zone_signal_quality.items():
            if not 0.0 <= quality <= 1.0:
                raise ValueError(
                    f"zone_signal_quality[{zone!r}] = {quality} is outside [0, 1]"
                )
        return self


# ── REST response models ────────────────────────────────────────


class SensorStatus(BaseModel):
    """Health status for a single ESP32 sensor."""

    model_config = ConfigDict(from_attributes=True)

    mac: str = Field(..., description="Sensor MAC address")
    role: str = Field(..., description="'tx' or 'rx'")
    floor: int = Field(..., ge=1, le=3)
    last_seen_s: Optional[float] = Field(
        None, ge=0.0, description="Seconds since last packet, null if never seen"
    )
    rssi: Optional[int] = Field(None, description="Latest RSSI (dBm), null if never seen")
    packets_per_sec: float = Field(..., ge=0.0)
    online: bool
    label: Optional[str] = Field(None, description="Board name from sensors.yaml")
    x: Optional[float] = Field(None, description="Position in meters, from sensors.yaml")
    y: Optional[float] = Field(None, description="Position in meters, from sensors.yaml")


class FloorplanRoom(BaseModel):
    """One room box, in meters, as config.js stores it."""

    key: str = Field(..., min_length=1, max_length=40)
    label: Optional[str] = Field(None, max_length=60)
    x: float
    y: float
    w: float = Field(..., gt=0)
    h: float = Field(..., gt=0)


class FloorplanSensor(BaseModel):
    """Where one board sits, in meters."""

    mac: str = Field(..., pattern=r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$")
    x: float
    y: float


class FloorplanSave(BaseModel):
    """One floor from the editor page."""

    svg: str = Field(..., min_length=1)
    rooms: list[FloorplanRoom] = Field(default_factory=list)
    sensors: list[FloorplanSensor] = Field(default_factory=list)


class CalibrationStatus(BaseModel):
    """Current state of the fingerprint calibration database."""

    model_config = ConfigDict(from_attributes=True)

    floor: int = Field(..., ge=1, le=3)
    is_calibrated: bool
    fingerprint_count: int = Field(..., ge=0)
    last_calibrated_at: Optional[float] = Field(
        None, description="Unix epoch of last calibration, or null"
    )
    coverage_pct: float = Field(
        ..., ge=0.0, le=100.0, description="Percentage of floor area with fingerprints"
    )


class GridPoint(BaseModel):
    """A single calibration grid point with its collected data status."""

    model_config = ConfigDict(from_attributes=True)

    x: float = Field(..., ge=0.0, description="X position in meters")
    y: float = Field(..., ge=0.0, description="Y position in meters")
    collected: bool = Field(False, description="Whether data has been collected")
    frame_count: int = Field(0, ge=0, description="CSI frames collected at this point")


class CalibrationSessionStatus(BaseModel):
    """Status of an active or completed calibration session."""

    model_config = ConfigDict(from_attributes=True)

    floor: int = Field(..., ge=1, le=3)
    active: bool = Field(..., description="Whether calibration is in progress")
    grid_resolution_m: float = Field(..., gt=0.0)
    total_points: int = Field(..., ge=0)
    collected_points: int = Field(..., ge=0)
    current_point: Optional[GridPoint] = None
    progress_pct: float = Field(..., ge=0.0, le=100.0)
    frames_per_point: int = Field(..., ge=1)
    started_at: Optional[float] = None
    completed_at: Optional[float] = None


class CalibrationStartRequest(BaseModel):
    """Request body for starting a calibration session."""

    model_config = ConfigDict(from_attributes=True)

    floor: int = Field(..., ge=1, le=3)
    grid_resolution_m: float = Field(1.0, gt=0.0, le=5.0)
    frames_per_point: int = Field(300, ge=50, le=1000)


class CalibrationSubmitRequest(BaseModel):
    """Submit collected CSI data for a single grid point."""

    model_config = ConfigDict(from_attributes=True)

    x: float = Field(..., ge=0.0, description="Grid point X in meters")
    y: float = Field(..., ge=0.0, description="Grid point Y in meters")


class CalibrationBuildResult(BaseModel):
    """Result of building the fingerprint DB from collected calibration data."""

    model_config = ConfigDict(from_attributes=True)

    floor: int = Field(..., ge=1, le=3)
    fingerprints_created: int = Field(..., ge=0)
    coverage_pct: float = Field(..., ge=0.0, le=100.0)
    feature_dimension: int = Field(..., ge=1)
    db_path: str


class ZoneRecalRequest(BaseModel):
    """Request to recalibrate a specific zone."""

    model_config = ConfigDict(from_attributes=True)

    floor: int = Field(..., ge=1, le=3)
    x_min: float = Field(..., ge=0.0)
    x_max: float = Field(..., ge=0.0)
    y_min: float = Field(..., ge=0.0)
    y_max: float = Field(..., ge=0.0)
    grid_resolution_m: float = Field(1.0, gt=0.0, le=5.0)
    frames_per_point: int = Field(300, ge=50, le=1000)


class ZoneRecalResult(BaseModel):
    """Result of zone recalibration."""

    model_config = ConfigDict(from_attributes=True)

    floor: int = Field(..., ge=1, le=3)
    points_replaced: int = Field(..., ge=0)
    points_added: int = Field(..., ge=0)
    total_fingerprints: int = Field(..., ge=0)
    zone_bounds: dict[str, float]


class SystemStatus(BaseModel):
    """Top-level system status returned by GET /api/status."""

    model_config = ConfigDict(from_attributes=True)

    online: bool
    uptime_s: float = Field(..., ge=0.0)
    sensors: list[SensorStatus] = Field(default_factory=list)
    calibration: list[CalibrationStatus] = Field(default_factory=list)
    active_connections: int = Field(
        ..., ge=0, description="Number of connected WebSocket clients"
    )
    tracking_fps: float = Field(
        ..., ge=0.0, description="Current tracking frame rate (Hz)"
    )
