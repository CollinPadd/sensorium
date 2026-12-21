"""mDNS / DNS-SD via ``zeroconf`` (``pip install sensorium[mdns]``).

Discovery browses the meta-service to learn which service types exist on the
LAN, then browses each. Probing resolves addresses and TXT records; when a
service looks like HTTP it also fetches the path named in TXT (or ``/``) once,
read-only, so the agent has a sample payload to reason about.
"""

from __future__ import annotations

import json
import time
import urllib.request
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sensorium.transports import Endpoint

_META = "_services._dns-sd._udp.local."
_HTTP_LIKE = ("_http._tcp.local.", "_openthing._tcp.local.", "_hap._tcp.local.")


class MdnsTransport:
    name = "mdns"

    def available(self) -> tuple[bool, str]:
        try:
            import zeroconf  # noqa: F401

            return True, ""
        except ImportError:
            return False, "zeroconf not installed; pip install sensorium[mdns]"

    def discover(self, timeout: float = 5.0) -> list[Endpoint]:
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf

        from sensorium.transports import Endpoint

        zc = Zeroconf()
        types: set[str] = set()
        services: dict[str, tuple[str, str]] = {}  # name -> (type, name)

        class _Types(ServiceListener):
            def add_service(self, zc_, type_, name):  # type: ignore[no-untyped-def]
                types.add(name)

            def remove_service(self, *_):  # type: ignore[no-untyped-def]
                pass

            def update_service(self, *_):  # type: ignore[no-untyped-def]
                pass

        class _Instances(ServiceListener):
            def add_service(self, zc_, type_, name):  # type: ignore[no-untyped-def]
                services[name] = (type_, name)

            def remove_service(self, *_):  # type: ignore[no-untyped-def]
                pass

            def update_service(self, *_):  # type: ignore[no-untyped-def]
                pass

        try:
            ServiceBrowser(zc, _META, _Types())
            time.sleep(min(timeout, 2.0))
            for t in list(types):
                ServiceBrowser(zc, t, _Instances())
            time.sleep(max(0.5, timeout - 2.0))
            now = time.time()
            out = []
            for name, (type_, _) in services.items():
                info = zc.get_service_info(type_, name, timeout=1500)
                out.append(
                    Endpoint(
                        transport="mdns",
                        address=name,
                        descriptor={
                            "medium": "mdns",
                            "service": type_,
                            "host": info.server if info else None,
                            "port": info.port if info else None,
                            "addresses": info.parsed_addresses() if info else [],
                            "txt": _txt(info) if info else {},
                        },
                        seen_at=now,
                    )
                )
            return out
        finally:
            zc.close()

    def probe(self, endpoint: Endpoint, timeout: float = 10.0) -> dict[str, Any]:
        desc = dict(endpoint.descriptor)
        if desc.get("service") in _HTTP_LIKE and desc.get("addresses") and desc.get("port"):
            try:
                desc["samples"] = [self.read(endpoint, {}, timeout=timeout)]
            except Exception as exc:
                desc["read_error"] = f"{type(exc).__name__}: {exc}"
        return desc

    def read(self, endpoint: Endpoint, params: dict[str, Any], timeout: float = 5.0) -> Any:
        desc = endpoint.descriptor
        host = (desc.get("addresses") or [desc.get("host")])[0]
        port = desc.get("port")
        path = params.get("path") or desc.get("txt", {}).get("path") or "/"
        if not host or not port:
            raise ValueError("endpoint has no resolved address/port")
        url = f"http://{host}:{port}{path}"
        req = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - LAN GET
            raw = resp.read(64_000)
            ctype = resp.headers.get("Content-Type", "")
        body: Any
        try:
            body = json.loads(raw)
        except ValueError:
            body = raw.decode("utf-8", errors="replace")
        return {"ts": time.time(), "url": url, "content_type": ctype, "body": body}


def _txt(info: Any) -> dict[str, str]:
    out = {}
    for k, v in (info.properties or {}).items():
        key = k.decode("utf-8", "replace") if isinstance(k, bytes) else str(k)
        val = (
            v.decode("utf-8", "replace") if isinstance(v, bytes) else ("" if v is None else str(v))
        )
        out[key] = val
    return out
