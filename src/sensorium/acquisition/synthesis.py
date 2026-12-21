"""Driver synthesis: the agent writing an adapter for a thing it just found.

Given an endpoint's probe (GATT table, TXT records, sample payloads), the model
is asked for a small ``parse(raw)`` function plus the metadata the harness needs
to run it. The result is validated by actually executing it in the sandbox
against the probe's own samples before anything is saved. An adapter that
passes is saved in *quarantine*: it runs, its observations are recorded with
reduced confidence, and it is promoted to trusted only after a run of clean
samples.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import anthropic
from pydantic import BaseModel, Field

from sensorium.acquisition.sandbox import (
    ALLOWED_MODULES,
    SandboxViolation,
    run_adapter,
    validate_source,
)

if TYPE_CHECKING:
    from sensorium.transports import Endpoint

_SYNTH_SYSTEM = """You write sensor adapters for an autonomous agent that runs on a handheld \
device. An adapter turns one raw reading from an endpoint into a list of observation records.

Contract for the code you return (field `source`):
- Plain Python 3.10, defining a top-level function `parse(raw)`.
- `raw` is exactly one value of the shape shown in the samples (a dict, usually).
- Return a list of dicts. Each dict MUST have:
    "kind":  a dotted lowercase token under the adapter's kind_prefix, e.g. "env.temperature_c"
    "value": a JSON-serializable dict with the decoded measurement(s)
  and MAY have:
    "entity": a stable string id for the thing observed (device id, MAC, MMSI) when one exists
    "confidence": float in [0,1] if you have reason to doubt a decode
- You may import only: {allowed}. Nothing else. No file, network, or process access.
- Do not use eval/exec/getattr/open or dunder attributes. Keep it under 150 lines.
- Decode units explicitly (e.g. sint16 x0.01 -> degrees C) and name the field with its unit.
- If a field's meaning is genuinely unknown, keep it, name it with its raw key, and say so in
  `uncertainties` rather than guessing a unit.

Prefer one record per physical quantity over one giant record, so each quantity gets its own
time series. Return the adapter via the structured output schema."""


class AdapterSpec(BaseModel):
    name: str = Field(description="Short snake_case adapter name, e.g. envsense_ble")
    kind_prefix: str = Field(description="Dotted prefix all emitted kinds share, e.g. 'env'")
    description: str = Field(description="One paragraph: what this endpoint is and what parse does")
    read_params: dict[str, Any] = Field(
        default_factory=dict,
        description="Params the transport.read() call needs to fetch one raw sample",
    )
    source: str = Field(description="Python source defining parse(raw)")
    uncertainties: list[str] = Field(
        default_factory=list, description="Fields or units you were not sure about"
    )


@dataclass
class ValidationReport:
    ok: bool
    samples_tried: int = 0
    records_produced: int = 0
    kinds: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def render(self) -> str:
        head = "PASS" if self.ok else "FAIL"
        body = (
            f"{head}: {self.samples_tried} samples -> {self.records_produced} records; "
            f"kinds={sorted(set(self.kinds))}"
        )
        if self.errors:
            body += "\n  " + "\n  ".join(self.errors)
        return body


def synthesize_adapter(
    client: anthropic.Anthropic,
    *,
    model: str,
    effort: str,
    endpoint: Endpoint,
    probe: dict[str, Any],
    feedback: str | None = None,
    guidance: str | None = None,
) -> AdapterSpec:
    """One synthesis attempt. Pass a prior ValidationReport's text as ``feedback`` to retry."""
    user = (
        f"# ENDPOINT\n{endpoint.id}\n\n"
        f"# PROBE\n```json\n{json.dumps(probe, indent=1, default=str)[:20000]}\n```\n"
    )
    if guidance:
        user += f"\n# GUIDANCE FROM THE AGENT\n{guidance}\n"
    if feedback:
        user += f"\n# PREVIOUS ATTEMPT FAILED VALIDATION\n{feedback}\n\nFix it."
    response = client.messages.parse(
        model=model,
        max_tokens=16000,
        thinking={"type": "adaptive"},
        output_config={"effort": effort},
        system=_SYNTH_SYSTEM.format(allowed=", ".join(sorted(ALLOWED_MODULES))),
        messages=[{"role": "user", "content": user}],
        output_format=AdapterSpec,
    )
    spec = response.parsed_output
    if spec is None:
        raise RuntimeError("synthesis returned no parseable adapter")
    return spec


