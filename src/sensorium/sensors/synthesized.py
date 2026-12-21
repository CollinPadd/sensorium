"""Adapter sensors: an endpoint, a transport, and a parse function the agent wrote.

Each adapter lives in its own directory under ``adapters/``:

    adapters/envsense_ble/
        manifest.json   endpoint, kind_prefix, read_params, status, clean_runs
        adapter.py      def parse(raw) -> list[dict]

Quarantine is enforced here. A quarantined adapter's observations are recorded
with confidence capped at 0.6 so downstream reasoning treats them as
provisional; after ``PROMOTE_AFTER`` consecutive clean samples it is promoted
and the cap is lifted. A sample that raises resets the count. The agent can see
all of this and may choose to rewrite an adapter that keeps failing.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sensorium.acquisition.sandbox import SandboxViolation, run_adapter
from sensorium.observations import Observation

if TYPE_CHECKING:
    from sensorium.transports import Endpoint, TransportRegistry

PROMOTE_AFTER = 5
QUARANTINE_CONFIDENCE_CAP = 0.6


class AdapterSensor:
    def __init__(self, directory: Path, transports: TransportRegistry) -> None:
        self.dir = directory
        self._transports = transports
        self.manifest: dict[str, Any] = json.loads(
            (directory / "manifest.json").read_text(encoding="utf-8")
        )
        self.source: str = (directory / "adapter.py").read_text(encoding="utf-8")
        self.id = f"adapter:{self.manifest['name']}"
        self.kind_prefix: str = self.manifest["kind_prefix"]

    @property
    def status(self) -> str:
        return self.manifest.get("status", "quarantine")

    @property
    def endpoint(self) -> Endpoint:
        from sensorium.transports import Endpoint

        e = self.manifest["endpoint"]
        return Endpoint(
            transport=e["transport"], address=e["address"], descriptor=e.get("descriptor", {})
        )

    def sample(self) -> list[Observation]:
        transport = self._transports.get(self.endpoint.transport)
        ok, why = transport.available()
        if not ok:
            raise RuntimeError(f"transport {transport.name} unavailable: {why}")
        try:
            raw = transport.read(self.endpoint, self.manifest.get("read_params", {}))
            records = run_adapter(self.source, raw)
        except (SandboxViolation, Exception) as exc:
            self._note_failure(str(exc))
            raise
        now = time.time()
        cap = 1.0 if self.status == "trusted" else QUARANTINE_CONFIDENCE_CAP
        out = []
        for r in records:
            conf = min(float(r.get("confidence", 1.0)), cap)
            out.append(
                Observation(
                    sensor=self.id,
                    kind=r["kind"],
                    value=r["value"],
                    entity=r.get("entity"),
                    confidence=conf,
                    ts=now,
                )
            )
        self._note_success()
        return out

    # ---- quarantine bookkeeping -------------------------------------------

    def _note_success(self) -> None:
        if self.status == "trusted":
            return
        self.manifest["clean_runs"] = int(self.manifest.get("clean_runs", 0)) + 1
        if self.manifest["clean_runs"] >= PROMOTE_AFTER:
            self.manifest["status"] = "trusted"
            self.manifest["promoted_at"] = time.time()
        self._save()

    def _note_failure(self, msg: str) -> None:
        self.manifest["clean_runs"] = 0
        self.manifest["failures"] = int(self.manifest.get("failures", 0)) + 1
        self.manifest["last_error"] = msg[:500]
        self.manifest["last_error_at"] = time.time()
        self._save()

    def _save(self) -> None:
        (self.dir / "manifest.json").write_text(
            json.dumps(self.manifest, indent=2), encoding="utf-8"
        )

    def describe(self) -> str:
        m = self.manifest
        extra = ""
        if m.get("last_error"):
            extra = f"  last_error={m['last_error'][:80]!r}"
        return (
            f"{self.id}  prefix={self.kind_prefix}  status={self.status}"
            f"  clean_runs={m.get('clean_runs', 0)}  failures={m.get('failures', 0)}"
            f"  endpoint={self.endpoint.id}{extra}"
        )


def load_adapters(adapters_dir: Path, transports: TransportRegistry) -> list[AdapterSensor]:
    out: list[AdapterSensor] = []
    if not adapters_dir.is_dir():
        return out
    for d in sorted(adapters_dir.iterdir()):
        if (d / "manifest.json").is_file() and (d / "adapter.py").is_file():
            try:
                out.append(AdapterSensor(d, transports))
            except (ValueError, KeyError, OSError):
                continue  # a corrupt adapter dir is skipped, not fatal
    return out


def retire_adapter(adapters_dir: Path, name: str) -> bool:
    """Mark an adapter retired without deleting its source (the agent may want it back)."""
    d = adapters_dir / name
    mp = d / "manifest.json"
    if not mp.is_file():
        return False
    m = json.loads(mp.read_text(encoding="utf-8"))
    m["status"] = "retired"
    m["retired_at"] = time.time()
    mp.write_text(json.dumps(m, indent=2), encoding="utf-8")
    return True
