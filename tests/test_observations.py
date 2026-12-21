from __future__ import annotations

import time

import pytest

from sensorium.observations import Observation, ObservationStore, summarize


def test_record_and_query_roundtrip(conn):
    store = ObservationStore(conn)
    now = time.time()
    store.record(
        Observation(
            sensor="s", kind="env.temperature_c", value={"c": 21.4}, entity="dev1", ts=now - 10
        )
    )
    store.record(
        Observation(sensor="s", kind="env.humidity_pct", value={"pct": 40.0}, entity="dev1", ts=now)
    )
    got = store.query(kind_prefix="env.")
    assert [o.kind for o in got] == ["env.humidity_pct", "env.temperature_c"]  # newest first
    assert store.query(entity="dev1", kind="env.temperature_c")[0].value == {"c": 21.4}
    assert store.count() == 2


def test_kinds_and_entities_are_read_back_out_of_the_data(conn):
    store = ObservationStore(conn)
    for i in range(3):
        store.record(Observation(sensor="a", kind="rf.ap_sighting", value={}, entity=f"bssid{i}"))
    store.record(Observation(sensor="b", kind="self.load", value={"1m": 0.2}))
    kinds = {k: n for k, n, _ in store.kinds()}
    assert kinds == {"rf.ap_sighting": 3, "self.load": 1}
    ents = [e for e, _, _ in store.entities("rf.")]
    assert sorted(ents) == ["bssid0", "bssid1", "bssid2"]


def test_span_none_when_empty(conn):
    assert ObservationStore(conn).span() is None


def test_invalid_observation_rejected():
    with pytest.raises(ValueError):
        Observation(sensor="s", kind="has space", value={})
    with pytest.raises(ValueError):
        Observation(sensor="s", kind="ok", value={}, confidence=1.5)


def test_summarize_elides_tail():
    obs = [Observation(sensor="s", kind="k.x", value={"i": i}) for i in range(20)]
    text = summarize(obs, limit=5)
    assert text.count("\n") == 5
    assert "15 older" in text
