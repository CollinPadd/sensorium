"""Standing watches: conditions the agent sets for itself and is told about.

An earlier version of this harness had a narrower thing called an "arrival
check", attached to capability requests, which answered one question: has the
hardware I asked for shown up on a bus yet? That was a mistake of altitude. The
agent that inspired this harness was not using a feature; it had independently
decided to look at the USB bus every evening and kept doing it. Waiting for a
dongle is one predicate. It is not the primitive.

The primitive is: **an agent can register a condition about anything it can
perceive, and the harness evaluates it on every wake and reports what fired.**
Arrival is `endpoint_present`. But so are:

- `silence`          -- a sense I have has gone quiet, which is how a sensor
                        dies, a battery runs out, or a vessel leaves range.
                        Not expressible as an arrival at all.
- `count_reaches`    -- I now have enough observations of something to look for
                        a rhythm in it. Cultivation has a threshold.
- `threshold`        -- a value crossed a line I care about.
- `entity_seen`      -- something I named has come back.
- `kind_exists`      -- I can perceive a kind of thing I could not before.
- `endpoint_absent`  -- something I relied on is no longer reachable.

Watches are rows, like wakes, for the same reason: an intention that must
outlive the context window cannot live in the transcript. A watch carries the
agent's own note about why it is watching, which is handed back verbatim when
the watch fires -- a future context with no memory of forming the intention
still learns why it mattered.

A watch may optionally reference a capability request, in which case firing
marks that request fulfilled. That link is a convenience, not the mechanism;
most watches have nothing to do with requests.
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
    from sensorium.observations import ObservationStore
    from sensorium.transports import Endpoint

MODES = ("once", "recurring")

PREDICATE_TYPES = (
    "endpoint_present",
    "endpoint_absent",
    "kind_exists",
    "count_reaches",
    "threshold",
    "silence",
    "entity_seen",
    "module_importable",
)

_OPS = {
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
}


@dataclass(frozen=True)
class Watch:
    id: str
    created_at: float
    note: str
    predicate: dict[str, Any]
    mode: str = "once"
    cooldown_secs: float = 0.0
    request_id: str | None = None
    fired_count: int = 0
    last_fired_at: float | None = None
    retired: bool = False

    @property
    def active(self) -> bool:
        return not self.retired

    def render(self) -> str:
        age_h = (time.time() - self.created_at) / 3600
        head = f"[{'retired' if self.retired else self.mode}] {self.id}"
        lines = [
            f"{head}  {self.predicate['type']}  (filed {age_h:.0f}h ago,"
            f" fired {self.fired_count}x)",
            f"  watching:  {json.dumps(self.predicate, separators=(',', ':'))}",
            f"  because:   {self.note}",
        ]
        if self.mode == "recurring" and self.cooldown_secs:
            lines.append(f"  cooldown:  {self.cooldown_secs / 3600:g}h")
        if self.request_id:
            lines.append(f"  fulfills:  request {self.request_id}")
        if self.last_fired_at:
            lines.append(f"  last fired {(time.time() - self.last_fired_at) / 3600:.1f}h ago")
        return "\n".join(lines)


@dataclass
class WatchContext:
    """Everything a predicate is allowed to look at."""

    endpoints: list[Endpoint]
    observations: ObservationStore
    now: float


class WatchTable:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def register(
        self,
        *,
        note: str,
        predicate: dict[str, Any],
        mode: str = "once",
        cooldown_secs: float = 0.0,
        request_id: str | None = None,
    ) -> Watch:
        note = note.strip()
        if not note:
            raise ValueError(
                "a watch needs a note saying why; a future you with no memory reads it"
            )
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        validate_predicate(predicate)
        if mode == "recurring" and cooldown_secs < 60:
            # Without a cooldown a threshold watch fires every wake forever and
            # becomes noise the agent learns to ignore.
            raise ValueError("recurring watches need cooldown_secs >= 60")
        w = Watch(
            id=uuid.uuid4().hex[:10],
            created_at=time.time(),
            note=note,
            predicate=predicate,
            mode=mode,
            cooldown_secs=cooldown_secs,
            request_id=request_id,
        )
        self._conn.execute(
            "INSERT INTO watches (id, created_at, note, predicate, mode, cooldown_secs,"
            " request_id, fired_count, retired) VALUES (?,?,?,?,?,?,?,0,0)",
            (
                w.id,
                w.created_at,
                w.note,
                json.dumps(w.predicate),
                w.mode,
                w.cooldown_secs,
                w.request_id,
            ),
        )
        return w

    def get(self, watch_id: str) -> Watch | None:
        row = self._conn.execute("SELECT * FROM watches WHERE id = ?", (watch_id,)).fetchone()
        return _row(row) if row else None

    def list(self, *, active_only: bool = False) -> list[Watch]:
        sql = "SELECT * FROM watches"
        if active_only:
            sql += " WHERE retired = 0"
        sql += " ORDER BY created_at"
        return [_row(r) for r in self._conn.execute(sql).fetchall()]

    def retire(self, watch_id: str) -> bool:
        cur = self._conn.execute(
            "UPDATE watches SET retired = 1 WHERE id = ? AND retired = 0", (watch_id,)
        )
        return cur.rowcount > 0

    def evaluate_all(self, ctx: WatchContext) -> list[tuple[Watch, dict[str, Any]]]:
        """Evaluate every active watch. Returns (watch, evidence) for those that fired.

        Called once per wake, before the agent is woken, so what it was waiting
        for is already waiting for it.
        """
        fired: list[tuple[Watch, dict[str, Any]]] = []
        for w in self.list(active_only=True):
            if w.mode == "recurring" and w.last_fired_at is not None:
                if ctx.now - w.last_fired_at < w.cooldown_secs:
                    continue
            try:
                evidence = evaluate(w.predicate, ctx)
            except Exception as exc:  # a malformed predicate must not kill the wake
                evidence = None
                self._conn.execute(
                    "UPDATE watches SET last_error = ? WHERE id = ?",
                    (f"{type(exc).__name__}: {exc}"[:300], w.id),
                )
            if evidence is None:
                continue
            self._conn.execute(
                "UPDATE watches SET fired_count = fired_count + 1, last_fired_at = ?,"
                " retired = ? WHERE id = ?",
                (ctx.now, 1 if w.mode == "once" else 0, w.id),
            )
            fired.append((self.get(w.id), evidence))  # type: ignore[arg-type]
        return fired


# ---- predicates -------------------------------------------------------------


def validate_predicate(p: dict[str, Any]) -> None:
    t = p.get("type")
    if t not in PREDICATE_TYPES:
        raise ValueError(f"predicate type must be one of {PREDICATE_TYPES}, got {t!r}")
    if t in ("endpoint_present", "endpoint_absent"):
        if not isinstance(p.get("match"), dict) or not p["match"]:
            raise ValueError(f"{t} needs a non-empty 'match' of descriptor fields")
        if "transport" in p and not isinstance(p["transport"], str):
            raise ValueError("transport must be a string")
    elif t == "kind_exists":
        _need_str(p, "kind_prefix")
    elif t == "count_reaches":
        _need_str(p, "kind_prefix")
        if not isinstance(p.get("n"), int) or p["n"] < 1:
            raise ValueError("count_reaches needs integer n >= 1")
    elif t == "threshold":
        _need_str(p, "kind")
        _need_str(p, "field")
        if p.get("op") not in _OPS:
            raise ValueError(f"threshold op must be one of {sorted(_OPS)}")
        if not isinstance(p.get("value"), (int, float)):
            raise ValueError("threshold needs a numeric 'value'")
    elif t == "silence":
        _need_str(p, "kind_prefix")
        if not isinstance(p.get("secs"), (int, float)) or p["secs"] < 60:
            raise ValueError("silence needs 'secs' >= 60")
    elif t == "entity_seen":
        _need_str(p, "entity")
    elif t == "module_importable":
        _need_str(p, "module")


def _need_str(p: dict[str, Any], key: str) -> None:
    if not isinstance(p.get(key), str) or not p[key].strip():
        raise ValueError(f"{p.get('type')} needs a non-empty {key!r}")


def evaluate(p: dict[str, Any], ctx: WatchContext) -> dict[str, Any] | None:
    """Return evidence the predicate is satisfied, or None. Never raises on data."""
    t = p["type"]

    if t == "endpoint_present":
        ep = _find_endpoint(p, ctx.endpoints)
        return {"endpoint": ep.id, "descriptor": ep.descriptor} if ep else None

    if t == "endpoint_absent":
        ep = _find_endpoint(p, ctx.endpoints)
        if ep is not None:
            return None
        return {
            "absent": p["match"],
            "transport": p.get("transport"),
            "endpoints_seen": len(ctx.endpoints),
        }

    if t == "kind_exists":
        prefix = p["kind_prefix"]
        hits = [(k, n, newest) for k, n, newest in ctx.observations.kinds() if k.startswith(prefix)]
        if not hits:
            return None
        return {"kinds": [{"kind": k, "n": n} for k, n, _ in hits[:10]]}

    if t == "count_reaches":
        n = ctx.observations.count(kind_prefix=p["kind_prefix"])
        return {"count": n, "target": p["n"]} if n >= p["n"] else None

    if t == "threshold":
        rows = ctx.observations.query(kind=p["kind"], entity=p.get("entity") or None, limit=1)
        if not rows:
            return None
        val = _dig(rows[0].value, p["field"])
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            return None
        if _OPS[p["op"]](val, p["value"]):
            return {
                "kind": p["kind"],
                "entity": rows[0].entity,
                "field": p["field"],
                "observed": val,
                "op": p["op"],
                "threshold": p["value"],
                "ts": rows[0].ts,
            }
        return None

    if t == "silence":
        rows = ctx.observations.query(
            kind_prefix=p["kind_prefix"], entity=p.get("entity") or None, limit=1
        )
        if not rows:
            # Never heard anything at all. That is not silence, it is absence of
            # a sense; a kind_exists watch is the right tool for that.
            return None
        quiet_for = ctx.now - rows[0].ts
        if quiet_for >= p["secs"]:
            return {
                "kind_prefix": p["kind_prefix"],
                "entity": p.get("entity"),
                "quiet_for_secs": round(quiet_for),
                "threshold_secs": p["secs"],
                "last_seen_ts": rows[0].ts,
            }
        return None

    if t == "entity_seen":
        rows = ctx.observations.query(
            entity=p["entity"], kind_prefix=p.get("kind_prefix") or None, limit=1
        )
        if not rows:
            return None
        if (since := p.get("since_ts")) is not None and rows[0].ts <= since:
            return None
        return {
            "entity": p["entity"],
            "kind": rows[0].kind,
            "ts": rows[0].ts,
            "value": rows[0].value,
        }

    if t == "module_importable":
        return {"module": p["module"]} if importlib.util.find_spec(p["module"]) else None

    return None


def _find_endpoint(p: dict[str, Any], endpoints: list[Endpoint]) -> Endpoint | None:
    want_transport = p.get("transport")
    match: dict[str, Any] = p["match"]
    for ep in endpoints:
        # The simulated transport reports the medium it is standing in for, so a
        # predicate written for usb also matches a simulated usb device. That is
        # what makes this path testable without the hardware.
        medium = ep.descriptor.get("medium", ep.transport)
        if want_transport and ep.transport != want_transport and medium != want_transport:
            continue
        if all(_eq(ep.descriptor.get(k), v) for k, v in match.items()):
            return ep
    return None


def _eq(a: Any, b: Any) -> bool:
    return str(a).strip().lower() == str(b).strip().lower()


def _dig(value: dict[str, Any], path: str) -> Any:
    cur: Any = value
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _row(r: sqlite3.Row) -> Watch:
    return Watch(
        id=r["id"],
        created_at=float(r["created_at"]),
        note=r["note"],
        predicate=json.loads(r["predicate"]),
        mode=r["mode"],
        cooldown_secs=float(r["cooldown_secs"] or 0.0),
        request_id=r["request_id"],
        fired_count=int(r["fired_count"]),
        last_fired_at=float(r["last_fired_at"]) if r["last_fired_at"] is not None else None,
        retired=bool(r["retired"]),
    )
