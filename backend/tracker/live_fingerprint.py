"""Live tracking from a calibration walk, one receiver at a time.

The older grid collector (``backend/calibration``) mixed every receiver into
one buffer and picked different subcarriers for each window, so a live
reading could never be compared with a calibration one. This module keeps the
receivers apart:

* A **window** is the last ``WINDOW_S`` seconds of packets. For each receiver
  it takes the mean amplitude of every subcarrier, divided by that receiver's
  overall level (so a gain change on the board does not move it), and
  subtracts 1. The receivers' blocks are joined in a fixed MAC order.
* A **spot** is a place on the map where someone stood still for
  ``SPOT_SECONDS`` while the hub recorded. Its windows are its fingerprints.
* The **empty** recording is the floor with nobody on it. Live windows far
  from it mean someone is there.

Calibration files hold real positions in the house, so they live in the
hub's ``data/`` folder and never in git.
"""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np

from backend.vitals.breathing import BreathingExtractor

logger = logging.getLogger(__name__)

WINDOW_S = 2.0
MIN_FRAMES = 20  # per receiver per window; boards send about 60-85 a second
SPOT_SECONDS = 10.0
EMPTY_SECONDS = 30.0
MAX_DELAY_S = 120.0
MIN_SPOTS = 3
HISTORY_S = 4.0
PRESENT_HOLD_S = 2.0  # how long a reading must agree before presence flips
ABSENT_HOLD_S = 5.0
BREATHING_MIN_CONFIDENCE = 0.4
# Movement is judged against each receiver's own quietest recent windows, so it
# needs no recording and follows the floor as it changes.
MOTION_HISTORY_S = 1800.0
MOTION_MIN_WINDOWS = 15  # about 30 s before the tracker says moving or still
MOVING_RATIO = 1.3
STILL_RADIUS_M = 1.0  # an estimate that wanders further than this is not "still"
# Below LOST the readings match no recorded spot (a second person, moved
# furniture, a drifted link), so there is no position worth drawing.
MATCH_LOST = 0.15
MATCH_FOUND = 0.25
FORMAT_VERSION = 1


# ── Features ─────────────────────────────────────────────────────


def receiver_block(amps: np.ndarray) -> Optional[tuple[np.ndarray, float]]:
    """Shape and motion of one receiver's frames, (T, S) amplitudes.

    Shape: mean amplitude per subcarrier over the receiver's overall level,
    minus 1. Motion: how much that shape moves over time. Each frame is divided
    by its own level first, because the boards' gain flips between two settings
    2x apart many times a second, which otherwise swamps any real movement.
    """
    if amps.ndim != 2 or amps.shape[0] < 2:
        return None
    mean = amps.mean(axis=0)
    level = float(mean.mean())
    if not math.isfinite(level) or level <= 0:
        return None
    shape = mean / level - 1.0
    levels = np.maximum(amps.mean(axis=1, keepdims=True), 1e-9)
    motion = float((amps / levels).std(axis=0).mean())
    return shape, motion


def window_feature(
    frames: dict[str, np.ndarray], rx_macs: list[str], min_frames: int = MIN_FRAMES
) -> Optional[tuple[np.ndarray, float]]:
    """Join the receivers' blocks in ``rx_macs`` order; None if one is short."""
    shapes, motions = [], []
    for mac in rx_macs:
        amps = frames.get(mac)
        if amps is None or amps.shape[0] < min_frames:
            return None
        block = receiver_block(amps)
        if block is None:
            return None
        shapes.append(block[0])
        motions.append(block[1])
    return np.concatenate(shapes), float(np.mean(motions))


def split_windows(
    samples: list[tuple[float, str, np.ndarray]],
    rx_macs: list[str],
    window_s: float = WINDOW_S,
) -> tuple[list[np.ndarray], list[float]]:
    """Cut a recording into back-to-back windows and featurize each."""
    if not samples:
        return [], []
    t0 = samples[0][0]
    t_end = samples[-1][0]
    feats, motions = [], []
    start = t0
    while start + window_s <= t_end + 1e-6:
        by_rx: dict[str, list[np.ndarray]] = {}
        for t, mac, amp in samples:
            if start <= t < start + window_s:
                by_rx.setdefault(mac, []).append(amp)
        frames = {m: np.vstack(a) for m, a in by_rx.items()}
        out = window_feature(frames, rx_macs)
        if out is not None:
            feats.append(out[0])
            motions.append(out[1])
        start += window_s
    return feats, motions


