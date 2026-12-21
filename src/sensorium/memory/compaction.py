"""Folding episodic memory into semantic memory when budgets are exceeded.

Truncation would lose what the agent learned; summarization-in-place would make
the episodic tier lie about when things happened. Folding does neither: the
oldest episodic entries are removed, and the *semantic* tier is rewritten to
absorb anything in them that is still true about the world. Dates stay in the
episodic tier, facts migrate to the semantic one.

The model does the rewrite. This module owns the contract around it.
"""

from __future__ import annotations

import time

import anthropic
from pydantic import BaseModel, Field

from sensorium.memory.store import MemoryStore

_FOLD_SYSTEM = (
    "You maintain the long-term memory of an autonomous agent that runs on a physical "
    "device and perceives the world through sensors.\n\n"
    "You will be given the agent's current SEMANTIC memory (what it knows to be true about "
    "the world) and a batch of its oldest EPISODIC entries (dated accounts of what happened), "
    "which are about to be deleted to free space.\n\n"
    "Rewrite the semantic memory so that nothing durably true in the episodic batch is lost. "
    "Keep it in the agent's own first-person voice. Prefer specific, checkable facts (named "
    "entities, confirmed rhythms, places, hardware details, what a sensor turned out to mean) "
    "over narrative. Drop anything that was only true that day. Stay under roughly {budget} "
    "tokens.\n\n"
    "Also list the facts you chose NOT to carry forward, briefly, so the agent can audit the "
    "fold."
)


class FoldResult(BaseModel):
    semantic: str = Field(description="The rewritten semantic memory, Markdown, first person.")
    dropped: list[str] = Field(description="Short notes on what was intentionally let go.")


def fold_episodic(
    client: anthropic.Anthropic,
    store: MemoryStore,
    *,
    model: str,
    batch: int = 6,
) -> FoldResult | None:
    """Fold until episodic is under budget. Returns the last fold, or None if no-op."""
    result: FoldResult | None = None
    guard = 0
    while store.tokens("episodic") > store.budget("episodic") and guard < 20:
        guard += 1
        oldest = store.pop_oldest("episodic", batch)
        if not oldest:
            break
        episodic_text = "\n\n".join(f"### {stamp}\n{body}" for stamp, body in oldest)
        response = client.messages.parse(
            model=model,
            max_tokens=16000,
            system=_FOLD_SYSTEM.format(budget=store.budget("semantic")),
            messages=[
                {
                    "role": "user",
                    "content": (
                        "# CURRENT SEMANTIC MEMORY\n\n"
                        f"{store.read('semantic').strip() or '(empty)'}\n\n"
                        "# EPISODIC ENTRIES BEING DELETED\n\n"
                        f"{episodic_text}"
                    ),
                }
            ],
            output_format=FoldResult,
        )
        result = response.parsed_output
        if result is None:
            # Nothing parsed; put the entries back rather than lose them.
            for stamp, body in reversed(oldest):
                store.append_entry("episodic", body, ts=_parse_stamp(stamp))
            break
        store.rewrite("semantic", result.semantic)
        let_go = "; ".join(result.dropped) or "nothing notable"
        store.append_entry(
            "episodic",
            f"Folded {len(oldest)} older entries into semantic memory. Let go: {let_go}",
        )
    return result


def _parse_stamp(stamp: str) -> float:
    return time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M:%S"))
