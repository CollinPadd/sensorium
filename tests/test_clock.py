from __future__ import annotations

import time

import pytest

from sensorium.clock import WakeTable


def test_schedule_and_due(conn):
    wakes = WakeTable(conn)
    w = wakes.schedule("check the USB bus for the dongle", in_secs=-1)  # already due
    later = wakes.schedule("weekly summary", in_secs=3600)
    due = wakes.due()
    assert [x.id for x in due] == [w.id]
    assert wakes.next_fire_at() == pytest.approx(w.fire_at)
    assert {x.id for x in wakes.pending()} == {w.id, later.id}


def test_recurring_wake_rearms_relative_to_schedule_not_firing(conn):
    wakes = WakeTable(conn)
    base = time.time() - 10_000  # scheduled long ago, fired very late
    w = wakes.schedule("nightly", at=base, recur_secs=3600)
    nxt = wakes.mark_fired(w)
    assert nxt is not None and nxt.pending
    # Next firing lands on the original cadence, in the future.
    assert nxt.fire_at > time.time()
    assert (nxt.fire_at - base) % 3600 == pytest.approx(0, abs=1e-6)
    assert not wakes.due()


def test_cancel_only_affects_pending(conn):
    wakes = WakeTable(conn)
    w = wakes.schedule("x", in_secs=-1)
    assert wakes.cancel(w.id)
    assert not wakes.due()
    assert not wakes.cancel(w.id)


def test_refuses_degenerate_wakes(conn):
    wakes = WakeTable(conn)
    with pytest.raises(ValueError):
        wakes.schedule("   ", in_secs=10)
    with pytest.raises(ValueError):
        wakes.schedule("poll", in_secs=10, recur_secs=5)
    with pytest.raises(ValueError):
        wakes.schedule("both", in_secs=10, at=time.time())
