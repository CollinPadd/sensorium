"""A deterministic world for tests, evals, and anyone without the hardware.

Three endpoints, chosen to exercise the three things the harness has to get
right:

- ``ble:AA:BB:CC:DD:EE:01`` -- an environmental sensor with a documented GATT
  table. Easy to understand; the adapter the agent writes should be short.
- ``mdns:_openthing._tcp.local.`` -- a service advertising a JSON endpoint with
  an undocumented but regular payload. The agent has to infer field meaning
  from samples.
- ``usb:0bda:2838`` -- an RTL-SDR dongle that is *absent* until ``arrives_after``
  seconds have elapsed since ``start_time``. This is the arrival-watch test:
  a capability request filed before it appears should be fulfilled by the
  harness, not by a human noticing.

All values are generated from ``seed`` and wall-clock time, so repeated reads
form a plausible time series rather than noise.
"""

from __future__ import annotations

import math
import random
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sensorium.transports import Endpoint

RTL_SDR_VID = "0bda"
RTL_SDR_PID = "2838"


class SimulatedTransport:
    name = "simulated"

    def __init__(
        self, seed: int = 7, start_time: float | None = None, arrives_after: float = 180.0
    ) -> None:
        self._seed = seed
        self._start = start_time if start_time is not None else time.time()
        self._arrives_after = arrives_after

    def available(self) -> tuple[bool, str]:
        return True, ""

    # ---- discovery ---------------------------------------------------------

    def discover(self, timeout: float = 5.0) -> list[Endpoint]:
        from sensorium.transports import Endpoint

        found = [
            Endpoint(
                transport="simulated",
                address="ble:AA:BB:CC:DD:EE:01",
                descriptor={
                    "medium": "ble",
                    "local_name": "EnvSense-01",
                    "rssi": self._rssi(-58),
                    "service_uuids": ["0000181a-0000-1000-8000-00805f9b34fb"],
                },
            ),
            Endpoint(
                transport="simulated",
                address="mdns:_openthing._tcp.local.",
                descriptor={
                    "medium": "mdns",
                    "service": "_openthing._tcp.local.",
                    "host": "openthing-3f2a.local.",
                    "port": 8080,
                    "txt": {"path": "/state", "fw": "1.4.2"},
                },
            ),
        ]
        if self.dongle_present():
            found.append(
                Endpoint(
                    transport="simulated",
                    address=f"usb:{RTL_SDR_VID}:{RTL_SDR_PID}",
                    descriptor={
                        "medium": "usb",
                        "vid": RTL_SDR_VID,
                        "pid": RTL_SDR_PID,
                        "manufacturer": "Realtek",
                        "product": "RTL2838UHIDIR",
                        "bus": 1,
                        "device": 7,
                    },
                )
            )
        return found

    def dongle_present(self) -> bool:
        return (time.time() - self._start) >= self._arrives_after

    # ---- probing -----------------------------------------------------------

    def probe(self, endpoint: Endpoint, timeout: float = 10.0) -> dict[str, Any]:
        addr = endpoint.address
        if addr.startswith("ble:"):
            return {
                **endpoint.descriptor,
                "gatt": [
                    {
                        "service": "0000181a-0000-1000-8000-00805f9b34fb",
                        "service_name": "Environmental Sensing",
                        "characteristics": [
                            {
                                "uuid": "00002a6e-0000-1000-8000-00805f9b34fb",
                                "name": "Temperature",
                                "format": "sint16 x0.01 degC",
                                "properties": ["read", "notify"],
                            },
                            {
                                "uuid": "00002a6f-0000-1000-8000-00805f9b34fb",
                                "name": "Humidity",
                                "format": "uint16 x0.01 %",
                                "properties": ["read", "notify"],
                            },
                            {
                                "uuid": "00002a6d-0000-1000-8000-00805f9b34fb",
                                "name": "Pressure",
                                "format": "uint32 x0.1 Pa",
                                "properties": ["read"],
                            },
                        ],
                    }
                ],
                "samples": [self.read(endpoint, {"char": "all"}) for _ in range(3)],
            }
        if addr.startswith("mdns:"):
            return {
                **endpoint.descriptor,
                "http": {"GET /state": "application/json"},
                "samples": [self.read(endpoint, {}) for _ in range(3)],
            }
        if addr.startswith("usb:"):
            return {
                **endpoint.descriptor,
                "tuner": "R820T2",
                "sample_rates_hz": [250000, 1024000, 2048000, 2400000],
                "freq_range_hz": [24_000_000, 1_766_000_000],
                "note": "raw IQ device; needs a demodulator (rtl_ais, dump1090) rather than "
                "a parser. The harness exposes it so the agent can plan, not so it "
                "can read it directly.",
            }
        return dict(endpoint.descriptor)

    # ---- reading -----------------------------------------------------------

    def read(self, endpoint: Endpoint, params: dict[str, Any], timeout: float = 5.0) -> Any:
        addr = endpoint.address
        t = time.time()
        if addr.startswith("ble:"):
            temp_c = 21.0 + 2.5 * math.sin(self._phase(t, 86400)) + self._jitter(t, 0.15)
            rh = 42.0 + 6.0 * math.sin(self._phase(t, 86400) + 1.3) + self._jitter(t, 0.6)
            p_pa = 101_325 + 400 * math.sin(self._phase(t, 3 * 86400)) + self._jitter(t, 20)
            # Exactly as a GATT read would return them: little-endian raw ints.
            return {
                "ts": t,
                "characteristics": {
                    "00002a6e-0000-1000-8000-00805f9b34fb": int(round(temp_c * 100))
                    .to_bytes(2, "little", signed=True)
                    .hex(),
                    "00002a6f-0000-1000-8000-00805f9b34fb": int(round(rh * 100))
                    .to_bytes(2, "little")
                    .hex(),
                    "00002a6d-0000-1000-8000-00805f9b34fb": int(round(p_pa * 10))
                    .to_bytes(4, "little")
                    .hex(),
                },
            }
        if addr.startswith("mdns:"):
            lux = max(0.0, 600 * math.sin(self._phase(t, 86400) - 0.4)) + self._jitter(t, 8)
            occupied = (int(t // 300) + self._seed) % 3 != 0
            return {
                "ts": t,
                "body": {
                    "dev": "openthing-3f2a",
                    "up": int(t - self._start) + 4_213,
                    "l": round(lux, 1),
                    "o": 1 if occupied else 0,
                    "b": round(3.71 + 0.3 * math.cos(self._phase(t, 7 * 86400)), 2),
                },
            }
        if addr.startswith("usb:"):
            raise PermissionError(
                "raw IQ capture is not a read; attach a demodulator process instead"
            )
        raise KeyError(f"unknown simulated endpoint {addr}")

    # ---- internals ---------------------------------------------------------

    def _phase(self, t: float, period_s: float) -> float:
        return 2 * math.pi * ((t - self._start) % period_s) / period_s

    def _jitter(self, t: float, scale: float) -> float:
        rng = random.Random(f"{self._seed}:{int(t)}")
        return rng.gauss(0.0, scale)

    def _rssi(self, base: int) -> int:
        return base + random.Random(f"{self._seed}:{int(time.time() // 10)}").randint(-4, 4)
