"""Capability requests: the agent asking for a sense it does not have.

This is the protocol between an agent and the person who provisions for it. The
agent files a request with the *question it cannot currently answer*, a
rationale, and a concrete spec. The person approves or denies, with a note.

That is all a request is: a want, addressed to someone who can meet it. It
deliberately carries no checking logic. Whether and how to notice that a want
has been met is a separate decision the agent makes for itself, by registering
a watch (see ``sensorium.watch``) -- which it can point at a USB bus, a silent
sensor, or anything else it can perceive. Keeping the two apart is what stops
this harness from hard-coding one anecdote about a dongle.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from dataclasses import dataclass
from typing import Any

KINDS = ("hardware", "software", "network", "permission", "credential")
STATUSES = ("open", "approved", "denied", "fulfilled", "withdrawn")


@dataclass(frozen=True)
class CapabilityRequest:
    id: str
    created_at: float
    title: str
    question: str
    rationale: str
    kind: str
    spec: dict[str, Any]
    status: str
    decided_at: float | None = None
    decision_note: str | None = None
    fulfilled_at: float | None = None

    def render(self) -> str:
        age_h = (time.time() - self.created_at) / 3600
        lines = [
            f"[{self.status}] {self.id}  {self.title}  ({self.kind}, filed {age_h:.0f}h ago)",
            f"  question:  {self.question}",
            f"  rationale: {self.rationale}",
            f"  spec:      {json.dumps(self.spec, separators=(',', ':'))}",
        ]
        if self.decision_note:
            lines.append(f"  note:      {self.decision_note}")
        return "\n".join(lines)


class RequestLedger:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def file(
        self,
        *,
        title: str,
        question: str,
        rationale: str,
        kind: str,
        spec: dict[str, Any],
    ) -> CapabilityRequest:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        for field_name, val in (("title", title), ("question", question), ("rationale", rationale)):
            if not val or not val.strip():
                raise ValueError(f"{field_name} is required")
        req = CapabilityRequest(
            id=uuid.uuid4().hex[:10],
            created_at=time.time(),
            title=title.strip(),
            question=question.strip(),
            rationale=rationale.strip(),
            kind=kind,
            spec=spec,
            status="open",
        )
        self._conn.execute(
            "INSERT INTO capability_requests"
            " (id, created_at, title, question, rationale, kind, spec, status)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (
                req.id,
                req.created_at,
                req.title,
                req.question,
                req.rationale,
                req.kind,
                json.dumps(req.spec),
                req.status,
            ),
        )
        return req

    def get(self, request_id: str) -> CapabilityRequest | None:
        row = self._conn.execute(
            "SELECT * FROM capability_requests WHERE id = ?", (request_id,)
        ).fetchone()
        return _row(row) if row else None

    def list(self, status: str | None = None) -> list[CapabilityRequest]:
        if status:
            cur = self._conn.execute(
                "SELECT * FROM capability_requests WHERE status = ? ORDER BY created_at", (status,)
            )
        else:
            cur = self._conn.execute("SELECT * FROM capability_requests ORDER BY created_at")
        return [_row(r) for r in cur.fetchall()]

    def decide(self, request_id: str, approve: bool, note: str = "") -> CapabilityRequest:
        req = self.get(request_id)
        if req is None:
            raise KeyError(request_id)
        if req.status != "open":
            raise ValueError(f"request {request_id} is {req.status}, not open")
        status = "approved" if approve else "denied"
        self._conn.execute(
            "UPDATE capability_requests SET status=?, decided_at=?, decision_note=? WHERE id=?",
            (status, time.time(), note.strip() or None, request_id),
        )
        return self.get(request_id)  # type: ignore[return-value]

    def withdraw(self, request_id: str, note: str = "") -> CapabilityRequest:
        req = self.get(request_id)
        if req is None:
            raise KeyError(request_id)
        if req.status not in ("open", "approved"):
            raise ValueError(f"request {request_id} is {req.status}; cannot withdraw")
        self._conn.execute(
            "UPDATE capability_requests SET status='withdrawn', decided_at=?, decision_note=?"
            " WHERE id=?",
            (time.time(), note.strip() or None, request_id),
        )
        return self.get(request_id)  # type: ignore[return-value]

    def fulfill(self, request_id: str) -> CapabilityRequest | None:
        """Mark fulfilled. Called when a watch linked to this request fires."""
        req = self.get(request_id)
        if req is None:
            return None
        self._conn.execute(
            "UPDATE capability_requests SET status='fulfilled', fulfilled_at=? WHERE id=?",
            (time.time(), request_id),
        )
        return self.get(request_id)


def _row(r: sqlite3.Row) -> CapabilityRequest:
    return CapabilityRequest(
        id=r["id"],
        created_at=float(r["created_at"]),
        title=r["title"],
        question=r["question"],
        rationale=r["rationale"],
        kind=r["kind"],
        spec=json.loads(r["spec"]),
        status=r["status"],
        decided_at=float(r["decided_at"]) if r["decided_at"] is not None else None,
        decision_note=r["decision_note"],
        fulfilled_at=float(r["fulfilled_at"]) if r["fulfilled_at"] is not None else None,
    )
