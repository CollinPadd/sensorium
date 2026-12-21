"""Configuration, resolved from the environment with conservative defaults.

Everything the harness persists lives under ``root``. Nothing is written
outside it, so a deployment can be moved or wiped by moving one directory.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Per-million-token prices for the default model, used only to enforce the
# local spend cap. Authoritative pricing lives with Anthropic; this is a
# guardrail, not an invoice.
_PRICE_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-opus-5": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-haiku-4-5": (1.00, 5.00),
}


@dataclass
class Config:
    root: Path = field(default_factory=lambda: Path(os.getenv("SENSORIUM_ROOT", "./var")))
    model: str = field(default_factory=lambda: os.getenv("SENSORIUM_MODEL", "claude-opus-5"))
    effort: str = field(default_factory=lambda: os.getenv("SENSORIUM_EFFORT", "high"))

    # The agent names itself on first boot; this is only the fallback.
    agent_name: str = field(default_factory=lambda: os.getenv("SENSORIUM_AGENT", "unnamed"))

    # Spend guardrails. A wake that would exceed either cap is refused before
    # the first request, not cancelled halfway through.
    daily_usd_cap: float = field(
        default_factory=lambda: float(os.getenv("SENSORIUM_DAILY_USD_CAP", "5.00"))
    )
    wake_usd_cap: float = field(
        default_factory=lambda: float(os.getenv("SENSORIUM_WAKE_USD_CAP", "0.75"))
    )

    # Transports the agent may use at all. Anything not listed here is invisible
    # to it, including for discovery.
    enabled_transports: tuple[str, ...] = (
        "simulated",
        "usb",
        "mdns",
        "ble",
        "mqtt",
        "material",
    )

    # Actuation (writing to a device rather than reading from it) is off by
    # default and granted per capability, never globally.
    allow_actuation: bool = field(
        default_factory=lambda: os.getenv("SENSORIUM_ALLOW_ACTUATION", "") == "1"
    )

    max_tool_iterations: int = 24

    @property
    def db_path(self) -> Path:
        return self.root / "sensorium.sqlite"

    @property
    def memory_dir(self) -> Path:
        return self.root / "memory"

    @property
    def adapters_dir(self) -> Path:
        return self.root / "adapters"

    @property
    def material_dir(self) -> Path:
        """Things a person dropped in. Theirs to fill; the agent only reads."""
        return self.root / "material"

    @property
    def material_ledger(self) -> Path:
        return self.root / "material_seen.json"

    @property
    def provisioner_path(self) -> Path:
        """The person's standing note. Theirs to edit; the agent only reads it."""
        return self.root / "provisioner.md"

    def ensure_dirs(self) -> None:
        for p in (self.root, self.memory_dir, self.adapters_dir, self.material_dir):
            p.mkdir(parents=True, exist_ok=True)

    def estimate_usd(self, input_tokens: int, output_tokens: int) -> float:
        inp, out = _PRICE_PER_MTOK.get(self.model, _PRICE_PER_MTOK["claude-opus-5"])
        return (input_tokens / 1_000_000) * inp + (output_tokens / 1_000_000) * out
