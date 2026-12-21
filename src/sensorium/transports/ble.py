"""Bluetooth Low Energy via ``bleak`` (``pip install sensorium[ble]``).

Discovery is a passive scan. Probing connects once, enumerates the GATT table,
and reads every characteristic that advertises ``read``; it never writes and
never subscribes. That table is what the agent sees when it decides whether a
device is worth understanding, and what driver synthesis is given to work from.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sensorium.transports import Endpoint


class BleTransport:
    name = "ble"

    def available(self) -> tuple[bool, str]:
        try:
            import bleak  # noqa: F401

            return True, ""
        except ImportError:
            return False, "bleak not installed; pip install sensorium[ble]"

    def discover(self, timeout: float = 5.0) -> list[Endpoint]:
        return _run(self._discover(timeout))

    def probe(self, endpoint: Endpoint, timeout: float = 10.0) -> dict[str, Any]:
        return _run(self._probe(endpoint, timeout))

    def read(self, endpoint: Endpoint, params: dict[str, Any], timeout: float = 5.0) -> Any:
        return _run(self._read(endpoint, params, timeout))

    # ---- async internals ---------------------------------------------------

    async def _discover(self, timeout: float) -> list[Endpoint]:
        from bleak import BleakScanner

        from sensorium.transports import Endpoint

        now = time.time()
        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
        out = []
        for address, (device, adv) in found.items():
            out.append(
                Endpoint(
                    transport="ble",
                    address=address,
                    descriptor={
                        "medium": "ble",
                        "local_name": adv.local_name or device.name,
                        "rssi": adv.rssi,
                        "service_uuids": list(adv.service_uuids),
                        "manufacturer_data": {
                            str(k): v.hex() for k, v in adv.manufacturer_data.items()
                        },
                        "service_data": {k: v.hex() for k, v in adv.service_data.items()},
                    },
                    seen_at=now,
                )
            )
        return out

    async def _probe(self, endpoint: Endpoint, timeout: float) -> dict[str, Any]:
        from bleak import BleakClient

        gatt: list[dict[str, Any]] = []
        async with BleakClient(endpoint.address, timeout=timeout) as client:
            for service in client.services:
                chars = []
                for ch in service.characteristics:
                    entry: dict[str, Any] = {
                        "uuid": ch.uuid,
                        "name": ch.description,
                        "properties": list(ch.properties),
                    }
                    if "read" in ch.properties:
                        try:
                            entry["sample_hex"] = (await client.read_gatt_char(ch)).hex()
                        except Exception as exc:  # encrypted / rejected reads are common
                            entry["read_error"] = type(exc).__name__
                    chars.append(entry)
                gatt.append(
                    {
                        "service": service.uuid,
                        "service_name": service.description,
                        "characteristics": chars,
                    }
                )
        return {**endpoint.descriptor, "gatt": gatt}

    async def _read(self, endpoint: Endpoint, params: dict[str, Any], timeout: float) -> Any:
        from bleak import BleakClient

        uuids = params.get("chars") or ([params["char"]] if params.get("char") else None)
        if not uuids:
            raise ValueError("ble read needs params['char'] or params['chars']")
        out: dict[str, str] = {}
        async with BleakClient(endpoint.address, timeout=timeout) as client:
            for u in uuids:
                out[u] = (await client.read_gatt_char(u)).hex()
        return {"ts": time.time(), "characteristics": out}


def _run(coro):  # type: ignore[no-untyped-def]
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # Already inside a loop (e.g. tests): run in a fresh thread-local loop.
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(asyncio.run, coro).result()
