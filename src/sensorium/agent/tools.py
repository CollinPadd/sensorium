"""The tools the agent gets, bound to a running harness.

Every tool returns a string the model can read. They are deliberately few and
deliberately general: there is no ``read_temperature`` tool, because the point
is that the agent can perceive things nobody anticipated. There is ``observe``,
which reads any kind of observation, and ``write_adapter``, which makes new
kinds exist.
"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

from anthropic import beta_tool

from sensorium.observations import summarize

if TYPE_CHECKING:
    from sensorium.agent.runtime import Runtime


def build_tools(rt: Runtime) -> list:
    # ---- perceiving --------------------------------------------------------

    @beta_tool
    def observe(
        kind_prefix: str = "", entity: str = "", since_hours: float = 24.0, limit: int = 40
    ) -> str:
        """Query past observations. Use this to ground any claim in recorded data.

        Args:
            kind_prefix: Dotted prefix to match, e.g. "env." or "self.battery". Empty for all.
            entity: Stable id of one observed thing (device id, MAC, MMSI). Empty for any.
            since_hours: How far back to look. Use a large number for the whole history.
            limit: Max rows to return (newest first). Keep it small; you can ask again.
        """
        since = time.time() - since_hours * 3600 if since_hours > 0 else None
        rows = rt.observations.query(
            kind_prefix=kind_prefix or None,
            entity=entity or None,
            since=since,
            limit=max(1, min(limit, 200)),
        )
        head = f"{len(rows)} observation(s)"
        if kind_prefix or entity:
            head += f" for prefix={kind_prefix!r} entity={entity!r}"
        return head + "\n" + summarize(rows, limit=len(rows))

    @beta_tool
    def observation_kinds() -> str:
        """List every observation kind ever recorded, with count and most recent time.

        This is the honest inventory of what you can currently perceive.
        """
        kinds = rt.observations.kinds()
        if not kinds:
            return "No observations recorded yet."
        lines = [f"{k:32s} n={n:<7d} newest={_ago(newest)}" for k, n, newest in kinds]
        span = rt.observations.span()
        if span:
            lines.append(f"history spans {(span[1] - span[0]) / 3600:.1f} hours")
        return "\n".join(lines)

    @beta_tool
    def sample_now(sensor_id: str = "all") -> str:
        """Take a fresh reading from one sensor or all of them, and record it.

        Args:
            sensor_id: A sensor id from the status view (e.g. "adapter:envsense_ble"), or "all".
        """
        if sensor_id == "all":
            obs, errors = rt.sensors.sample_all()
        else:
            s = rt.sensors.get(sensor_id)
            if s is None:
                return f"no sensor {sensor_id!r}; known: {[x.id for x in rt.sensors.all()]}"
            try:
                obs, errors = s.sample(), {}
            except Exception as exc:
                obs, errors = [], {sensor_id: f"{type(exc).__name__}: {exc}"}
        n = rt.observations.record_many(obs)
        out = [f"recorded {n} observation(s)", summarize(obs, limit=20)]
        if errors:
            out.append("errors: " + json.dumps(errors))
        return "\n".join(out)

    # ---- reaching ----------------------------------------------------------

    @beta_tool
    def discover_endpoints(timeout_secs: float = 5.0) -> str:
        """Enumerate everything reachable on every available transport right now.

        Args:
            timeout_secs: How long to scan. BLE and mDNS need a few seconds; USB is instant.
        """
        eps = rt.discover(timeout=max(1.0, min(timeout_secs, 30.0)))
        if not eps:
            avail = rt.transports.availability()
            return "nothing found. transports: " + ", ".join(
                f"{n}={'ok' if ok else 'unavailable (' + why + ')'}"
                for n, (ok, why) in avail.items()
            )
        lines = []
        for e in eps:
            known = rt.adapter_for(e.id)
            tag = f"  <- adapter {known}" if known else ""
            d = {k: v for k, v in e.descriptor.items() if k not in ("samples", "gatt")}
            lines.append(f"{e.id}  {json.dumps(d, default=str)[:220]}{tag}")
        return f"{len(eps)} endpoint(s):\n" + "\n".join(lines)

    @beta_tool
    def probe_endpoint(endpoint_id: str) -> str:
        """Look closely at one endpoint: services, characteristics, sample payloads.

        Args:
            endpoint_id: An id from discover_endpoints, e.g. "simulated:ble:AA:BB:CC:DD:EE:01".
        """
        ep = rt.endpoint(endpoint_id)
        if ep is None:
            return f"unknown endpoint {endpoint_id!r}; run discover_endpoints first"
        try:
            probe = rt.transports.get(ep.transport).probe(ep)
        except Exception as exc:
            return f"probe failed: {type(exc).__name__}: {exc}"
        rt.remember_probe(endpoint_id, probe)
        return json.dumps(probe, indent=1, default=str)[:12000]

    @beta_tool
    def write_adapter(endpoint_id: str, guidance: str = "") -> str:
        """Synthesize, validate, and install an adapter that turns this endpoint's raw
        readings into observations. The adapter starts in quarantine.

        Probe the endpoint first. Expect this to cost a few cents; do not call it on an
        endpoint you do not intend to keep reading.

        Args:
            endpoint_id: An id from discover_endpoints.
            guidance: Optional hints for the adapter writer (what the fields mean, what to name
                the kinds, what to skip).
        """
        return rt.synthesize(endpoint_id, guidance=guidance or None)

    @beta_tool
    def retire_adapter(name: str) -> str:
        """Stop running an adapter. Its source is kept, so you can rewrite rather than redo.

        Args:
            name: The adapter name (the part after "adapter:" in a sensor id).
        """
        return rt.retire(name)

    # ---- asking ------------------------------------------------------------

    @beta_tool
    def request_capability(
        title: str, question: str, rationale: str, kind: str, spec_json: str = "{}"
    ) -> str:
        """Ask the person who provisions for you for a new capability.

        Write it so they can decide in a minute. This files the want; it does not watch
        for it. If you want to be told when it turns up, register a watch as well and
        pass this request's id, so firing the watch fulfils the request.

        Args:
            title: Short name, e.g. "RTL-SDR dongle (USB)".
            question: The question you cannot currently answer and want to.
            rationale: Why this capability answers it, and why it is worth the cost.
            kind: One of hardware, software, network, permission, credential.
            spec_json: JSON object with concrete details: device model, estimated cost,
                interface, package name, host, etc.
        """
        try:
            spec = json.loads(spec_json or "{}")
        except ValueError as exc:
            return f"invalid JSON: {exc}"
        try:
            req = rt.requests.file(
                title=title, question=question, rationale=rationale, kind=kind, spec=spec
            )
        except ValueError as exc:
            return f"rejected: {exc}"
        return "filed:\n" + req.render()

    @beta_tool
    def list_requests(status: str = "") -> str:
        """List your capability requests and their decisions.

        Args:
            status: Filter: open, approved, denied, fulfilled, withdrawn. Empty for all.
        """
        reqs = rt.requests.list(status or None)
        return "\n\n".join(r.render() for r in reqs) if reqs else "no requests"

    @beta_tool
    def withdraw_request(request_id: str, note: str = "") -> str:
        """Withdraw an open or approved request you no longer want.

        Args:
            request_id: The request id.
            note: Why, briefly.
        """
        try:
            return "withdrawn:\n" + rt.requests.withdraw(request_id, note).render()
        except (KeyError, ValueError) as exc:
            return f"cannot withdraw: {exc}"

    # ---- watching ----------------------------------------------------------

    @beta_tool
    def register_watch(
        note: str,
        predicate_json: str,
        mode: str = "once",
        cooldown_hours: float = 24.0,
        request_id: str = "",
    ) -> str:
        """Set a standing condition over anything you can perceive. The harness evaluates it
        on every wake and hands you your own note back when it fires, so you do not have to
        remember to go and look.

        This costs nothing per wake. Prefer it over scheduling a wake whose only purpose is
        to check whether something happened yet.

        Args:
            note: Why you are watching, in your own words. A future you with no memory of
                forming this intention reads exactly this sentence when it fires.
            predicate_json: JSON object. One of:
                {"type":"endpoint_present","transport":"usb","match":{"vid":"0bda","pid":"2838"}}
                {"type":"endpoint_absent","transport":"ble","match":{"local_name":"EnvSense-01"}}
                {"type":"kind_exists","kind_prefix":"ais."}
                {"type":"count_reaches","kind_prefix":"ais.position","n":500}
                {"type":"threshold","kind":"env.temperature_c","field":"c","op":">","value":28}
                {"type":"silence","kind_prefix":"env.","secs":172800}
                {"type":"entity_seen","entity":"366123456","kind_prefix":"ais."}
                {"type":"module_importable","module":"bleak"}
                threshold and silence and entity_seen accept an optional "entity".
            mode: "once" (retires after firing) or "recurring".
            cooldown_hours: For recurring watches, the minimum gap between firings.
                Required to be at least 1/60 h; without it a threshold fires every wake.
            request_id: Optional capability request this watch fulfils when it fires.
        """
        try:
            predicate = json.loads(predicate_json)
        except ValueError as exc:
            return f"invalid JSON: {exc}"
        if not isinstance(predicate, dict):
            return "predicate_json must be a JSON object"
        if request_id and rt.requests.get(request_id) is None:
            return f"no such request {request_id!r}"
        try:
            w = rt.watches.register(
                note=note,
                predicate=predicate,
                mode=mode,
                cooldown_secs=cooldown_hours * 3600 if mode == "recurring" else 0.0,
                request_id=request_id or None,
            )
        except ValueError as exc:
            return f"rejected: {exc}"
        return "watching:\n" + w.render()

    @beta_tool
    def list_watches(include_retired: bool = False) -> str:
        """Show the conditions you are currently watching for, and how often each has fired.

        Args:
            include_retired: Also show watches that have retired or that you retired.
        """
        ws = rt.watches.list(active_only=not include_retired)
        return "\n\n".join(w.render() for w in ws) if ws else "no watches"

    @beta_tool
    def retire_watch(watch_id: str) -> str:
        """Stop watching for something. Its history is kept.

        Args:
            watch_id: The watch id from list_watches.
        """
        return "retired" if rt.watches.retire(watch_id) else f"no active watch {watch_id!r}"

    # ---- intending ---------------------------------------------------------

    @beta_tool
    def schedule_wake(intent: str, in_hours: float, recur_hours: float = 0.0) -> str:
        """Schedule a future wake. The intent is handed back to you verbatim when it fires,
        and you will remember nothing else about why, so write it for a stranger.

        Args:
            intent: What to do when you wake, and why. One to three sentences.
            in_hours: Hours from now. Minimum 0.05 (3 minutes).
            recur_hours: If > 0, repeat on this cadence. Minimum 1 hour for recurring wakes.
        """
        if in_hours < 0.05:
            return "refused: in_hours must be at least 0.05"
        if 0 < recur_hours < 1.0:
            return "refused: recurring wakes need recur_hours >= 1"
        try:
            w = rt.wakes.schedule(
                intent,
                in_secs=in_hours * 3600,
                recur_secs=recur_hours * 3600 if recur_hours > 0 else None,
            )
        except ValueError as exc:
            return f"refused: {exc}"
        return f"scheduled {w.id} at {_at(w.fire_at)}" + (
            f" recurring every {recur_hours:g}h" if recur_hours else ""
        )

    @beta_tool
    def cancel_wake(wake_id: str) -> str:
        """Cancel a pending wake.

        Args:
            wake_id: The wake id from list_wakes.
        """
        return "cancelled" if rt.wakes.cancel(wake_id) else f"no pending wake {wake_id!r}"

    @beta_tool
    def list_wakes() -> str:
        """Show pending wakes with their intents."""
        ws = rt.wakes.pending()
        if not ws:
            return "no pending wakes -- schedule one before you finish"
        return "\n".join(
            f"{w.id}  {_at(w.fire_at)}"
            + (f"  every {w.recur_secs / 3600:g}h" if w.recur_secs else "")
            + f"\n    {w.intent}"
            for w in ws
        )

    # ---- remembering -------------------------------------------------------

    @beta_tool
    def remember(tier: str, text: str) -> str:
        """Write to memory. ORIENTATION and SEMANTIC are rewritten whole (send the full new
        text). EPISODIC gets a new dated entry appended. VERBATIM is written by the harness.

        Args:
            tier: orientation, semantic, or episodic.
            text: Markdown, first person.
        """
        tier = tier.lower().strip()
        if tier in ("orientation", "semantic"):
            rt.memory.rewrite(tier, text)
        elif tier == "episodic":
            rt.memory.append_entry("episodic", text)
        else:
            return f"refused: tier must be orientation, semantic, or episodic (got {tier!r})"
        n, budget = rt.memory.tokens(tier), rt.memory.budget(tier)
        warn = "  OVER BUDGET -- will be compacted" if n > budget else ""
        return f"{tier} now {n}/{budget} tokens{warn}"

    @beta_tool
    def read_memory(tier: str) -> str:
        """Re-read one memory tier in full (it was already shown to you at wake; use sparingly).

        Args:
            tier: orientation, semantic, episodic, or verbatim.
        """
        try:
            return rt.memory.read(tier.lower().strip()) or "(empty)"
        except KeyError as exc:
            return str(exc)

    @beta_tool
    def status() -> str:
        """Sensors, adapters, transports, memory budgets, watches, wakes and spend, in one view."""
        return rt.status_text()

    return [
        observe,
        observation_kinds,
        sample_now,
        discover_endpoints,
        probe_endpoint,
        write_adapter,
        retire_adapter,
        request_capability,
        list_requests,
        withdraw_request,
        register_watch,
        list_watches,
        retire_watch,
        schedule_wake,
        cancel_wake,
        list_wakes,
        remember,
        read_memory,
        status,
    ]


def _ago(ts: float) -> str:
    d = time.time() - ts
    if d < 90:
        return f"{d:.0f}s ago"
    if d < 5400:
        return f"{d / 60:.0f}m ago"
    if d < 172800:
        return f"{d / 3600:.1f}h ago"
    return f"{d / 86400:.1f}d ago"


def _at(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))
