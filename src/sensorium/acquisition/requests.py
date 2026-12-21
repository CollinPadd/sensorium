"""Capability requests: the agent asking for a sense it does not have.

This is the protocol between an agent and the person who provisions for it.
The agent files a request with the *question it cannot currently answer*, a
rationale, a concrete spec, and -- the important part -- an ``arrival_check``:
a machine-readable description of how the harness will know the thing has
shown up. The person approves or denies. From then on the harness, not the
human, watches for arrival on every wake and tells the agent when it lands.

That last step is what turns "I asked for a dongle" into a standing intention
with a sensor attached to it.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sensorium.transports import Endpoint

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
    arrival_check: dict[str, Any] | None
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
        if self.arrival_check:
            lines.append(f"  arrival:   {json.dumps(self.arrival_check, separators=(',', ':'))}")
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
        arrival_check: dict[str, Any] | None,
    ) -> CapabilityRequest:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        for field_name, val in (("title", title), ("question", question), ("rationale", rationale)):
            if not val or not val.strip():
                raise ValueError(f"{field_name} is required")
        if arrival_check is not None:
            _validate_arrival_check(arrival_check)
        req = CapabilityRequest(
            id=uuid.uuid4().hex[:10],
            created_at=time.time(),
            title=title.strip(),
            question=question.strip(),
            rationale=rationale.strip(),
            kind=kind,
            spec=spec,
            arrival_check=arrival_check,
            status="open",
        )
        self._conn.execute(
            "INSERT INTO capability_requests"
            " (id, created_at, title, question, rationale, kind, spec, arrival_check, status)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (
                req.id,
                req.created_at,
                req.title,
                req.question,
                req.rationale,
                req.kind,
                json.dumps(req.spec),
                json.dumps(req.arrival_check) if req.arrival_check else None,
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

    def fulfill(self, request_id: str) -> CapabilityRequest:
        self._conn.execute(
            "UPDATE capability_requests SET status='fulfilled', fulfilled_at=? WHERE id=?",
            (time.time(), request_id),
        )
        return self.get(request_id)  # type: ignore[return-value]

    def check_arrivals(self, endpoints: list[Endpoint]) -> list[tuple[CapabilityRequest, Any]]:
        """Run every approved request's arrival check. Returns (request, evidence) pairs.

        Called by the runtime on every wake, before the agent is woken, so the
        news is waiting for it rather than something it has to go look for.
        """
        arrived: list[tuple[CapabilityRequest, Any]] = []
        for req in self.list("approved"):
            if not req.arrival_check:
                continue
            evidence = evaluate_arrival(req.arrival_check, endpoints)
            if evidence is not None:
                self.fulfill(req.id)
                arrived.append((self.get(req.id), evidence))  # type: ignore[arg-type]
        return arrived


# ---- arrival checks ---------------------------------------------------------
#
# Two shapes are understood:
#   {"transport": "usb", "match": {"vid": "0bda", "pid": "2838"}}
#       -> an endpoint on that transport whose descriptor contains every
#          key/value in ``match`` (string compare, case-insensitive).
#   {"import": "bleak"}
#       -> the named module is importable (software requests).


def _validate_arrival_check(check: dict[str, Any]) -> None:
    if "import" in check:
        if not isinstance(check["import"], str) or not check["import"]:
            raise ValueError("arrival_check.import must be a module name")
        return
    if "transport" in check:
        if not isinstance(check.get("match"), dict) or not check["match"]:
            raise ValueError("arrival_check.match must be a non-empty dict of descriptor fields")
        return
    raise ValueError("arrival_check must have either 'import' or 'transport'+'match'")


def evaluate_arrival(check: dict[str, Any], endpoints: list[Endpoint]) -> Any | None:
    if "import" in check:
        return {"import": check["import"]} if importlib.util.find_spec(check["import"]) else None
    want_transport = check["transport"]
    match: dict[str, Any] = check["match"]
    for ep in endpoints:
        # The simulated transport carries the "real" medium in its descriptor,
        # so a check written for usb also matches a simulated usb device.
        medium = ep.descriptor.get("medium", ep.transport)
        if ep.transport != want_transport and medium != want_transport:
            continue
        if all(_eq(ep.descriptor.get(k), v) for k, v in match.items()):
            return {"endpoint": ep.id, "descriptor": ep.descriptor}
    return None


def _eq(a: Any, b: Any) -> bool:
    return str(a).strip().lower() == str(b).strip().lower()


def _row(r: sqlite3.Row) -> CapabilityRequest:
    return CapabilityRequest(
        id=r["id"],
        created_at=float(r["created_at"]),
        title=r["title"],
        question=r["question"],
        rationale=r["rationale"],
        kind=r["kind"],
        spec=json.loads(r["spec"]),
        arrival_check=json.loads(r["arrival_check"]) if r["arrival_check"] else None,
        status=r["status"],
        decided_at=float(r["decided_at"]) if r["decided_at"] is not None else None,
        decision_note=r["decision_note"],
        fulfilled_at=float(r["fulfilled_at"]) if r["fulfilled_at"] is not None else None,
    )
