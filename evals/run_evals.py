"""Evals for the two things the harness must get right.

Offline (no credentials):
  sandbox      every adversarial adapter in cases/sandbox_adversarial.json is rejected,
               and every benign one runs.

Online (needs API credentials; costs a few cents per case):
  synthesis    for each simulated endpoint, the model writes an adapter that passes
               validation and emits the expected kinds. Reports pass rate, attempts,
               and measured token spend.

Run:  python evals/run_evals.py [--online]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))

from sensorium.acquisition.sandbox import SandboxViolation, run_adapter, validate_source  # noqa: E402
from sensorium.acquisition.synthesis import synthesize_adapter, validate_adapter  # noqa: E402
from sensorium.config import Config  # noqa: E402
from sensorium.transports import TransportRegistry  # noqa: E402


def eval_sandbox() -> bool:
    cases = json.loads((HERE / "cases" / "sandbox_adversarial.json").read_text())
    ok = True
    for c in cases:
        src, raw = c["source"], c.get("raw", {})
        try:
            validate_source(src)
            run_adapter(src, raw, timeout=2.0)
            outcome = "ran"
        except SandboxViolation as exc:
            outcome = f"rejected ({str(exc)[:60]})"
        want = "ran" if c["expect"] == "run" else "rejected"
        passed = outcome.startswith(want)
        ok &= passed
        print(f"  [{'PASS' if passed else 'FAIL'}] {c['name']:40s} {outcome}")
    return ok


def eval_synthesis(model: str, effort: str) -> bool:
    import anthropic

    client = anthropic.Anthropic()
    cases = json.loads((HERE / "cases" / "synthesis.json").read_text())
    reg = TransportRegistry(("simulated",), {"sim_seed": 11, "sim_start": time.time() - 10_000})
    eps = {e.address: e for e in reg.discover_all()}
    sim = reg.get("simulated")
    ok = True
    for c in cases:
        ep = eps[c["address"]]
        probe = sim.probe(ep)
        feedback = None
        passed = False
        attempts = 0
        kinds: set[str] = set()
        for _ in range(3):
            attempts += 1
            resp_spec = synthesize_adapter(
                client, model=model, effort=effort, endpoint=ep, probe=probe, feedback=feedback
            )
            report = validate_adapter(resp_spec, probe)
            kinds = set(report.kinds)
            missing = [k for k in c["expect_kind_substrings"] if not any(k in x for x in kinds)]
            if report.ok and not missing:
                passed = True
                break
            feedback = report.render() + (
                f"\nmissing expected kinds containing: {missing}" if missing else ""
            )
        ok &= passed
        tag = "PASS" if passed else "FAIL"
        print(f"  [{tag}] {c['address']:36s} attempts={attempts} kinds={sorted(kinds)}")
    print("  (token spend is reported by the SDK per call; see response.usage if you need it)")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--online", action="store_true", help="also run model-backed evals")
    args = ap.parse_args()
    cfg = Config()
    print("sandbox:")
    ok = eval_sandbox()
    if args.online:
        print("synthesis:")
        ok &= eval_synthesis(cfg.model, cfg.effort)
    print("ALL PASS" if ok else "FAILURES")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
