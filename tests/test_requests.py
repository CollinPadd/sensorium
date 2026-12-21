from __future__ import annotations

import pytest

from sensorium.acquisition.requests import RequestLedger, evaluate_arrival
from sensorium.transports import Endpoint

SDR_CHECK = {"transport": "usb", "match": {"vid": "0bda", "pid": "2838"}}


def _file(ledger, **kw):
    base = dict(
        title="RTL-SDR dongle",
        question="Which vessels pass within VHF range, and on what schedule?",
        rationale="AIS is unencrypted and carries each vessel's own GPS fix.",
        kind="hardware",
        spec={"device": "RTL-SDR Blog V4", "est_cost_usd": 40},
        arrival_check=SDR_CHECK,
    )
    base.update(kw)
    return ledger.file(**base)


def test_lifecycle_open_approve_fulfill(conn):
    ledger = RequestLedger(conn)
    req = _file(ledger)
    assert req.status == "open"
    assert ledger.check_arrivals([]) == []  # not approved yet, so not watched

    ledger.decide(req.id, approve=True, note="ordered 12/20")
    # Approved, but the device is not on the bus yet.
    assert (
        ledger.check_arrivals([Endpoint("usb", "1d6b:0002", {"vid": "1d6b", "pid": "0002"})]) == []
    )

    arrived = ledger.check_arrivals(
        [Endpoint("usb", "0bda:2838", {"vid": "0BDA", "pid": "2838", "product": "RTL2838UHIDIR"})]
    )
    assert len(arrived) == 1
    got, evidence = arrived[0]
    assert got.status == "fulfilled"
    assert evidence["endpoint"] == "usb:0bda:2838"
    # Idempotent: a fulfilled request is no longer watched.
    assert (
        ledger.check_arrivals([Endpoint("usb", "0bda:2838", {"vid": "0bda", "pid": "2838"})]) == []
    )


def test_simulated_medium_satisfies_usb_check():
    ep = Endpoint("simulated", "usb:0bda:2838", {"medium": "usb", "vid": "0bda", "pid": "2838"})
    assert evaluate_arrival(SDR_CHECK, [ep]) is not None


def test_import_check():
    assert evaluate_arrival({"import": "json"}, []) == {"import": "json"}
    assert evaluate_arrival({"import": "definitely_not_a_module_xyz"}, []) is None


def test_deny_and_cannot_redecide(conn):
    ledger = RequestLedger(conn)
    req = _file(ledger)
    ledger.decide(req.id, approve=False, note="not this month")
    with pytest.raises(ValueError):
        ledger.decide(req.id, approve=True)
    assert ledger.get(req.id).decision_note == "not this month"


def test_validation(conn):
    ledger = RequestLedger(conn)
    with pytest.raises(ValueError):
        _file(ledger, kind="wish")
    with pytest.raises(ValueError):
        _file(ledger, arrival_check={"transport": "usb"})  # no match
    with pytest.raises(ValueError):
        _file(ledger, question="  ")
