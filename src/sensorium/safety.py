"""The envelope an autonomous agent runs inside.

Three guardrails, each boring on purpose:

- **Spend.** Measured from ``response.usage`` on every request and written to
  ``wake_runs``. A wake that would start over the daily cap is refused before
  its first request; a wake that crosses the per-wake cap is stopped at the
  next tool boundary. The caps are small by default because an agent that
  runs every night for months should be cheap enough to forget about.

- **Actuation.** Every transport in this harness is read-only by construction;
  this module is where an actuation grant would be checked if one existed.
  Today ``allow_actuation`` is a single switch that defaults to off, and the
  agent is told so, so it can ask rather than try.

- **Quarantine.** Enforced in ``sensors/synthesized.py``; summarized here for
  the agent's status view.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass

from sensorium.config import Config


@dataclass
class RunAccount:
    run_id: int
    input_tokens: int = 0
    output_tokens: int = 0
    usd: float = 0.0


class SpendLedger:
    def __init__(self, conn: sqlite3.Connection, config: Config) -> None:
        self._conn = conn
        self._cfg = config

    def spent_today(self) -> float:
        day_start = time.time() - (time.time() % 86400)
        row = self._conn.execute(
            "SELECT COALESCE(SUM(usd), 0) AS usd FROM wake_runs WHERE started_at >= ?",
            (day_start,),
        ).fetchone()
        return float(row["usd"])

    def can_start(self) -> tuple[bool, str]:
        spent = self.spent_today()
        if spent >= self._cfg.daily_usd_cap:
            return False, (
                f"daily cap reached: ${spent:.2f} of ${self._cfg.daily_usd_cap:.2f}; "
                f"next wake will be allowed after midnight local time"
            )
        return True, ""

    def start_run(self, wake_id: str | None) -> RunAccount:
        cur = self._conn.execute(
            "INSERT INTO wake_runs (wake_id, started_at) VALUES (?, ?)", (wake_id, time.time())
        )
        return RunAccount(run_id=int(cur.lastrowid))

    def add_usage(self, acct: RunAccount, input_tokens: int, output_tokens: int) -> None:
        acct.input_tokens += input_tokens
        acct.output_tokens += output_tokens
        acct.usd = self._cfg.estimate_usd(acct.input_tokens, acct.output_tokens)
        self._conn.execute(
            "UPDATE wake_runs SET input_tokens=?, output_tokens=?, usd=? WHERE id=?",
            (acct.input_tokens, acct.output_tokens, acct.usd, acct.run_id),
        )

    def over_wake_cap(self, acct: RunAccount) -> bool:
        return acct.usd >= self._cfg.wake_usd_cap

    def end_run(self, acct: RunAccount, outcome: str) -> None:
        self._conn.execute(
            "UPDATE wake_runs SET ended_at=?, outcome=? WHERE id=?",
            (time.time(), outcome[:200], acct.run_id),
        )

    def recent(self, n: int = 10) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM wake_runs ORDER BY started_at DESC LIMIT ?", (n,)
        ).fetchall()


def actuation_policy(config: Config) -> str:
    if config.allow_actuation:
        return (
            "Actuation is ENABLED for this deployment. Even so, no transport in this harness "
            "exposes a write path; actuation would need an operator-run process."
        )
    return (
        "Actuation is DISABLED. You can read from any endpoint you can reach; you cannot "
        "write to, command, or configure a device. If a goal needs actuation, file a "
        "capability request of kind 'permission' and explain what you would do with it."
    )
