"""Standing watches: the generalization of "check the USB bus every evening".

The point of these tests is that arrival is one predicate among several, and
the ones that are *not* arrivals (silence, accumulation, return) work the same
way through the same table.
"""

from __future__ import annotations

import time

import pytest

from sensorium.observations import Observation, ObservationStore
from sensorium.transports import Endpoint
from sensorium.watch import WatchContext, WatchTable, evaluate, validate_predicate

SDR = {"type": "endpoint_present", "transport": "usb", "match": {"vid": "0bda", "pid": "2838"}}


def _ctx(conn, endpoints=None, now=None):
    return WatchContext(
        endpoints=endpoints or [],
        observations=ObservationStore(conn),
        now=now if now is not None else time.time(),
    )


def _dongle():
    return Endpoint("usb", "0bda:2838", {"vid": "0BDA", "pid": "2838", "product": "RTL2838UHIDIR"})


# ---- the arrival case, now just one predicate -------------------------------


def test_endpoint_present_fires_once_and_retires(conn):
    watches = WatchTable(conn)
    w = watches.register(note="I asked for an SDR two weeks ago.", predicate=SDR)
    assert watches.evaluate_all(_ctx(conn)) == []

    fired = watches.evaluate_all(_ctx(conn, [_dongle()]))
    assert len(fired) == 1
    got, evidence = fired[0]
    assert got.id == w.id and got.fired_count == 1 and got.retired
    assert evidence["endpoint"] == "usb:0bda:2838"
    # Retired, so it does not fire again even though the dongle is still there.
    assert watches.evaluate_all(_ctx(conn, [_dongle()])) == []


def test_simulated_medium_satisfies_a_usb_predicate(conn):
    ep = Endpoint("simulated", "usb:0bda:2838", {"medium": "usb", "vid": "0bda", "pid": "2838"})
    assert evaluate(SDR, _ctx(conn, [ep])) is not None


def test_watch_fulfills_linked_request_only_through_runtime(conn):
    """The ledger link is stored; firing the link is the runtime's job."""
    from sensorium.acquisition.requests import RequestLedger

    ledger = RequestLedger(conn)
    req = ledger.file(title="SDR", question="q", rationale="r", kind="hardware", spec={})
    w = WatchTable(conn).register(note="n", predicate=SDR, request_id=req.id)
    assert w.request_id == req.id
    assert ledger.get(req.id).status == "open"


# ---- the cases that are not arrivals ----------------------------------------


def test_silence_fires_when_a_sense_goes_quiet(conn):
    store = ObservationStore(conn)
    now = time.time()
    store.record(Observation(sensor="s", kind="env.temperature_c", value={"c": 21}, ts=now - 7200))
    p = {"type": "silence", "kind_prefix": "env.", "secs": 3600}
    evidence = evaluate(p, _ctx(conn, now=now))
    assert evidence is not None and evidence["quiet_for_secs"] == 7200

    # A fresh reading un-fires it.
    store.record(Observation(sensor="s", kind="env.temperature_c", value={"c": 22}, ts=now - 60))
    assert evaluate(p, _ctx(conn, now=now)) is None


def test_silence_does_not_fire_when_nothing_was_ever_heard(conn):
    # Never having a sense is not the same as losing one; that is kind_exists.
    p = {"type": "silence", "kind_prefix": "ais.", "secs": 60}
    assert evaluate(p, _ctx(conn)) is None


def test_count_reaches_is_a_cultivation_milestone(conn):
    store = ObservationStore(conn)
    p = {"type": "count_reaches", "kind_prefix": "ais.position", "n": 5}
    for i in range(4):
        store.record(Observation(sensor="s", kind="ais.position", value={"i": i}))
    assert evaluate(p, _ctx(conn)) is None
    store.record(Observation(sensor="s", kind="ais.position", value={"i": 4}))
    assert evaluate(p, _ctx(conn)) == {"count": 5, "target": 5}


def test_threshold_reads_latest_value_by_field_path(conn):
    store = ObservationStore(conn)
    now = time.time()
    store.record(
        Observation(sensor="s", kind="self.thermal_c", value={"soc": {"cpu": 71.0}}, ts=now - 10)
    )
    p = {"type": "threshold", "kind": "self.thermal_c", "field": "soc.cpu", "op": ">", "value": 70}
    ev = evaluate(p, _ctx(conn, now=now))
    assert ev is not None and ev["observed"] == 71.0
    assert evaluate({**p, "value": 80}, _ctx(conn, now=now)) is None


def test_threshold_ignores_non_numeric_and_bool(conn):
    store = ObservationStore(conn)
    store.record(Observation(sensor="s", kind="room.occupied", value={"o": True}))
    p = {"type": "threshold", "kind": "room.occupied", "field": "o", "op": ">", "value": 0}
    assert evaluate(p, _ctx(conn)) is None


