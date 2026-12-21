"""One SQLite connection, one schema, applied idempotently at open.

SQLite is the right store here for a reason worth stating: the harness targets
a battery-powered handheld that loses power without warning. WAL mode plus
``synchronous=NORMAL`` survives process death, and the whole state is one file
that can be pulled off the device with adb.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS observations (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL    NOT NULL,
    sensor    TEXT    NOT NULL,
    kind      TEXT    NOT NULL,
    entity    TEXT,
    value     TEXT    NOT NULL,
    confidence REAL   NOT NULL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS obs_kind_ts  ON observations (kind, ts DESC);
CREATE INDEX IF NOT EXISTS obs_entity_ts ON observations (entity, ts DESC);
CREATE INDEX IF NOT EXISTS obs_ts        ON observations (ts DESC);

-- A wake is an intention with a timestamp. It is a row rather than a line in a
-- transcript so that it outlives the context window that created it.
CREATE TABLE IF NOT EXISTS wakes (
    id         TEXT PRIMARY KEY,
    fire_at    REAL NOT NULL,
    intent     TEXT NOT NULL,
    created_at REAL NOT NULL,
    recur_secs REAL,
    fired_at   REAL,
    cancelled  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS wakes_pending ON wakes (fire_at) WHERE fired_at IS NULL;

-- Capability requests: the agent asking for a sense it does not have. A request
-- is a want addressed to a person; it carries no checking logic of its own. If
-- the agent wants to be told when the want is met, it registers a watch.
CREATE TABLE IF NOT EXISTS capability_requests (
    id            TEXT PRIMARY KEY,
    created_at    REAL NOT NULL,
    title         TEXT NOT NULL,
    question      TEXT NOT NULL,
    rationale     TEXT NOT NULL,
    kind          TEXT NOT NULL,
    spec          TEXT NOT NULL,
    status        TEXT NOT NULL,
    decided_at    REAL,
    decision_note TEXT,
    fulfilled_at  REAL
);
CREATE INDEX IF NOT EXISTS capreq_status ON capability_requests (status, created_at);

-- Standing watches: conditions the agent set for itself, over anything it can
-- perceive. Rows rather than transcript lines, for the same reason as wakes.
-- `request_id` is an optional link: a watch that fires fulfills that request.
CREATE TABLE IF NOT EXISTS watches (
    id            TEXT PRIMARY KEY,
    created_at    REAL NOT NULL,
    note          TEXT NOT NULL,
    predicate     TEXT NOT NULL,
    mode          TEXT NOT NULL DEFAULT 'once',
    cooldown_secs REAL NOT NULL DEFAULT 0,
    request_id    TEXT,
    fired_count   INTEGER NOT NULL DEFAULT 0,
    last_fired_at REAL,
    last_error    TEXT,
    retired       INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS watches_active ON watches (retired, created_at);

-- Endpoints discovered on a transport, whether or not they are understood yet.
CREATE TABLE IF NOT EXISTS endpoints (
    id          TEXT PRIMARY KEY,
    transport   TEXT NOT NULL,
    address     TEXT NOT NULL,
    descriptor  TEXT NOT NULL,
    first_seen  REAL NOT NULL,
    last_seen   REAL NOT NULL,
    adapter     TEXT,
    status      TEXT NOT NULL DEFAULT 'unknown'
);
CREATE INDEX IF NOT EXISTS endpoints_status ON endpoints (status, last_seen DESC);

-- Per-wake accounting, so the spend cap is enforced against measured usage
-- rather than a guess.
CREATE TABLE IF NOT EXISTS wake_runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    wake_id       TEXT,
    started_at    REAL NOT NULL,
    ended_at      REAL,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    usd           REAL    NOT NULL DEFAULT 0.0,
    outcome       TEXT
);
CREATE INDEX IF NOT EXISTS wake_runs_started ON wake_runs (started_at DESC);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), isolation_level=None, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn
