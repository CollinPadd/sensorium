"""Transports: how the device reaches things that are not itself.

A transport knows how to *find* endpoints and *read raw bytes or records* from
them. It does not know what any of it means. Meaning is the adapter's job (see
``sensors/``), and keeping the two apart is what lets the agent attach an
adapter it wrote itself to an endpoint the transport merely noticed.

Every transport is optional at install time. ``available()`` says whether this
one can work here and, if not, why -- so the agent can reason about a missing
library the same way it reasons about missing hardware: as something it could
ask for.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from sensorium.transports.simulated import SimulatedTransport


@dataclass(frozen=True)
class Endpoint:
    """Something reachable on a transport, understood or not.

    ``descriptor`` holds everything the transport could learn *without* an
    adapter: a USB VID/PID and product string, a BLE advertisement and GATT
    table, mDNS TXT records, a handful of sample MQTT payloads. It is the raw
    material the agent reads when deciding whether this endpoint is worth
    understanding, and what driver synthesis works from.
    """

    transport: str
    address: str
    descriptor: dict[str, Any] = field(default_factory=dict)
    seen_at: float = field(default_factory=time.time)

    @property
    def id(self) -> str:
        return f"{self.transport}:{self.address}"

    def fingerprint(self) -> str:
        """Stable hash of the descriptor, so a changed device is noticed."""
        blob = json.dumps(self.descriptor, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()[:16]


@runtime_checkable
class Transport(Protocol):
    name: str

    def available(self) -> tuple[bool, str]:
        """(True, '') when usable here; (False, reason) otherwise."""
        ...

    def discover(self, timeout: float = 5.0) -> list[Endpoint]:
        """Enumerate reachable endpoints with shallow descriptors."""
        ...

    def probe(self, endpoint: Endpoint, timeout: float = 10.0) -> dict[str, Any]:
        """Go deeper on one endpoint: enumerate services, pull samples."""
        ...

    def read(self, endpoint: Endpoint, params: dict[str, Any], timeout: float = 5.0) -> Any:
        """Fetch one raw sample for an adapter to parse. Read-only by contract."""
        ...


class TransportRegistry:
    """The transports this deployment is allowed to use, by name."""

    def __init__(self, enabled: tuple[str, ...], settings: dict[str, Any] | None = None):
        settings = settings or {}
        self._transports: dict[str, Transport] = {}
        for name in enabled:
            t = _build(name, settings)
            if t is not None:
                self._transports[name] = t

    def names(self) -> list[str]:
        return list(self._transports)

    def get(self, name: str) -> Transport:
        try:
            return self._transports[name]
        except KeyError:
            raise KeyError(f"transport {name!r} is not enabled; have {self.names()}") from None

    def availability(self) -> dict[str, tuple[bool, str]]:
        return {n: t.available() for n, t in self._transports.items()}

    def discover_all(self, timeout: float = 5.0) -> list[Endpoint]:
        found: list[Endpoint] = []
        for t in self._transports.values():
            ok, _ = t.available()
            if not ok:
                continue
            try:
                found.extend(t.discover(timeout=timeout))
            except Exception as exc:  # a flaky radio must not take down the wake
                found.append(
                    Endpoint(
                        transport=t.name,
                        address="__error__",
                        descriptor={"error": f"{type(exc).__name__}: {exc}"},
                    )
                )
        return found


def _build(name: str, settings: dict[str, Any]) -> Transport | None:
    if name == "simulated":
        return SimulatedTransport(
            seed=int(settings.get("sim_seed", 7)), start_time=settings.get("sim_start")
        )
    if name == "usb":
        from sensorium.transports.usb import UsbTransport

        return UsbTransport()
    if name == "ble":
        from sensorium.transports.ble import BleTransport

        return BleTransport()
    if name == "mdns":
        from sensorium.transports.mdns import MdnsTransport

        return MdnsTransport()
    if name == "material":
        from pathlib import Path

        from sensorium.transports.material import MaterialTransport

        root = settings.get("material_root")
        return MaterialTransport(Path(root)) if root else None
    if name == "mqtt":
        from sensorium.transports.mqtt import MqttTransport

        return MqttTransport(url=settings.get("mqtt_url"))
    return None


__all__ = ["Endpoint", "Transport", "TransportRegistry"]
