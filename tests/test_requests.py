from __future__ import annotations

import pytest

from sensorium.acquisition.requests import RequestLedger


def _file(ledger, **kw):
    base = dict(
        title="RTL-SDR dongle",
        question="Which vessels pass within VHF range, and on what schedule?",
        rationale="AIS is unencrypted and carries each vessel's own GPS fix.",
        kind="hardware",
        spec={"device": "RTL-SDR Blog V4", "est_cost_usd": 40},
    )
    base.update(kw)
    return ledger.file(**base)


def test_lifecycle_open_approve_fulfill(conn):
    ledger = RequestLedger(conn)
    req = _file(ledger)
    assert req.status == "open"

    ledger.decide(req.id, approve=True, note="ordered 12/20")
    assert ledger.get(req.id).status == "approved"

    # Fulfillment is driven from outside: a watch firing, or the operator.
    got = ledger.fulfill(req.id)
    assert got.status == "fulfilled" and got.fulfilled_at is not None


def test_a_request_carries_no_checking_logic(conn):
    """The ledger must not grow an arrival check again; watches own that."""
    req = _file(RequestLedger(conn))
    assert not hasattr(req, "arrival_check")
    assert "arrival" not in req.render().lower()


def test_deny_and_cannot_redecide(conn):
    ledger = RequestLedger(conn)
    req = _file(ledger)
    ledger.decide(req.id, approve=False, note="not this month")
    with pytest.raises(ValueError):
        ledger.decide(req.id, approve=True)
    assert ledger.get(req.id).decision_note == "not this month"


def test_withdraw(conn):
    ledger = RequestLedger(conn)
    req = _file(ledger)
    assert ledger.withdraw(req.id, "found another way").status == "withdrawn"
    with pytest.raises(ValueError):
        ledger.withdraw(req.id)


def test_fulfill_unknown_request_is_none(conn):
    assert RequestLedger(conn).fulfill("nope") is None


def test_validation(conn):
    ledger = RequestLedger(conn)
    with pytest.raises(ValueError):
        _file(ledger, kind="wish")
    with pytest.raises(ValueError):
        _file(ledger, question="  ")
    with pytest.raises(ValueError):
        _file(ledger, title="")
