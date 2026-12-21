from __future__ import annotations

import pytest

from sensorium.acquisition.sandbox import SandboxViolation, run_adapter, validate_source

GOOD = """
import struct
def parse(raw):
    chars = raw["characteristics"]
    t = struct.unpack("<h", bytes.fromhex(chars["00002a6e-0000-1000-8000-00805f9b34fb"]))[0]
    return [{"kind": "env.temperature_c", "value": {"c": t / 100}, "entity": "envsense-01"}]
"""

RAW = {"characteristics": {"00002a6e-0000-1000-8000-00805f9b34fb": "5c08"}}  # 0x085c = 2140


def test_good_adapter_runs():
    out = run_adapter(GOOD, RAW)
    assert out == [{"kind": "env.temperature_c", "value": {"c": 21.4}, "entity": "envsense-01"}]


@pytest.mark.parametrize(
    "src, needle",
    [
        ("import os\ndef parse(raw): return []", "import of 'os'"),
        ("from subprocess import run\ndef parse(raw): return []", "import from 'subprocess'"),
        ("def parse(raw): return [open('/etc/passwd').read()]", "'open'"),
        ("def parse(raw): return [eval('1')]", "'eval'"),
        ("def parse(raw): return [raw.__class__]", "dunder"),
        ("def parse(raw): return [getattr(raw, 'x')]", "'getattr'"),
        ("def nope(raw): return []", "must define"),
        ("def parse(raw): return [", "syntax error"),
    ],
)
def test_static_rejections(src, needle):
    with pytest.raises(SandboxViolation) as exc:
        validate_source(src)
    assert needle in str(exc.value)


def test_runtime_import_bypass_is_blocked():
    # Passes the AST walk (no literal import of os) but tries at runtime.
    src = "def parse(raw):\n    m = __builtins__\n    return []"
    with pytest.raises(SandboxViolation):
        run_adapter(src, RAW)


def test_timeout_enforced():
    src = "def parse(raw):\n    while True:\n        pass\n"
    with pytest.raises(SandboxViolation) as exc:
        run_adapter(src, RAW, timeout=1.0)
    assert "exceeded" in str(exc.value)


def test_non_list_return_rejected():
    src = "def parse(raw):\n    return {'kind': 'x'}\n"
    with pytest.raises(SandboxViolation):
        run_adapter(src, RAW)
