"""End-to-end without the API: simulated transport -> hand-written adapter -> store."""

from __future__ import annotations

import json
import time

from sensorium.acquisition.synthesis import (
    AdapterSpec,
    ValidationReport,
    save_adapter,
    validate_adapter,
)
from sensorium.observations import ObservationStore
from sensorium.sensors import SensorRegistry
from sensorium.sensors.synthesized import PROMOTE_AFTER, AdapterSensor, load_adapters
from sensorium.transports import TransportRegistry

ENV_ADAPTER = """
import struct
def parse(raw):
    c = raw["characteristics"]
    t = struct.unpack("<h", bytes.fromhex(c["00002a6e-0000-1000-8000-00805f9b34fb"]))[0] / 100
    h = struct.unpack("<H", bytes.fromhex(c["00002a6f-0000-1000-8000-00805f9b34fb"]))[0] / 100
    p = struct.unpack("<I", bytes.fromhex(c["00002a6d-0000-1000-8000-00805f9b34fb"]))[0] / 10
    e = "envsense-01"
    return [
        {"kind": "env.temperature_c", "value": {"c": t}, "entity": e},
        {"kind": "env.humidity_pct", "value": {"pct": h}, "entity": e},
        {"kind": "env.pressure_pa", "value": {"pa": p}, "entity": e},
    ]
"""


def _sim_registry(start_time=None, **kw):
    settings = {"sim_seed": 3}
    if start_time is not None:
        settings["sim_start"] = start_time
    return TransportRegistry(("simulated",), settings)


def test_simulated_dongle_arrives_after_delay():
    early = _sim_registry(start_time=time.time())
    assert not any("usb:" in e.address for e in early.discover_all())
    late = _sim_registry(start_time=time.time() - 10_000)
    assert any("usb:" in e.address for e in late.discover_all())


def test_validate_and_save_then_sample_through_registry(tmp_path, conn):
    reg = _sim_registry()
    ep = next(e for e in reg.discover_all() if e.address.startswith("ble:"))
    probe = reg.get("simulated").probe(ep)
    spec = AdapterSpec(
        name="envsense_ble",
        kind_prefix="env",
        description="d",
        read_params={"char": "all"},
        source=ENV_ADAPTER,
    )

    report = validate_adapter(spec, probe)
    assert report.ok, report.render()
    assert set(report.kinds) == {"env.temperature_c", "env.humidity_pct", "env.pressure_pa"}

    adir = tmp_path / "adapters"
    save_adapter(adir, spec, ep, report)
    sensors = load_adapters(adir, reg)
    assert len(sensors) == 1 and sensors[0].status == "quarantine"

    registry = SensorRegistry()
    registry.register(sensors[0])
    store = ObservationStore(conn)
    obs, errors = registry.sample_all()
    assert not errors
    store.record_many(obs)
    got = store.query(kind="env.temperature_c")
    assert got and got[0].confidence <= 0.6  # quarantined
    assert 15 < got[0].value["c"] < 28


def test_quarantine_promotes_after_clean_runs(tmp_path):
    reg = _sim_registry()
    ep = next(e for e in reg.discover_all() if e.address.startswith("ble:"))
    spec = AdapterSpec(
        name="envsense_ble",
        kind_prefix="env",
        description="d",
        read_params={"char": "all"},
        source=ENV_ADAPTER,
    )
    save_adapter(tmp_path, spec, ep, ValidationReport(ok=True))
    s = AdapterSensor(tmp_path / "envsense_ble", reg)
    for _ in range(PROMOTE_AFTER):
        s.sample()
    assert s.status == "trusted"
    assert s.sample()[0].confidence == 1.0
    m = json.loads((tmp_path / "envsense_ble" / "manifest.json").read_text())
    assert m["status"] == "trusted"


def test_failing_adapter_resets_clean_runs(tmp_path):
    reg = _sim_registry()
    ep = next(e for e in reg.discover_all() if e.address.startswith("ble:"))
    bad = "def parse(raw):\n    return [{'kind': 'env.x', 'value': {'v': raw['nope']}}]\n"
    spec = AdapterSpec(name="bad", kind_prefix="env", description="d", source=bad)
    save_adapter(tmp_path, spec, ep, ValidationReport(ok=False))
    s = AdapterSensor(tmp_path / "bad", reg)
    try:
        s.sample()
    except Exception:
        pass
    m = json.loads((tmp_path / "bad" / "manifest.json").read_text())
    assert m["failures"] == 1 and m["clean_runs"] == 0 and "KeyError" in m["last_error"]


def test_validation_rejects_kind_outside_prefix():
    reg = _sim_registry()
    ep = next(e for e in reg.discover_all() if e.address.startswith("mdns:"))
    probe = reg.get("simulated").probe(ep)
    src = "def parse(raw):\n    return [{'kind': 'other.thing', 'value': {}}]\n"
    report = validate_adapter(
        AdapterSpec(name="x", kind_prefix="room", description="d", source=src), probe
    )
    assert not report.ok and "not under prefix" in report.render()
