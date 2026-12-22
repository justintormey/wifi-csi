"""Save floor plan edits from the editor page back into the hub's files.

The editor sends one floor at a time: the finished SVG, the room boxes, and
where each board sits. This module rewrites three files in place:

- ``dashboard/assets/floorplans/floor<N>.svg``: replaced whole.
- ``dashboard/js/config.js``: only that floor's ``rooms: { ... }`` block.
- ``backend/config/sensors.yaml``: only the ``x:`` and ``y:`` lines of the
  boards that moved, so the file's comments survive.

All edits are text edits, so the rest of each file stays exactly as written.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Iterable, Mapping

MAX_SVG_BYTES = 512 * 1024
_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class FloorplanError(ValueError):
    """The edit cannot be applied; the message says why."""


def write_atomic(path: Path, text: str) -> None:
    """Write text to path through a temp file and rename, keeping the mode."""
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def check_svg(svg: str, floor: int) -> str:
    """Return the SVG if it looks like a floor plan, else raise."""
    text = svg.strip()
    if len(text.encode("utf-8")) > MAX_SVG_BYTES:
        raise FloorplanError("SVG is larger than 512 KB")
    if not text.startswith("<svg") or not text.endswith("</svg>"):
        raise FloorplanError("SVG must be one <svg> element")
    if re.search(r"<script|\son\w+\s*=|javascript:", text, re.IGNORECASE):
        raise FloorplanError("SVG must not contain scripts or event handlers")
    text = re.sub(r'data-floor="\d+"', f'data-floor="{floor}"', text, count=1)
    return text + "\n"


def _js_str(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _num(v: float) -> str:
    return f"{round(float(v), 2):g}"


def _matching_brace(text: str, open_idx: int) -> int:
    """Index of the brace that closes the one at open_idx (no strings with braces)."""
    depth = 0
    for i in range(open_idx, len(text)):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
    raise FloorplanError("config.js: unbalanced braces")


def replace_floor_rooms(config_js: str, floor: int, rooms: Iterable[Mapping]) -> str:
    """Replace the rooms block of one floor in config.js."""
    m = re.search(rf"\bid:\s*{floor}\s*,", config_js)
    if not m:
        raise FloorplanError(f"config.js has no floor with id {floor}")
    r = re.compile(r"\brooms:\s*\{").search(config_js, m.end())
    nxt = re.compile(r"\bid:\s*\d+\s*,").search(config_js, m.end())
    if not r or (nxt and nxt.start() < r.start()):
        raise FloorplanError(f"config.js floor {floor} has no rooms block")
    open_idx = r.end() - 1
    close_idx = _matching_brace(config_js, open_idx)

    line_start = config_js.rfind("\n", 0, r.start()) + 1
    indent = re.match(r"[ \t]*", config_js[line_start:]).group(0)
    inner = indent + "  "

    rooms = list(rooms)
    seen: set[str] = set()
    width = max((len(rm["key"]) for rm in rooms), default=0) + 1
    lines = []
    for rm in rooms:
        key = rm["key"]
        if not _KEY_RE.match(key):
            raise FloorplanError(f"room key {key!r} must be letters, digits and _")
        if key in seen:
            raise FloorplanError(f"room key {key!r} is used twice")
        seen.add(key)
        label = rm.get("label") or key.replace("_", " ").title()
        lines.append(
            f"{inner}{(key + ':').ljust(width)} {{ x: {_num(rm['x'])}, y: {_num(rm['y'])}, "
            f"w: {_num(rm['w'])}, h: {_num(rm['h'])}, label: {_js_str(label)} }},"
        )
    body = "\n" + "\n".join(lines) + "\n" + indent if lines else ""
    return config_js[: open_idx + 1] + body + config_js[close_idx:]


def update_sensor_positions(sensors_yaml: str, positions: Mapping[str, tuple[float, float]]) -> str:
    """Set position x/y for each MAC, keeping every other line of the file.

    Raises if a MAC is not in the file or its entry has no position block.
    """
    lines = sensors_yaml.split("\n")
    wanted = {mac.lower(): xy for mac, xy in positions.items()}
    done: set[str] = set()
    current: str | None = None
    in_position = False
    for i, line in enumerate(lines):
        mac_m = re.match(r'^\s*-\s*mac:\s*"?([0-9A-Fa-f:]{17})"?', line)
        if mac_m:
            current = mac_m.group(1).lower()
            in_position = False
            continue
        if current not in wanted:
            continue
        if re.match(r"^\s*position:\s*(#.*)?$", line):
            in_position = True
            continue
        coord = re.match(r"^(\s*)([xy]):\s*[-0-9.]+(.*)$", line)
        if in_position and coord:
            value = wanted[current][0 if coord.group(2) == "x" else 1]
            lines[i] = f"{coord.group(1)}{coord.group(2)}: {_num(value)}{coord.group(3)}"
            if coord.group(2) == "y":
                done.add(current)
                in_position = False
    missing = set(wanted) - done
    if missing:
        raise FloorplanError(f"sensors.yaml has no position block for {', '.join(sorted(missing))}")
    return "\n".join(lines)


def save_floor(
    *,
    floor: int,
    svg: str,
    rooms: list[Mapping],
    sensors: Mapping[str, tuple[float, float]],
    dashboard_dir: Path,
    config_dir: Path,
) -> list[str]:
    """Check every edit first, then write the files. Returns what was written."""
    svg_path = dashboard_dir / "assets" / "floorplans" / f"floor{floor}.svg"
    config_path = dashboard_dir / "js" / "config.js"
    sensors_path = config_dir / "sensors.yaml"

    new_svg = check_svg(svg, floor)
    new_config = replace_floor_rooms(config_path.read_text(encoding="utf-8"), floor, rooms)
    new_sensors = None
    if sensors:
        new_sensors = update_sensor_positions(sensors_path.read_text(encoding="utf-8"), sensors)

    write_atomic(svg_path, new_svg)
    write_atomic(config_path, new_config)
    written = [str(svg_path.relative_to(dashboard_dir.parent)), str(config_path.relative_to(dashboard_dir.parent))]
    if new_sensors is not None:
        write_atomic(sensors_path, new_sensors)
        written.append(str(sensors_path.relative_to(config_dir.parent.parent)))
    return written


__all__ = [
    "FloorplanError",
    "check_svg",
    "replace_floor_rooms",
    "save_floor",
    "update_sensor_positions",
]