# ── Calibration data ─────────────────────────────────────────────


@dataclass
class Spot:
    id: str
    x: float
    y: float
    created: float
    windows: list[list[float]]
    motion: list[float]


@dataclass
class FloorCalibration:
    floor: int
    rx_macs: list[str] = field(default_factory=list)
    n_sub: int = 0
    spots: list[Spot] = field(default_factory=list)
    empty_windows: list[list[float]] = field(default_factory=list)
    empty_motion: list[float] = field(default_factory=list)
    empty_created: Optional[float] = None

    def to_json(self) -> dict[str, Any]:
        return {
            "version": FORMAT_VERSION,
            "floor": self.floor,
            "rx_macs": self.rx_macs,
            "n_sub": self.n_sub,
            "spots": [s.__dict__ for s in self.spots],
            "empty": {
                "created": self.empty_created,
                "windows": self.empty_windows,
                "motion": self.empty_motion,
            },
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "FloorCalibration":
        empty = data.get("empty") or {}
        return cls(
            floor=int(data["floor"]),
            rx_macs=list(data.get("rx_macs", [])),
            n_sub=int(data.get("n_sub", 0)),
            spots=[Spot(**s) for s in data.get("spots", [])],
            empty_windows=empty.get("windows", []) or [],
            empty_motion=empty.get("motion", []) or [],
            empty_created=empty.get("created"),
        )

    @property
    def is_empty(self) -> bool:
        return not self.spots and not self.empty_windows


class CalibrationStore:
    """One JSON file per floor in ``data/calibration``, written atomically."""

    def __init__(self, directory: Path) -> None:
        self.dir = Path(directory)

    def path(self, floor: int) -> Path:
        return self.dir / f"floor_{floor}.json"

    def load(self, floor: int) -> FloorCalibration:
        p = self.path(floor)
        if not p.exists():
            return FloorCalibration(floor=floor)
        try:
            return FloorCalibration.from_json(json.loads(p.read_text()))
        except (ValueError, KeyError, TypeError):
            logger.exception("Calibration file %s is unreadable; starting empty", p)
            return FloorCalibration(floor=floor)

    def save(self, cal: FloorCalibration) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".floor_", suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(cal.to_json(), f)
        os.replace(tmp, self.path(cal.floor))


# ── The model built from a calibration ───────────────────────────


@dataclass
class Location:
    x: float
    y: float
    confidence: float
    uncertainty_m: float


BANDS = 8  # per receiver; see band_feature
K_NEAREST = 5


def band_feature(vec: np.ndarray, empty: np.ndarray, n_rx: int, bands: int = BANDS) -> np.ndarray:
    """How far each receiver's readings move from the empty floor, band by band.

    The raw per-subcarrier shape of a spot is unique but says nothing about
    where it is: on the first floor-1 walk (25 spots), spots 1 m apart were no
    more alike than spots 15 m apart, and the nearest spot was in the right
    room 24% of the time. The size of the change from the empty floor, per
    receiver and frequency band, tracks distance to each link much better: 53%
    right room, 2.2 m median error on the same walk (leave-one-spot-out).
    """
    out = []
    for block, base in zip(np.array_split(vec, n_rx), np.array_split(empty, n_rx)):
        diff = block - base
        out.extend(float(np.sqrt(np.mean(b ** 2))) for b in np.array_split(diff, bands))
    return np.array(out)


class FingerprintModel:
    """Nearest recorded readings plus an empty-floor test for presence."""

    def __init__(self, cal: FloorCalibration) -> None:
        if len(cal.spots) < MIN_SPOTS or not cal.empty_windows:
            raise ValueError("need an empty recording and at least 3 spots")
        self.n_rx = len(cal.rx_macs)
        self.positions = np.array([[s.x, s.y] for s in cal.spots])
        feats, owner = [], []
        for i, s in enumerate(cal.spots):
            for w in s.windows:
                feats.append(w)
                owner.append(i)
        self.feats = np.array(feats, dtype=np.float64)
        self.owner = np.array(owner)

        empty = np.array(cal.empty_windows, dtype=np.float64)
        self.empty_center = empty.mean(axis=0)
        empty_d = np.linalg.norm(empty - self.empty_center, axis=1)
        spot_d = np.linalg.norm(self.feats - self.empty_center, axis=1)
        empty_hi = float(np.percentile(empty_d, 95))
        spot_lo = float(np.percentile(spot_d, 10))
        # Presence is only trustworthy when standing somewhere changes the
        # readings more than an empty floor drifts on its own.
        self.presence_separable = spot_lo > empty_hi
        self.presence_threshold = (
            (empty_hi + spot_lo) / 2 if self.presence_separable else empty_hi * 1.5
        )
        self.presence_threshold = max(self.presence_threshold, 1e-3)

        # Location features, scaled so every band counts the same
        bands = np.array([band_feature(f, self.empty_center, self.n_rx) for f in self.feats])
        self.band_mean = bands.mean(axis=0)
        self.band_std = bands.std(axis=0) + 1e-9
        self.bands = (bands - self.band_mean) / self.band_std

        # Typical distance from a reading to the nearest reading of another spot
        d = np.abs(self.bands[:, None, :] - self.bands[None, :, :]).sum(axis=2)
        d[self.owner[:, None] == self.owner[None, :]] = np.inf
        nearest = d.min(axis=1)
        nearest = nearest[np.isfinite(nearest)]
        self.scale = max(float(np.median(nearest)) if nearest.size else 1.0, 1e-3)

    def empty_distance(self, vec: np.ndarray) -> float:
        return float(np.linalg.norm(vec - self.empty_center))

    def locate(self, vec: np.ndarray, k: int = K_NEAREST) -> Location:
        q = (band_feature(vec, self.empty_center, self.n_rx) - self.band_mean) / self.band_std
        d = np.abs(self.bands - q).sum(axis=1)
        idx = np.argsort(d)[: min(k, len(d))]
        pts = self.positions[self.owner[idx]]
        w = 1.0 / np.maximum(d[idx], 1e-6)
        w /= w.sum()
        pos = w @ pts
        spread = float(np.sqrt(w @ np.sum((pts - pos) ** 2, axis=1)))
        # Close match and neighbours that agree on a place: high confidence
        match = float(np.exp(-max(0.0, d[idx[0]] / self.scale - 1.0)))
        confidence = match * float(np.exp(-0.35 * spread))
        return Location(
            x=float(pos[0]),
            y=float(pos[1]),
            confidence=float(np.clip(confidence, 0.0, 1.0)),
            uncertainty_m=float(np.clip(max(spread, 0.5), 0.5, 10.0)),
        )


# ── Recording ────────────────────────────────────────────────────


@dataclass
class Recording:
    kind: str  # "spot" or "empty"
    x: Optional[float]
    y: Optional[float]
    starts_at: float
    ends_at: float
    samples: list[tuple[float, str, np.ndarray]] = field(default_factory=list)
    state: str = "waiting"  # waiting, recording, done, failed, cancelled
    message: str = ""
    spot_id: Optional[str] = None

    def status(self, now: float) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "x": self.x,
            "y": self.y,
            "state": self.state,
            "message": self.message,
            "spot_id": self.spot_id,
            "starts_in_s": round(max(0.0, self.starts_at - now), 1),
            "ends_in_s": round(max(0.0, self.ends_at - now), 1),
            "seconds": round(self.ends_at - self.starts_at, 1),
            "frames": len(self.samples),
        }