def test_entity_seen_fires_when_something_named_returns(conn):
    store = ObservationStore(conn)
    p = {"type": "entity_seen", "entity": "366123456", "kind_prefix": "ais."}
    assert evaluate(p, _ctx(conn)) is None
    store.record(
        Observation(sensor="s", kind="ais.position", value={"lat": 47.6}, entity="366123456")
    )
    ev = evaluate(p, _ctx(conn))
    assert ev is not None and ev["entity"] == "366123456"


def test_kind_exists_fires_on_a_new_sense(conn):
    store = ObservationStore(conn)
    p = {"type": "kind_exists", "kind_prefix": "ais."}
    assert evaluate(p, _ctx(conn)) is None
    store.record(Observation(sensor="s", kind="ais.position", value={}))
    assert evaluate(p, _ctx(conn))["kinds"][0]["kind"] == "ais.position"


def test_endpoint_absent_fires_when_something_relied_on_goes_away(conn):
    p = {"type": "endpoint_absent", "transport": "ble", "match": {"local_name": "EnvSense-01"}}
    present = [Endpoint("ble", "AA:BB", {"local_name": "EnvSense-01"})]
    assert evaluate(p, _ctx(conn, present)) is None
    assert evaluate(p, _ctx(conn, [])) is not None


def test_module_importable(conn):
    assert evaluate({"type": "module_importable", "module": "json"}, _ctx(conn)) is not None
    assert evaluate({"type": "module_importable", "module": "nope_xyz"}, _ctx(conn)) is None


# ---- mechanics --------------------------------------------------------------


def test_recurring_watch_respects_cooldown(conn):
    store = ObservationStore(conn)
    store.record(Observation(sensor="s", kind="env.temperature_c", value={"c": 30}))
    watches = WatchTable(conn)
    watches.register(
        note="too warm",
        predicate={
            "type": "threshold",
            "kind": "env.temperature_c",
            "field": "c",
            "op": ">",
            "value": 28,
        },
        mode="recurring",
        cooldown_secs=3600,
    )
    t0 = time.time()
    assert len(watches.evaluate_all(_ctx(conn, now=t0))) == 1
    assert watches.evaluate_all(_ctx(conn, now=t0 + 60)) == []  # inside cooldown
    assert len(watches.evaluate_all(_ctx(conn, now=t0 + 3700))) == 1  # past it
    assert not watches.get(watches.list()[0].id).retired  # recurring never retires


def test_retire_and_manual_retire(conn):
    watches = WatchTable(conn)
    w = watches.register(note="n", predicate=SDR)
    assert watches.retire(w.id)
    assert not watches.retire(w.id)
    assert watches.evaluate_all(_ctx(conn, [_dongle()])) == []
    assert watches.list(active_only=True) == []
    assert len(watches.list()) == 1


def test_a_bad_predicate_records_an_error_without_killing_the_wake(conn):
    watches = WatchTable(conn)
    w = watches.register(note="n", predicate=SDR)
    # Corrupt it behind the table's back, as a hand-edited db might be.
    conn.execute("UPDATE watches SET predicate = ? WHERE id = ?", ('{"type":"threshold"}', w.id))
    assert watches.evaluate_all(_ctx(conn)) == []
    row = conn.execute("SELECT last_error FROM watches WHERE id = ?", (w.id,)).fetchone()
    assert row["last_error"]


@pytest.mark.parametrize(
    "predicate, needle",
    [
        ({"type": "nope"}, "predicate type must be"),
        ({"type": "endpoint_present"}, "non-empty 'match'"),
        ({"type": "count_reaches", "kind_prefix": "a.", "n": 0}, "n >= 1"),
        ({"type": "threshold", "kind": "k", "field": "f", "op": "~", "value": 1}, "op must be"),
        ({"type": "threshold", "kind": "k", "field": "f", "op": ">", "value": "hot"}, "numeric"),
        ({"type": "silence", "kind_prefix": "a.", "secs": 5}, "'secs' >= 60"),
        ({"type": "kind_exists", "kind_prefix": "  "}, "non-empty"),
    ],
)
def test_predicate_validation(predicate, needle):
    with pytest.raises(ValueError) as exc:
        validate_predicate(predicate)
    assert needle in str(exc.value)


def test_watch_requires_a_note_and_a_real_cooldown(conn):
    watches = WatchTable(conn)
    with pytest.raises(ValueError, match="needs a note"):
        watches.register(note="   ", predicate=SDR)
    with pytest.raises(ValueError, match="cooldown"):
        watches.register(note="n", predicate=SDR, mode="recurring", cooldown_secs=10)
    with pytest.raises(ValueError, match="mode must be"):
        watches.register(note="n", predicate=SDR, mode="forever")


def test_render_carries_the_agents_own_reason(conn):
    w = WatchTable(conn).register(
        note="Because nothing I can reach tells me about the water.", predicate=SDR
    )
    text = w.render()
    assert "Because nothing I can reach" in text and "endpoint_present" in text
