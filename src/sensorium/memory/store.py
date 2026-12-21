"""Tiered memory with explicit token budgets.

Each tier is a Markdown file under ``memory/`` with a hard token ceiling. The
ceilings are the design: an agent that can write unboundedly to memory will,
and will then spend every wake re-reading its own notes. Budgets force
compaction, and compaction forces the agent to decide what mattered.

Tiers, newest-first within each:

- ``orientation``  who I am, what I am for, what I am currently waiting on.
                   Small, read first, rewritten rarely.
- ``semantic``     what I know about the world: named entities, places,
                   rhythms I have confirmed. Rewritten by compaction.
- ``episodic``     what happened, as dated entries. Oldest entries are folded
                   into ``semantic`` when the budget is exceeded.
- ``verbatim``     the raw tail of recent wakes, kept so the agent can see its
                   own recent voice. Truncated, never summarized.

Token counts come from the API (``messages.count_tokens``) when a counter is
supplied, never from a local tokenizer approximation; offline, a conservative
chars/3 estimate is used so budgets still bind.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class Tier:
    name: str
    budget_tokens: int
    description: str


TIERS: tuple[Tier, ...] = (
    Tier("orientation", 4_000, "identity, purpose, standing intentions"),
    Tier("semantic", 10_000, "confirmed knowledge about the world"),
    Tier("episodic", 60_000, "dated log of what happened"),
    Tier("verbatim", 20_000, "raw tail of recent wakes"),
)

_ENTRY_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s*$", re.M)


class TokenCounter(Protocol):
    def __call__(self, text: str) -> int: ...


def estimate_tokens(text: str) -> int:
    # Conservative: real tokenizers land near chars/4 for English; chars/3 keeps
    # offline budgets strict rather than lenient.
    return max(1, len(text) // 3)


class MemoryStore:
    def __init__(self, directory: Path, counter: TokenCounter | None = None) -> None:
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)
        self._count = counter or estimate_tokens
        self._tiers = {t.name: t for t in TIERS}
        for t in TIERS:
            self._path(t.name).touch(exist_ok=True)

    # ---- reading -----------------------------------------------------------

    def read(self, tier: str) -> str:
        return self._path(tier).read_text(encoding="utf-8")

    def tokens(self, tier: str) -> int:
        text = self.read(tier)
        return self._count(text) if text.strip() else 0

    def budget(self, tier: str) -> int:
        return self._tier(tier).budget_tokens

    def status(self) -> list[tuple[Tier, int]]:
        return [(t, self.tokens(t.name)) for t in TIERS]

    def over_budget(self) -> list[Tier]:
        return [t for t, n in self.status() if n > t.budget_tokens]

    def render(self) -> str:
        """Everything the agent should see at the top of a wake, in read order."""
        parts = []
        for t in TIERS:
            body = self.read(t.name).strip() or "(empty)"
            n = self.tokens(t.name)
            parts.append(f"# {t.name.upper()}  ({n}/{t.budget_tokens} tokens)\n\n{body}")
        return "\n\n".join(parts)

    # ---- writing -----------------------------------------------------------

    def rewrite(self, tier: str, text: str) -> None:
        """Replace a tier wholesale. Used for orientation and semantic."""
        self._tier(tier)
        self._path(tier).write_text(text.rstrip() + "\n", encoding="utf-8")

    def append_entry(self, tier: str, text: str, ts: float | None = None) -> None:
        """Prepend a dated entry (newest-first). Used for episodic and verbatim."""
        self._tier(tier)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts or time.time()))
        entry = f"## {stamp}\n\n{text.strip()}\n"
        existing = self.read(tier)
        tail = ("\n" + existing) if existing.strip() else ""
        self._path(tier).write_text(entry + tail, encoding="utf-8")

    def entries(self, tier: str) -> list[tuple[str, str]]:
        """Split a dated tier into (stamp, body) pairs, newest-first."""
        text = self.read(tier)
        matches = list(_ENTRY_RE.finditer(text))
        out = []
        for i, m in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            out.append((m.group(1), text[m.end() : end].strip()))
        return out

    def truncate_to_budget(self, tier: str) -> int:
        """Drop oldest entries until under budget. Returns entries dropped.

        This is the only compaction ``verbatim`` ever gets: it is raw by
        contract. ``episodic`` is folded, not truncated -- see compaction.py.
        """
        t = self._tier(tier)
        kept = self.entries(tier)
        dropped = 0
        while kept and self._count(_join(kept)) > t.budget_tokens:
            kept.pop()  # newest-first, so pop() removes the oldest
            dropped += 1
        self._path(tier).write_text(_join(kept), encoding="utf-8")
        return dropped

    def pop_oldest(self, tier: str, n: int) -> list[tuple[str, str]]:
        """Remove and return the n oldest entries (oldest last); used by folding."""
        kept = self.entries(tier)
        if n <= 0 or not kept:
            return []
        n = min(n, len(kept))
        oldest = kept[-n:]
        kept = kept[:-n]
        self._path(tier).write_text(_join(kept), encoding="utf-8")
        return oldest

    # ---- internals ---------------------------------------------------------

    def _tier(self, name: str) -> Tier:
        try:
            return self._tiers[name]
        except KeyError:
            raise KeyError(f"unknown memory tier {name!r}; valid: {sorted(self._tiers)}") from None

    def _path(self, tier: str) -> Path:
        return self.dir / f"{tier}.md"


def _join(entries: list[tuple[str, str]]) -> str:
    if not entries:
        return ""
    return "\n".join(f"## {stamp}\n\n{body}\n" for stamp, body in entries)
