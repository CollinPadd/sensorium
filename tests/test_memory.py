from __future__ import annotations

import pytest

from sensorium.memory import TIERS, MemoryStore


def test_tiers_exist_and_render(tmp_path):
    m = MemoryStore(tmp_path)
    assert {t.name for t in TIERS} == {"orientation", "semantic", "episodic", "verbatim"}
    rendered = m.render()
    for t in TIERS:
        assert t.name.upper() in rendered
    assert m.over_budget() == []


def test_append_entry_is_newest_first(tmp_path):
    m = MemoryStore(tmp_path)
    m.append_entry("episodic", "first", ts=1_700_000_000)
    m.append_entry("episodic", "second", ts=1_700_003_600)
    entries = m.entries("episodic")
    assert [b for _, b in entries] == ["second", "first"]


def test_truncate_drops_oldest_until_under_budget(tmp_path):
    # Counter = words, so budgets are easy to reason about.
    m = MemoryStore(tmp_path, counter=lambda s: len(s.split()))
    m._tiers["verbatim"] = m._tiers["verbatim"].__class__("verbatim", 12, "")
    for i in range(6):
        m.append_entry("verbatim", f"entry {i} words words", ts=1_700_000_000 + i)
    dropped = m.truncate_to_budget("verbatim")
    assert dropped > 0
    kept = m.entries("verbatim")
    assert kept and kept[0][1].startswith("entry 5")  # newest survives
    assert m.tokens("verbatim") <= 12


def test_pop_oldest_returns_oldest_last(tmp_path):
    m = MemoryStore(tmp_path)
    for i in range(4):
        m.append_entry("episodic", f"e{i}", ts=1_700_000_000 + i)
    popped = m.pop_oldest("episodic", 2)
    assert [b for _, b in popped] == ["e1", "e0"]
    assert [b for _, b in m.entries("episodic")] == ["e3", "e2"]


def test_unknown_tier(tmp_path):
    with pytest.raises(KeyError):
        MemoryStore(tmp_path).rewrite("procedural", "x")