def validate_adapter(spec: AdapterSpec, probe: dict[str, Any]) -> ValidationReport:
    """Static checks, then execute against every sample the probe captured."""
    report = ValidationReport(ok=False)
    try:
        validate_source(spec.source)
    except SandboxViolation as exc:
        report.errors.append(f"static: {exc}")
        return report
    if not spec.kind_prefix or " " in spec.kind_prefix or spec.kind_prefix.endswith("."):
        report.errors.append(f"kind_prefix {spec.kind_prefix!r} is not a dotted token")
        return report

    samples = probe.get("samples") or []
    if not samples:
        report.errors.append("probe has no samples to validate against")
        return report

    for i, raw in enumerate(samples):
        report.samples_tried += 1
        try:
            records = run_adapter(spec.source, raw)
        except SandboxViolation as exc:
            report.errors.append(f"sample {i}: {exc}")
            continue
        if not records:
            report.errors.append(f"sample {i}: parse returned no records")
            continue
        for r in records:
            problem = _check_record(r, spec.kind_prefix)
            if problem:
                report.errors.append(f"sample {i}: {problem}")
            else:
                report.records_produced += 1
                report.kinds.append(r["kind"])
    report.ok = not report.errors and report.records_produced > 0
    return report


def _check_record(r: dict[str, Any], prefix: str) -> str | None:
    kind = r.get("kind")
    if not isinstance(kind, str) or not kind.startswith(prefix + ".") and kind != prefix:
        return f"record kind {kind!r} is not under prefix {prefix!r}"
    if " " in kind or kind != kind.lower():
        return f"record kind {kind!r} must be lowercase dotted"
    if not isinstance(r.get("value"), dict):
        return "record value must be a dict"
    try:
        json.dumps(r["value"])
    except (TypeError, ValueError):
        return "record value is not JSON-serializable"
    conf = r.get("confidence", 1.0)
    if not isinstance(conf, (int, float)) or not 0 <= conf <= 1:
        return f"record confidence {conf!r} out of range"
    ent = r.get("entity")
    if ent is not None and not isinstance(ent, str):
        return "record entity must be a string"
    return None


def save_adapter(
    adapters_dir: Path,
    spec: AdapterSpec,
    endpoint: Endpoint,
    report: ValidationReport,
) -> Path:
    """Persist as a directory: manifest.json + adapter.py. Starts in quarantine."""
    safe_name = "".join(c if c.isalnum() or c == "_" else "_" for c in spec.name).strip("_")
    target = adapters_dir / safe_name
    target.mkdir(parents=True, exist_ok=True)
    (target / "adapter.py").write_text(spec.source.rstrip() + "\n", encoding="utf-8")
    manifest = {
        "name": safe_name,
        "kind_prefix": spec.kind_prefix,
        "description": spec.description,
        "read_params": spec.read_params,
        "uncertainties": spec.uncertainties,
        "endpoint": {
            "transport": endpoint.transport,
            "address": endpoint.address,
            "descriptor": endpoint.descriptor,
            "fingerprint": endpoint.fingerprint(),
        },
        "status": "quarantine",
        "clean_runs": 0,
        "created_at": time.time(),
        "validation": {
            "samples_tried": report.samples_tried,
            "records_produced": report.records_produced,
            "kinds": sorted(set(report.kinds)),
        },
    }
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return target
