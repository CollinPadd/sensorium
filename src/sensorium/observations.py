"""The one record type every sensor produces.

A deliberate constraint: adapters may not invent their own schemas. Whatever a
sensor is -- an AIS demodulator, a BLE thermometer, an adapter the agent wrote
itself last Tuesday -- it emits ``Observation`` rows and nothing else. That is
what makes an unknown future sensor queryable by the same tools as a known one,
and it is the whole reason the agent can extend itself without a code change
here.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Observation:
    """A single thing noticed, at a time, by a named sensor.

    ``kind`` is a dotted namespace (``transponder.position``, ``rf.ap_sighting``,
    ``acoustic.embedding``). ``entity`` is the stable identifier of the thing
    observed when one exists -- an MMSI, an ICAO hex, a BSSID -- and is what
    turns a pile of readings into a history of something.
    """

    sensor: str
    kind: str
    value: dict[str, Any]
    ts: float = field(default_factory=time.time)
    entity: str | None = None
    confidence: float = 1.0

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence must be in [0,1], got {self.confidence}")
        if not self.kind or " " in self.kind:
            raise ValueError(f"kind must be a non-empty dotted token, got {self.kind!r}")


class ObservationStore:
    """Append-only reads and writes over the ``observations`` table.

    There is no update and no delete. An observation is a claim about a moment;
    a later correction is a new observation, not an edit of the old one.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def record(self, obs: Observation) -> None:
        self.record_many([obs])

    def record_many(self, batch: Iterable[Observation]) -> int:
        rows = [
            (
                o.ts,
                o.sensor,
                o.kind,
                o.entity,
                json.dumps(o.value, separators=(",", ":")),
                o.confidence,
            )
            for o in batch
        ]
        if not rows:
            return 0
        self._conn.executemany(
            "INSERT INTO observations (ts, sensor, kind, entity, value, confidence)"
            " VALUES (?,?,?,?,?,?)",
            rows,
        )
        return len(rows)

    def query(
        self,
        *,
        kind: str | None = None,
        kind_prefix: str | None = None,
        entity: str | None = None,
        sensor: str | None = None,
        since: float | None = None,
        until: float | None = None,
        limit: int = 200,
    ) -> list[Observation]:
        clauses: list[str] = []
        params: list[Any] = []
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if kind_prefix:
            clauses.append("kind LIKE ?")
            params.append(f"{kind_prefix}%")
        if entity:
            clauses.append("entity = ?")
            params.append(entity)
        if sensor:
            clauses.append("sensor = ?")
            params.append(sensor)
        if since is not None:
            clauses.append("ts >= ?")
            params.append(since)
        if until is not None:
            clauses.append("ts <= ?")
            params.append(until)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 2000)))
        cur = self._conn.execute(
            f"SELECT ts, sensor, kind, entity, value, confidence FROM observations"
            f" {where} ORDER BY ts DESC LIMIT ?",
            params,
        )
        return [_row_to_obs(r) for r in cur.fetchall()]

    def kinds(self) -> list[tuple[str, int, float]]:
        """Every kind the store has ever seen, with count and most recent ts.

        This is how the agent learns what it can currently perceive without
        being told -- the sensorium is read back out of the data, not declared.
        """
        cur = self._conn.execute(
            "SELECT kind, COUNT(*) AS n, MAX(ts) AS newest FROM observations"
            " GROUP BY kind ORDER BY n DESC"
        )
        return [(r["kind"], r["n"], r["newest"]) for r in cur.fetchall()]

    def entities(self, kind_prefix: str, limit: int = 50) -> list[tuple[str, int, float]]:
        cur = self._conn.execute(
            "SELECT entity, COUNT(*) AS n, MAX(ts) AS newest FROM observations"
            " WHERE entity IS NOT NULL AND kind LIKE ?"
            " GROUP BY entity ORDER BY newest DESC LIMIT ?",
            (f"{kind_prefix}%", limit),
        )
        return [(r["entity"], r["n"], r["newest"]) for r in cur.fetchall()]

    def count(self, *, since: float | None = None, kind_prefix: str | None = None) -> int:
        clauses: list[str] = []
        params: list[Any] = []
        if since is not None:
            clauses.append("ts >= ?")
            params.append(since)
        if kind_prefix:
            clauses.append("kind LIKE ?")
            params.append(f"{kind_prefix}%")
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        cur = self._conn.execute(f"SELECT COUNT(*) AS n FROM observations{where}", params)
        return int(cur.fetchone()["n"])

    def span(self) -> tuple[float, float] | None:
        """Oldest and newest observation timestamps, or None when empty.

        Cultivation is a function of this span: most of what the agent can
        infer about schedules and rhythms is unavailable until it is wide.
        """
        cur = self._conn.execute("SELECT MIN(ts) AS lo, MAX(ts) AS hi FROM observations")
        row = cur.fetchone()
        if row["lo"] is None:
            return None
        return float(row["lo"]), float(row["hi"])


def _row_to_obs(r: sqlite3.Row) -> Observation:
    return Observation(
        ts=float(r["ts"]),
        sensor=r["sensor"],
        kind=r["kind"],
        entity=r["entity"],
        value=json.loads(r["value"]),
        confidence=float(r["confidence"]),
    )


def summarize(observations: Sequence[Observation], limit: int = 12) -> str:
    """Compact rendering for a prompt. Keeps newest first and elides the tail."""
    if not observations:
        return "(none)"
    lines = []
    for o in observations[:limit]:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(o.ts))
        ent = f" [{o.entity}]" if o.entity else ""
        lines.append(f"{stamp} {o.kind}{ent} {json.dumps(o.value, separators=(',', ':'))}")
    if len(observations) > limit:
        lines.append(f"... and {len(observations) - limit} older")
    return "\n".join(lines)
