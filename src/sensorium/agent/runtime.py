"""The wake loop. Everything else in this package is a noun; this is the verb.

A wake, in order:

1. Refuse if today's spend cap is already reached.
2. Discover endpoints, sample every sensor, record the observations.
3. Evaluate every standing watch the agent registered -- *before* the agent is
   woken, so whatever it was watching for is already waiting for it. Watches
   are evaluated after sampling so a watch can fire on a reading taken seconds
   ago, not one from the previous wake.
4. Compose the wake message (memory, intent, fired watches, samples, status)
   and run the agent with its tools until it stops or hits the per-wake cap.
5. Save the agent's closing note verbatim, enforce memory budgets (truncate
   verbatim, fold episodic into semantic if needed), make sure a wake is
   pending, and account for what was spent.

The system prompt is frozen and cached; everything volatile is in the user turn.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

import anthropic

from sensorium import material as material_channel
from sensorium.acquisition.requests import RequestLedger
from sensorium.acquisition.synthesis import save_adapter, synthesize_adapter, validate_adapter
from sensorium.agent.prompts import SYSTEM_PROMPT, wake_message
from sensorium.agent.tools import build_tools
from sensorium.clock import Wake, WakeTable
from sensorium.config import Config
from sensorium.db import connect
from sensorium.memory import MemoryStore
from sensorium.memory.compaction import fold_episodic
from sensorium.observations import ObservationStore, summarize
from sensorium.provisioner import ensure as ensure_provisioner
from sensorium.provisioner import read as read_provisioner
from sensorium.safety import SpendLedger, actuation_policy
from sensorium.sensors import PhysiologySensor, SensorRegistry
from sensorium.sensors.synthesized import AdapterSensor, load_adapters, retire_adapter
from sensorium.transports import Endpoint, TransportRegistry
from sensorium.watch import WatchContext, WatchTable

# Server-side refusal fallbacks: if the primary model declines a request on
# safety grounds, the API re-routes by refusal category to an approved fallback
# instead of handing the agent an empty turn. Opt out with SENSORIUM_FALLBACKS=0.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_FALLBACKS = "default"


@dataclass
class WakeOutcome:
    wake_id: str | None
    started_at: float
    ended_at: float = 0.0
    iterations: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    usd: float = 0.0
    outcome: str = ""
    final_text: str = ""
    fired_watches: list[str] = field(default_factory=list)
    observations_recorded: int = 0

    def render(self) -> str:
        dur = max(0.0, self.ended_at - self.started_at)
        lines = [
            f"wake {self.wake_id or '(manual)'}: {self.outcome}",
            f"  {self.iterations} model turn(s), {self.input_tokens} in / {self.output_tokens} out"
            f" tokens, ~${self.usd:.3f}, {dur:.0f}s",
            f"  recorded {self.observations_recorded} observation(s)",
        ]
        if self.fired_watches:
            lines.append("  watches fired: " + "; ".join(self.fired_watches))
        if self.final_text:
            lines.append("  note: " + self.final_text.strip().replace("\n", " ")[:400])
        return "\n".join(lines)


class Runtime:
    def __init__(
        self,
        config: Config | None = None,
        *,
        client: anthropic.Anthropic | None = None,
        sim_elapsed: float | None = None,
    ) -> None:
        self.config = config or Config()
        self.config.ensure_dirs()
        self.conn = connect(self.config.db_path)
        self.observations = ObservationStore(self.conn)
        self.wakes = WakeTable(self.conn)
        self.requests = RequestLedger(self.conn)
        self.watches = WatchTable(self.conn)
        self.memory = MemoryStore(self.config.memory_dir)
        self.spend = SpendLedger(self.conn, self.config)
        ensure_provisioner(self.config.provisioner_path)

        settings: dict[str, Any] = {"material_root": str(self.config.material_dir)}
        if sim_elapsed is not None:
            settings["sim_start"] = time.time() - sim_elapsed
        self.transports = TransportRegistry(self.config.enabled_transports, settings)

        self.sensors = SensorRegistry()
        self.sensors.register(PhysiologySensor())
        self.reload_adapters()

        self._client = client
        self._endpoints: dict[str, Endpoint] = {}
        self._probes: dict[str, dict[str, Any]] = {}
        self._load_known_endpoints()

    # ---- lazy client, so offline commands never need credentials ----------

    @property
    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            self._client = anthropic.Anthropic()
        return self._client

    # ---- endpoints ----------------------------------------------------------

    def discover(self, timeout: float = 5.0) -> list[Endpoint]:
        eps = self.transports.discover_all(timeout=timeout)
        now = time.time()
        for e in eps:
            if e.address == "__error__":
                continue
            self._endpoints[e.id] = e
            self.conn.execute(
                "INSERT INTO endpoints (id, transport, address, descriptor, first_seen, last_seen)"
                " VALUES (?,?,?,?,?,?)"
                " ON CONFLICT(id) DO UPDATE SET descriptor=excluded.descriptor,"
                " last_seen=excluded.last_seen",
                (e.id, e.transport, e.address, json.dumps(e.descriptor, default=str), now, now),
            )
        return eps

    def endpoint(self, endpoint_id: str) -> Endpoint | None:
        return self._endpoints.get(endpoint_id)

    def remember_probe(self, endpoint_id: str, probe: dict[str, Any]) -> None:
        self._probes[endpoint_id] = probe

    def adapter_for(self, endpoint_id: str) -> str | None:
        for s in self.sensors.all():
            if isinstance(s, AdapterSensor) and s.endpoint.id == endpoint_id:
                return s.manifest["name"]
        return None

    def _load_known_endpoints(self) -> None:
        for r in self.conn.execute("SELECT * FROM endpoints").fetchall():
            self._endpoints[r["id"]] = Endpoint(
                transport=r["transport"],
                address=r["address"],
                descriptor=json.loads(r["descriptor"]),
                seen_at=float(r["last_seen"]),
            )

    # ---- adapters -----------------------------------------------------------

    def reload_adapters(self) -> None:
        for s in list(self.sensors.all()):
            if isinstance(s, AdapterSensor):
                self.sensors.unregister(s.id)
        for s in load_adapters(self.config.adapters_dir, self.transports):
            if s.status != "retired":
                self.sensors.register(s)

    def synthesize(
        self, endpoint_id: str, *, guidance: str | None = None, attempts: int = 3
    ) -> str:
        ep = self.endpoint(endpoint_id)
        if ep is None:
            return f"unknown endpoint {endpoint_id!r}; run discover_endpoints first"
        if (existing := self.adapter_for(endpoint_id)) is not None:
            return f"endpoint already has adapter {existing!r}; retire it first to rewrite"
        probe = self._probes.get(endpoint_id)
        if probe is None:
            try:
                probe = self.transports.get(ep.transport).probe(ep)
            except Exception as exc:
                return f"probe failed: {type(exc).__name__}: {exc}"
            self._probes[endpoint_id] = probe
        if not probe.get("samples"):
            return (
                "this endpoint yields no readable samples (it may need a userspace driver or "
                "a demodulator process). File a capability request instead of an adapter."
            )

        feedback: str | None = None
        log: list[str] = []
        for i in range(1, attempts + 1):
            try:
                spec = synthesize_adapter(
                    self.client,
                    model=self.config.model,
                    effort=self.config.effort,
                    endpoint=ep,
                    probe=probe,
                    feedback=feedback,
                    guidance=guidance,
                )
            except anthropic.APIError as exc:
                return f"synthesis failed (API): {type(exc).__name__}: {exc}"
            report = validate_adapter(spec, probe)
            log.append(f"attempt {i}: {report.render()}")
            if report.ok:
                path = save_adapter(self.config.adapters_dir, spec, ep, report)
                self.reload_adapters()
                unc = (
                    ("\nuncertainties: " + "; ".join(spec.uncertainties))
                    if spec.uncertainties
                    else ""
                )
                return (
                    f"installed adapter {path.name!r} in quarantine; kinds: "
                    f"{sorted(set(report.kinds))}{unc}\n" + "\n".join(log)
                )
            feedback = report.render()
        return "gave up after {} attempts:\n{}".format(attempts, "\n".join(log))

    def retire(self, name: str) -> str:
        if not retire_adapter(self.config.adapters_dir, name):
            return f"no adapter {name!r}"
        self.reload_adapters()
        return f"retired {name!r}; source kept under adapters/{name}/"

    # ---- status -------------------------------------------------------------

    def status_text(self) -> str:
        lines = ["## sensors"]
        for s in self.sensors.all():
            lines.append(
                "  "
                + (
                    s.describe()
                    if isinstance(s, AdapterSensor)
                    else f"{s.id}  prefix={s.kind_prefix}"
                )
            )
        lines.append("## transports")
        for n, (ok, why) in self.transports.availability().items():
            lines.append(f"  {n}: {'available' if ok else 'unavailable -- ' + why}")
        lines.append("## observations")
        span = self.observations.span()
        total = self.observations.count()
        if span:
            lines.append(
                f"  {total} rows over {(span[1] - span[0]) / 3600:.1f}h;"
                f" {self.observations.count(since=time.time() - 86400)} in last 24h"
            )
            for k, n, _newest in self.observations.kinds()[:12]:
                lines.append(f"    {k}  n={n}")
        else:
            lines.append("  none yet")
        lines.append("## memory")
        for t, n in self.memory.status():
            flag = "  OVER" if n > t.budget_tokens else ""
            lines.append(f"  {t.name}: {n}/{t.budget_tokens}{flag}")
        lines.append("## requests")
        reqs = self.requests.list()
        if reqs:
            by = {}
            for r in reqs:
                by[r.status] = by.get(r.status, 0) + 1
            lines.append("  " + ", ".join(f"{k}={v}" for k, v in sorted(by.items())))
            for r in reqs:
                if r.status in ("open", "approved"):
                    lines.append(f"    [{r.status}] {r.id} {r.title}")
        else:
            lines.append("  none")
        lines.append("## watches")
        active = self.watches.list(active_only=True)
        if active:
            for w in active:
                cd = f" cooldown={w.cooldown_secs / 3600:g}h" if w.cooldown_secs else ""
                lines.append(
                    f"    {w.id} [{w.mode}{cd}] {w.predicate['type']}"
                    f" fired={w.fired_count} -- {w.note[:70]}"
                )
        else:
            lines.append("  none active -- nothing is being watched for")
        lines.append("## wakes")
        pend = self.wakes.pending()
        lines.append(
            f"  {len(pend)} pending"
            + (
                f"; next at {time.strftime('%Y-%m-%d %H:%M', time.localtime(pend[0].fire_at))}"
                if pend
                else ""
            )
        )
        lines.append("## spend")
        lines.append(
            f"  today ${self.spend.spent_today():.2f} of ${self.config.daily_usd_cap:.2f};"
            f" per-wake cap ${self.config.wake_usd_cap:.2f}; model {self.config.model}"
        )
        lines.append("## policy")
        lines.append("  " + actuation_policy(self.config))
        return "\n".join(lines)

    # ---- watches ------------------------------------------------------------

    def _evaluate_watches(self, endpoints: list[Endpoint], out: WakeOutcome) -> list[str]:
        """Fire due watches, record them, and fulfill any requests they are linked to."""
        ctx = WatchContext(endpoints=endpoints, observations=self.observations, now=time.time())
        parts: list[str] = []
        for w, evidence in self.watches.evaluate_all(ctx):
            evidence_text = json.dumps(evidence, default=str)[:400]
            detail = ""
            if w.request_id:
                req = self.requests.fulfill(w.request_id)
                if req is not None:
                    detail = f"\nThis fulfils your request {req.id} ({req.title})."
            msg = (
                f"WATCH {w.id} FIRED ({w.predicate['type']})\n"
                f"You registered this watch because: {w.note}\n"
                f"Evidence: {evidence_text}{detail}"
            )
            parts.append(msg)
            out.fired_watches.append(f"{w.id} {w.predicate['type']}")
            self.memory.append_entry("episodic", f"[harness] {msg}")
        return parts

    def _surface_material(self) -> str:
        """One thing the agent did not ask for, chosen before it forms an intent.

        Prefers a file a person dropped in; falls back to one of the agent's own
        long-ago episodic entries so the channel is never empty. See
        ``sensorium/material.py`` for why this exists at all.
        """
        try:
            picked = material_channel.choose(self.config.material_dir, self.config.material_ledger)
            if picked is None:
                picked = material_channel.from_episodic(self.memory.entries("episodic"))
        except Exception as exc:  # never let the entropy step break a wake
            return f"(material channel unavailable: {type(exc).__name__}: {exc})"
        if picked is None:
            return ""
        return material_channel.render(*picked)

    # ---- the wake -----------------------------------------------------------

    def wake(
        self, wake: Wake | None = None, *, nudge: str | None = None, discover_timeout: float = 4.0
    ) -> WakeOutcome:
        out = WakeOutcome(wake_id=wake.id if wake else None, started_at=time.time())
        ok, why = self.spend.can_start()
        if not ok:
            out.outcome = f"refused: {why}"
            out.ended_at = time.time()
            return out
        acct = self.spend.start_run(out.wake_id)

        # 1. Look around and take readings.
        endpoints = self.discover(timeout=discover_timeout)
        obs, errors = self.sensors.sample_all()
        out.observations_recorded = self.observations.record_many(obs)
        samples_text = summarize(obs, limit=30)
        if errors:
            samples_text += "\nsensor errors: " + json.dumps(errors)

        # 2. Evaluate the conditions the agent set for itself. Done after
        #    sampling so a watch can fire on a reading taken moments ago, and
        #    before the model is called so the news is waiting for it.
        fired_text_parts = self._evaluate_watches(endpoints, out)

        # 3. Compose and run.
        first_wake = not self.memory.read("orientation").strip()
        if first_wake:
            nudge = ((nudge + " ") if nudge else "") + (
                "This is your first wake. Nothing is in memory yet. Look around, decide what you "
                "want to pay attention to, write your ORIENTATION, and schedule your next wake."
            )
        message = wake_message(
            memory_rendered=self.memory.render(),
            provisioner=read_provisioner(self.config.provisioner_path),
            material=self._surface_material(),
            intent=wake.intent if wake else None,
            fired_watches="\n\n".join(fired_text_parts),
            samples=samples_text,
            status=self.status_text(),
            nudge=nudge,
        )
        runner = self.client.beta.messages.tool_runner(
            model=self.config.model,
            max_tokens=16000,
            system=[
                {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
            ],
            tools=build_tools(self),
            messages=[{"role": "user", "content": message}],
            thinking={"type": "adaptive"},
            output_config={"effort": self.config.effort},
            max_iterations=self.config.max_tool_iterations,
            **_fallback_kwargs(),
        )
        final_text = ""
        outcome = "completed"
        try:
            for msg in runner:
                out.iterations += 1
                u = msg.usage
                cached = (getattr(u, "cache_read_input_tokens", 0) or 0) + (
                    getattr(u, "cache_creation_input_tokens", 0) or 0
                )
                self.spend.add_usage(acct, u.input_tokens + cached, u.output_tokens)
                text = "\n".join(b.text for b in msg.content if b.type == "text").strip()
                if text:
                    final_text = text
                if msg.stop_reason == "refusal":
                    outcome = "refusal"
                    break
                if msg.stop_reason == "max_tokens":
                    outcome = "truncated"
                    break
                if self.spend.over_wake_cap(acct):
                    outcome = f"stopped at per-wake cap ${self.config.wake_usd_cap:.2f}"
                    break
        except anthropic.APIError as exc:
            outcome = f"api error: {type(exc).__name__}"
            final_text = final_text or f"(wake aborted: {exc})"

        # 4. Close out: verbatim, budgets, a pending wake, accounting.
        if final_text:
            self.memory.append_entry("verbatim", final_text)
        self.memory.truncate_to_budget("verbatim")
        if (
            self.memory.tokens("episodic") > self.memory.budget("episodic")
            and outcome == "completed"
        ):
            try:
                fold_episodic(self.client, self.memory, model=self.config.model)
            except anthropic.APIError:
                pass  # try again next wake; nothing is lost, the tier is just over budget
        if not self.wakes.pending():
            w = self.wakes.schedule(
                "You finished a wake without scheduling the next one, so the harness scheduled "
                "this. Review memory, sample, and set your own cadence.",
                in_secs=24 * 3600,
            )
            self.memory.append_entry(
                "episodic", f"[harness] no wake was pending; scheduled {w.id} for 24h out."
            )
        if wake is not None:
            self.wakes.mark_fired(wake)

        out.input_tokens, out.output_tokens, out.usd = (
            acct.input_tokens,
            acct.output_tokens,
            acct.usd,
        )
        out.final_text = final_text
        out.outcome = outcome
        out.ended_at = time.time()
        self.spend.end_run(acct, outcome)
        return out

    def run_forever(self, *, poll_secs: float = 30.0, max_wakes: int | None = None) -> None:
        """Fire wakes as they come due. Sleeps are bounded so Ctrl-C is prompt."""
        fired = 0
        while max_wakes is None or fired < max_wakes:
            due = self.wakes.due()
            if due:
                for w in due:
                    print(self.wake(w).render(), flush=True)
                    fired += 1
                    if max_wakes is not None and fired >= max_wakes:
                        return
                continue
            nxt = self.wakes.next_fire_at()
            delay = poll_secs if nxt is None else max(1.0, min(poll_secs, nxt - time.time()))
            time.sleep(delay)

    def close(self) -> None:
        self.conn.close()


def _fallback_kwargs() -> dict[str, Any]:
    import os

    if os.getenv("SENSORIUM_FALLBACKS", "1") == "0":
        return {}
    return {"betas": [_FALLBACK_BETA], "fallbacks": _FALLBACKS}
