"""USB enumeration -- the bus an agent once checked every evening for two weeks.

Three strategies, tried in order:

1. ``pyusb`` when installed (``pip install sensorium[usb]``).
2. sysfs on Linux and Android/Termux: ``/sys/bus/usb/devices`` is readable
   without root, which matters on a handheld where root is not on offer.
3. Otherwise: unavailable, with a reason the agent can act on.

USB is read-only here in the strongest sense -- this module never opens a
device, only enumerates. Anything that talks to a USB device (an SDR
demodulator, say) is a separate process the agent asks the operator to run.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sensorium.transports import Endpoint

_SYSFS = Path("/sys/bus/usb/devices")


class UsbTransport:
    name = "usb"

    def available(self) -> tuple[bool, str]:
        try:
            import usb.core  # noqa: F401

            return True, ""
        except ImportError:
            pass
        if _SYSFS.is_dir():
            return True, ""
        return False, "no pyusb and no /sys/bus/usb; install sensorium[usb] or run on Linux/Android"

    def discover(self, timeout: float = 5.0) -> list[Endpoint]:
        from sensorium.transports import Endpoint

        found: list[Endpoint] = []
        now = time.time()
        for dev in self._enumerate():
            found.append(
                Endpoint(
                    transport="usb",
                    address=f"{dev['vid']}:{dev['pid']}",
                    descriptor={"medium": "usb", **dev},
                    seen_at=now,
                )
            )
        return found

    def probe(self, endpoint: Endpoint, timeout: float = 10.0) -> dict[str, Any]:
        # Enumeration already captured everything that is safe to learn
        # without claiming the interface. Return it, plus a note.
        return {
            **endpoint.descriptor,
            "note": "USB descriptor only; this transport never claims interfaces. "
            "If this device needs a userspace driver (e.g. rtl_sdr), request "
            "a demodulator process via a capability request.",
        }

    def read(self, endpoint: Endpoint, params: dict[str, Any], timeout: float = 5.0) -> Any:
        raise PermissionError("the usb transport is enumerate-only; it does not read devices")

    # ---- internals ---------------------------------------------------------

    def _enumerate(self) -> list[dict[str, Any]]:
        try:
            import usb.core

            out = []
            for d in usb.core.find(find_all=True):
                out.append(
                    {
                        "vid": f"{d.idVendor:04x}",
                        "pid": f"{d.idProduct:04x}",
                        "manufacturer": _safe_str(d, "manufacturer"),
                        "product": _safe_str(d, "product"),
                        "bus": d.bus,
                        "device": d.address,
                    }
                )
            return out
        except ImportError:
            pass
        except Exception as exc:  # backend missing, permission denied, etc.
            if not _SYSFS.is_dir():
                raise RuntimeError(f"pyusb enumeration failed: {exc}") from exc
        return _enumerate_sysfs()


def _safe_str(dev: Any, attr: str) -> str | None:
    try:
        return getattr(dev, attr)
    except Exception:
        return None


def _enumerate_sysfs() -> list[dict[str, Any]]:
    out = []
    for d in sorted(_SYSFS.iterdir()):
        vid = _read(d / "idVendor")
        pid = _read(d / "idProduct")
        if not vid or not pid:
            continue  # interfaces and hubs' sub-entries lack these
        out.append(
            {
                "vid": vid,
                "pid": pid,
                "manufacturer": _read(d / "manufacturer"),
                "product": _read(d / "product"),
                "bus": _read_int(d / "busnum"),
                "device": _read_int(d / "devnum"),
                "sysfs": d.name,
            }
        )
    return out


def _read(p: Path) -> str | None:
    try:
        return p.read_text().strip()
    except OSError:
        return None


def _read_int(p: Path) -> int | None:
    v = _read(p)
    return int(v) if v and v.isdigit() else None
