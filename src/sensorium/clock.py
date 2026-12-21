"""Wakes: scheduled intentions that outlive the context that made them.

The pattern comes from an autonomous agent that asked for an RTL-SDR dongle and
then checked the USB bus for it every evening for two weeks. Nothing in a
transcript survives that long. A row in a table does. So a wake is a database
record with three parts -- *when* to wake, *why* (the intent, in the agent's own
words), and optionally *how often* -- and the runtime's only job at wake time
is to hand the intent back to the agent as the first thing it reads.
"""

from __future__ import annotations

import sqlite3
import time
import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class Wake:
    id: str
    fire_at: float
    intent: str
    created_at: float
    recur_secs: float | None = None
    fired_at: float | None = None
    cancelled: bool = False

    @property
    def pending(self) -> bool:
        return self.fired_at is None and not self.cancelled


class WakeTable:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def schedule(
        self,
        intent: str,
        *,
        in_secs: float | None = None,
        at: float | None = None,
        recur_secs: float | None = None,
    ) -> Wake:
        if (in_secs is None) == (at is None):
            raise ValueError("pass exactly one of in_secs or at")
        if recur_secs is not None and recur_secs < 60:
            raise ValueError("recurrence under 60s is a poll loop, not a wake; refuse it")
        intent = intent.strip()
        if not intent:
            raise ValueError("a wake needs an intent; an empty wake is just a timer")
        now = time.time()
        fire_at = now + in_secs if in_secs is not None else float(at)  # type: ignore[arg-type]
        wake = Wake(
            id=uuid.uuid4().hex[:12],
            fire_at=fire_at,
            intent=intent,
            created_at=now,
            recur_secs=recur_secs,
        )
        self._conn.execute(
            "INSERT INTO wakes (id, fire_at, intent, created_at, recur_secs) VALUES (?,?,?,?,?)",
            (wake.id, wake.fire_at, wake.intent, wake.created_at, wake.recur_secs),
        )
        return wake

    def cancel(self, wake_id: str) -> bool:
        cur = self._conn.execute(
            "UPDATE wakes SET cancelled = 1 WHERE id = ? AND fired_at IS NULL AND cancelled = 0",
            (wake_id,),
        )
        return cur.rowcount > 0

    def due(self, now: float | None = None) -> list[Wake]:
        now = time.time() if now is None else now
        cur = self._conn.execute(
            "SELECT * FROM wakes WHERE fired_at IS NULL AND cancelled = 0 AND fire_at <= ?"
            " ORDER BY fire_at",
            (now,),
        )
        return [_row(r) for r in cur.fetchall()]

    def pending(self) -> list[Wake]:
        cur = self._conn.execute(
            "SELECT * FROM wakes WHERE fired_at IS NULL AND cancelled = 0 ORDER BY fire_at"
        )
        return [_row(r) for r in cur.fetchall()]

    def next_fire_at(self) -> float | None:
        cur = self._conn.execute(
            "SELECT MIN(fire_at) AS t FROM wakes WHERE fired_at IS NULL AND cancelled = 0"
        )
        t = cur.fetchone()["t"]
        return float(t) if t is not None else None

    def mark_fired(self, wake: Wake, now: float | None = None) -> Wake | None:
        """Record the firing; re-arm a recurring wake and return the successor."""
        now = time.time() if now is None else now
        self._conn.execute("UPDATE wakes SET fired_at = ? WHERE id = ?", (now, wake.id))
        if wake.recur_secs is None:
            return None
        # Re-arm relative to the scheduled time, not the actual firing time, so a
        # late wake does not drift the whole series.
        next_at = wake.fire_at + wake.recur_secs
        while next_at <= now:
            next_at += wake.recur_secs
        return self.schedule(wake.intent, at=next_at, recur_secs=wake.recur_secs)


def _row(r: sqlite3.Row) -> Wake:
    return Wake(
        id=r["id"],
        fire_at=float(r["fire_at"]),
        intent=r["intent"],
        created_at=float(r["created_at"]),
        recur_secs=float(r["recur_secs"]) if r["recur_secs"] is not None else None,
        fired_at=float(r["fired_at"]) if r["fired_at"] is not None else None,
        cancelled=bool(r["cancelled"]),
    )