# ── Per-floor live state ─────────────────────────────────────────


@dataclass
class TrackState:
    """What the tracker can honestly say right now."""

    status: str  # uncalibrated, recording, receiver_missing, tracking
    present: bool = False
    presence_confidence: float = 0.0
    location: Optional[Location] = None
    moving: bool = False
    stationary_s: float = 0.0
    breathing_bpm: int = 0
    breathing_confidence: float = 0.0
    missing: list[str] = field(default_factory=list)


class FloorTracker:
    def __init__(self, floor: int, store: CalibrationStore, clock: Callable[[], float] = time.time) -> None:
        self.floor = floor
        self.store = store
        self.clock = clock
        self.cal = store.load(floor)
        self.model: Optional[FingerprintModel] = None
        self.recording: Optional[Recording] = None
        self._rx: dict[str, deque] = {}
        self._breathing: dict[str, tuple[float, BreathingExtractor]] = {}
        self._rate: dict[str, deque] = {}
        self._present = False
        self._flip_since: Optional[float] = None
        self._smoothed: Optional[np.ndarray] = None
        self._still_since: Optional[float] = None
        self._still_at: Optional[np.ndarray] = None
        self._motion: deque = deque()  # (t, motion per receiver), one per window
        self._match: Optional[float] = None
        self._matched = False
        self._rebuild()

    # -- calibration edits --------------------------------------------

    def _rebuild(self) -> None:
        try:
            self.model = FingerprintModel(self.cal)
        except ValueError:
            self.model = None

    def _save(self) -> None:
        self.store.save(self.cal)
        self._rebuild()

    def delete_spot(self, spot_id: str) -> bool:
        before = len(self.cal.spots)
        self.cal.spots = [s for s in self.cal.spots if s.id != spot_id]
        if len(self.cal.spots) == before:
            return False
        self._save()
        return True

    def clear(self) -> None:
        self.cal = FloorCalibration(floor=self.floor)
        self._save()

    def start_recording(self, kind: str, x: Optional[float], y: Optional[float], delay_s: float) -> Recording:
        if self.recording and self.recording.state in ("waiting", "recording"):
            raise RuntimeError("A recording is already running on this floor")
        if kind not in ("spot", "empty"):
            raise ValueError("kind must be 'spot' or 'empty'")
        if kind == "spot" and (x is None or y is None):
            raise ValueError("A spot needs x and y")
        delay_s = float(min(max(delay_s, 0.0), MAX_DELAY_S))
        seconds = SPOT_SECONDS if kind == "spot" else EMPTY_SECONDS
        now = self.clock()
        self.recording = Recording(
            kind=kind, x=x, y=y, starts_at=now + delay_s, ends_at=now + delay_s + seconds
        )
        return self.recording

    def cancel_recording(self) -> bool:
        rec = self.recording
        if rec and rec.state in ("waiting", "recording"):
            rec.state = "cancelled"
            rec.samples = []
            return True
        return False

    def _finish_recording(self, rec: Recording) -> None:
        macs = sorted({m for _, m, _ in rec.samples})
        counts = {m: sum(1 for _, mm, _ in rec.samples if mm == m) for m in macs}
        seconds = rec.ends_at - rec.starts_at
        # A receiver counts if it sent at least 15 packets a second
        heard = [m for m in macs if counts[m] >= 15 * seconds]
        rec.samples, samples = [], rec.samples
        if len(heard) < 2:
            rec.state = "failed"
            rec.message = "Fewer than two receivers were sending. Check that every board is online."
            return
        if self.cal.rx_macs and set(heard) != set(self.cal.rx_macs):
            if self.cal.is_empty:
                self.cal.rx_macs = []
            else:
                missing = sorted(set(self.cal.rx_macs) - set(heard))
                rec.state = "failed"
                rec.message = (
                    "Receivers changed since earlier spots"
                    + (f" (not heard: {', '.join(missing)})" if missing else "")
                    + ". Bring them back, or start over."
                )
                return
        rx_macs = self.cal.rx_macs or heard
        samples = [s for s in samples if s[1] in rx_macs]
        n_sub = int(samples[0][2].size)
        samples = [s for s in samples if s[2].size == n_sub]
        feats, motions = split_windows(samples, rx_macs)
        if len(feats) < 2:
            rec.state = "failed"
            rec.message = "Too few packets for a reading. Try again."
            return
        if self.cal.n_sub and n_sub != self.cal.n_sub:
            rec.state = "failed"
            rec.message = "Boards changed bandwidth since earlier spots. Start over."
            return
        self.cal.rx_macs = rx_macs
        self.cal.n_sub = n_sub
        windows = [f.round(5).tolist() for f in feats]
        if rec.kind == "empty":
            self.cal.empty_windows = windows
            self.cal.empty_motion = motions
            self.cal.empty_created = rec.ends_at
        else:
            spot = Spot(
                id=uuid.uuid4().hex[:8],
                x=round(float(rec.x), 2),
                y=round(float(rec.y), 2),
                created=rec.ends_at,
                windows=windows,
                motion=motions,
            )
            self.cal.spots.append(spot)
            rec.spot_id = spot.id
        self._save()
        rec.state = "done"
        logger.info("Floor %d: recorded %s (%d windows)", self.floor, rec.kind, len(windows))

    # -- packets --------------------------------------------------------

    def add(self, t: float, rx_mac: str, amp: np.ndarray) -> None:
        q = self._rx.setdefault(rx_mac, deque())
        q.append((t, amp))
        while q and q[0][0] < t - HISTORY_S:
            q.popleft()
        self._feed_breathing(t, rx_mac, amp)

        rec = self.recording
        if rec is not None:
            if rec.state == "waiting" and t >= rec.starts_at:
                rec.state = "recording"
            if rec.state == "recording":
                if t < rec.ends_at:
                    rec.samples.append((t, rx_mac, amp))
                else:
                    self._finish_recording(rec)

    def _feed_breathing(self, t: float, mac: str, amp: np.ndarray) -> None:
        times = self._rate.setdefault(mac, deque())
        times.append(t)
        while times and times[0] < t - 10.0:
            times.popleft()
        if len(times) < 100:
            return
        rate = (len(times) - 1) / max(times[-1] - times[0], 1e-3)
        current = self._breathing.get(mac)
        if current is None or abs(current[0] - rate) / current[0] > 0.15:
            current = (rate, BreathingExtractor(sample_rate=rate, min_snapshots=int(rate * 20)))
            self._breathing[mac] = current
        try:
            current[1].update(amp)
        except ValueError:
            self._breathing.pop(mac, None)

    def tick(self) -> None:
        """Close a recording that ended while packets stopped arriving."""
        rec = self.recording
        if rec and rec.state == "recording" and self.clock() >= rec.ends_at:
            self._finish_recording(rec)

    def receiver_rates(self, now: float) -> dict[str, float]:
        out = {}
        for mac, q in self._rx.items():
            recent = [t for t, _ in q if t >= now - WINDOW_S]
            out[mac] = round(len(recent) / WINDOW_S, 1)
        return out

    def _is_moving(self, now: float, frames: dict[str, np.ndarray]) -> Optional[bool]:
        """Whether anything on the floor is moving; None until it has a baseline."""
        blocks = [receiver_block(frames[m]) for m in self.cal.rx_macs]
        current = np.array([b[1] if b else 0.0 for b in blocks])
        if not self._motion or now - self._motion[-1][0] >= WINDOW_S:
            self._motion.append((now, current))
            while self._motion[0][0] < now - MOTION_HISTORY_S:
                self._motion.popleft()
        if len(self._motion) < MOTION_MIN_WINDOWS:
            return None
        quiet = np.percentile(np.array([m for _, m in self._motion]), 10, axis=0)
        return bool(np.mean(current / np.maximum(quiet, 1e-6)) > MOVING_RATIO)

    # -- the honest answer ---------------------------------------------

    def state(self) -> TrackState:
        now = self.clock()
        self.tick()
        rec = self.recording
        if rec and rec.state in ("waiting", "recording"):
            return TrackState(status="recording")
        if self.model is None:
            return TrackState(status="uncalibrated")

        frames = {}
        for mac in self.cal.rx_macs:
            q = self._rx.get(mac)
            if q:
                recent = [a for t, a in q if t >= now - WINDOW_S and a.size == self.cal.n_sub]
                if recent:
                    frames[mac] = np.vstack(recent)
        out = window_feature(frames, self.cal.rx_macs)
        if out is None:
            missing = [
                m for m in self.cal.rx_macs if m not in frames or frames[m].shape[0] < MIN_FRAMES
            ]
            return TrackState(status="receiver_missing", missing=missing)
        vec, _ = out
        moving = self._is_moving(now, frames)
        model = self.model

        d_empty = model.empty_distance(vec)
        raw_present = d_empty > model.presence_threshold or bool(moving)
        if raw_present != self._present:
            self._flip_since = self._flip_since or now
            hold = PRESENT_HOLD_S if raw_present else ABSENT_HOLD_S
            if now - self._flip_since >= hold:
                self._present = raw_present
                self._flip_since = None
                self._smoothed = None
                self._match = None
                self._matched = False
        else:
            self._flip_since = None
        margin = d_empty / model.presence_threshold
        presence_conf = float(np.clip(abs(margin - 1.0), 0.0, 1.0))
        if not model.presence_separable:
            presence_conf *= 0.5

        st = TrackState(
            status="tracking",
            present=self._present,
            presence_confidence=presence_conf,
            moving=bool(moving),
        )
        if not self._present:
            self._still_since = None
            return st

        loc = model.locate(vec)
        self._match = (
            loc.confidence if self._match is None else 0.95 * self._match + 0.05 * loc.confidence
        )
        self._matched = self._match >= (MATCH_LOST if self._matched else MATCH_FOUND)
        if not self._matched:
            # The floor differs from empty, but also from every recorded spot,
            # so drift explains it as well as a person does.
            st.presence_confidence = min(presence_conf, 0.5)
            self._smoothed = None
            self._still_since = None
            return st

        p = np.array([loc.x, loc.y])
        self._smoothed = p if self._smoothed is None else 0.7 * self._smoothed + 0.3 * p
        loc.x, loc.y = float(self._smoothed[0]), float(self._smoothed[1])
        st.location = loc

        if moving is not False:
            self._still_since = None
        elif (
            self._still_since is None
            or np.linalg.norm(self._smoothed - self._still_at) > STILL_RADIUS_M
        ):
            self._still_since = now
            self._still_at = self._smoothed
        stationary_s = 0.0 if self._still_since is None else now - self._still_since
        st.stationary_s = stationary_s

        # Breathing only means something when the person is still.
        if stationary_s >= 20.0:
            best = None
            for mac in self.cal.rx_macs:
                b = self._breathing.get(mac)
                res = b[1].estimate() if b and b[1].is_ready else None
                if res and (best is None or res.breathing_confidence > best.breathing_confidence):
                    best = res
            if best and best.breathing_confidence >= BREATHING_MIN_CONFIDENCE:
                st.breathing_bpm = int(round(best.breathing_rate_bpm))
                st.breathing_confidence = float(best.breathing_confidence)
        return st

    def summary(self) -> dict[str, Any]:
        now = self.clock()
        self.tick()
        m = self.model
        return {
            "floor": self.floor,
            "rx_macs": self.cal.rx_macs,
            "receivers": self.receiver_rates(now),
            "spots": [
                {"id": s.id, "x": s.x, "y": s.y, "created": s.created, "windows": len(s.windows)}
                for s in self.cal.spots
            ],
            "empty": (
                {"created": self.cal.empty_created, "windows": len(self.cal.empty_windows)}
                if self.cal.empty_windows
                else None
            ),
            "ready": m is not None,
            "presence_reliable": bool(m.presence_separable) if m else None,
            "min_spots": MIN_SPOTS,
            "spot_seconds": SPOT_SECONDS,
            "empty_seconds": EMPTY_SECONDS,
            "recording": self.recording.status(now) if self.recording else None,
        }


class FingerprintService:
    """All floors' trackers; the REST endpoints talk to this."""

    def __init__(self, floors: list[int], directory: Path, clock: Callable[[], float] = time.time) -> None:
        self.store = CalibrationStore(directory)
        self.trackers = {f: FloorTracker(f, self.store, clock) for f in floors}

    def get(self, floor: int) -> Optional[FloorTracker]:
        return self.trackers.get(floor)
