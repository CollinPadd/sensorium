"""Sensors: anything that can produce Observations on demand.

Two kinds exist. Built-in sensors ship with the harness and need no adapter
(the device's own physiology, for one). Adapter sensors wrap an endpoint on a
transport plus a ``parse`` function the agent wrote -- see ``synthesized.py``.
The registry does not distinguish between them, and neither do the agent's
tools; that indifference is the point.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Protocol, runtime_checkable

from sensorium.observations import Observation


@runtime_checkable
class Sensor(Protocol):
    id: str
    kind_prefix: str

    def sample(self) -> list[Observation]: ...


class SensorRegistry:
    def __init__(self) -> None:
        self._sensors: dict[str, Sensor] = {}

    def register(self, sensor: Sensor) -> None:
        self._sensors[sensor.id] = sensor

    def unregister(self, sensor_id: str) -> None:
        self._sensors.pop(sensor_id, None)

    def get(self, sensor_id: str) -> Sensor | None:
        return self._sensors.get(sensor_id)

    def all(self) -> list[Sensor]:
        return list(self._sensors.values())

    def sample_all(self) -> tuple[list[Observation], dict[str, str]]:
        """Sample every sensor; a failing sensor is reported, never fatal."""
        out: list[Observation] = []
        errors: dict[str, str] = {}
        for s in self._sensors.values():
            try:
                out.extend(s.sample())
            except Exception as exc:
                errors[s.id] = f"{type(exc).__name__}: {exc}"
        return out, errors


class PhysiologySensor:
    """The device's own body: battery, thermals, load. Best-effort everywhere.

    On Android/Termux, ``termux-battery-status`` gives battery; on Linux and
    Android, ``/sys/class/thermal`` gives temperatures and ``/proc/loadavg`` gives
    load. On anything else it emits what it can and never raises. A reading the
    platform cannot provide is simply absent, which the agent can notice.
    """

    id = "builtin:physiology"
    kind_prefix = "self"

    def sample(self) -> list[Observation]:
        now = time.time()
        out: list[Observation] = []
        battery = _battery()
        if battery:
            out.append(Observation(sensor=self.id, kind="self.battery", value=battery, ts=now))
        thermal = _thermal()
        if thermal:
            out.append(Observation(sensor=self.id, kind="self.thermal_c", value=thermal, ts=now))
        load = _load()
        if load:
            out.append(Observation(sensor=self.id, kind="self.load", value=load, ts=now))
        return out


def _battery() -> dict | None:
    # Termux exposes this as a tiny CLI; keep the dependency to "is it on PATH".
    import json
    import shutil
    import subprocess

    exe = shutil.which("termux-battery-status")
    if not exe:
        return None
    try:
        raw = subprocess.run([exe], capture_output=True, text=True, timeout=5).stdout
        d = json.loads(raw)
        return {
            "percent": d.get("percentage"),
            "status": d.get("status"),
            "temp_c": d.get("temperature"),
            "current_ma": d.get("current"),
        }
    except Exception:
        return None


def _thermal() -> dict | None:
    root = Path("/sys/class/thermal")
    if not root.is_dir():
        return None
    zones: dict[str, float] = {}
    for z in sorted(root.glob("thermal_zone*")):
        try:
            name = (z / "type").read_text().strip()
            milli = int((z / "temp").read_text().strip())
        except (OSError, ValueError):
            continue
        if -40_000 < milli < 150_000:
            zones[name] = round(milli / 1000, 1)
    return zones or None


def _load() -> dict | None:
    try:
        one, five, fifteen = os.getloadavg()
    except (AttributeError, OSError):
        return None
    return {
        "1m": round(one, 2),
        "5m": round(five, 2),
        "15m": round(fifteen, 2),
        "cpus": os.cpu_count(),
    }


__all__ = ["PhysiologySensor", "Sensor", "SensorRegistry"]
