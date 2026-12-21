"""Running code the agent wrote, without trusting it.

A synthesized adapter is a short Python module defining ``parse(raw) -> list``.
It gets executed in a separate interpreter process, in isolated mode, with a
builtins allowlist, a module allowlist, a wall-clock limit, and no access to the
harness's own state. Validation happens twice -- here before saving, and again
inside the child before executing -- so a tampered file on disk is caught too.

Be clear about what this is: defense in depth around code from a model we
chose to trust with a narrow job, not a security boundary against a hostile
author. True isolation needs a container or seccomp; see docs/safety-model.md.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from typing import Any

ALLOWED_MODULES: frozenset[str] = frozenset(
    {"math", "struct", "json", "time", "datetime", "statistics", "re", "base64", "binascii"}
)

# Names an adapter has no business calling. Checked by AST walk, so aliasing
# through getattr is also closed off (getattr is itself on the list).
FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "open",
        "input",
        "globals",
        "locals",
        "vars",
        "getattr",
        "setattr",
        "delattr",
        "__import__",
        "breakpoint",
        "exit",
        "quit",
        "memoryview",
        "type",
        "super",
        "classmethod",
        "staticmethod",
        "property",
    }
)

SAFE_BUILTINS: tuple[str, ...] = (
    "abs",
    "all",
    "any",
    "bool",
    "bytearray",
    "bytes",
    "chr",
    "dict",
    "divmod",
    "enumerate",
    "filter",
    "float",
    "format",
    "frozenset",
    "hash",
    "hex",
    "int",
    "isinstance",
    "issubclass",
    "iter",
    "len",
    "list",
    "map",
    "max",
    "min",
    "next",
    "oct",
    "ord",
    "pow",
    "range",
    "repr",
    "reversed",
    "round",
    "set",
    "slice",
    "sorted",
    "str",
    "sum",
    "tuple",
    "zip",
    "ValueError",
    "TypeError",
    "KeyError",
    "IndexError",
    "ZeroDivisionError",
    "Exception",
    "True",
    "False",
    "None",
)

MAX_SOURCE_BYTES = 24_000


class SandboxViolation(Exception):
    """The source would do something an adapter is not allowed to do."""


def validate_source(src: str) -> None:
    if len(src.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise SandboxViolation(f"adapter source exceeds {MAX_SOURCE_BYTES} bytes")
    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        raise SandboxViolation(f"syntax error: {exc}") from exc

    has_parse = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in ALLOWED_MODULES:
                    raise SandboxViolation(f"import of {alias.name!r} is not allowed")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root not in ALLOWED_MODULES:
                raise SandboxViolation(f"import from {node.module!r} is not allowed")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            raise SandboxViolation(f"use of {node.id!r} is not allowed")
        elif isinstance(node, ast.Name) and node.id.startswith("__"):
            raise SandboxViolation(f"dunder name {node.id!r} is not allowed")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise SandboxViolation(f"dunder attribute access {node.attr!r} is not allowed")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            raise SandboxViolation("global/nonlocal declarations are not allowed")
        elif isinstance(node, (ast.AsyncFunctionDef, ast.Await, ast.AsyncFor, ast.AsyncWith)):
            raise SandboxViolation("async constructs are not allowed")
        elif isinstance(node, ast.FunctionDef) and node.name == "parse":
            has_parse = True
    if not has_parse:
        raise SandboxViolation("adapter must define a top-level function parse(raw)")


# The child process. Kept as a string so it can be shipped via ``-c`` and has
# no import path back into the harness.
_RUNNER = r"""
import ast, json, sys
ALLOWED = set(%(allowed)s)
FORBIDDEN = set(%(forbidden)s)
SAFE = %(safe)s

payload = json.loads(sys.stdin.read())
src, raw = payload["src"], payload["raw"]

tree = ast.parse(src)
for node in ast.walk(tree):
    if isinstance(node, ast.Import):
        for a in node.names:
            if a.name.split(".")[0] not in ALLOWED: raise SystemExit("E:import")
    elif isinstance(node, ast.ImportFrom):
        if (node.module or "").split(".")[0] not in ALLOWED: raise SystemExit("E:import")
    elif isinstance(node, ast.Name) and node.id in FORBIDDEN: raise SystemExit("E:name")
    elif isinstance(node, ast.Name) and node.id.startswith("__"): raise SystemExit("E:dunder")
    elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
        raise SystemExit("E:dunder")

import builtins as _b
safe_builtins = {n: getattr(_b, n) for n in SAFE if hasattr(_b, n)}
def _imp(name, globals=None, locals=None, fromlist=(), level=0):
    if name.split(".")[0] not in ALLOWED: raise ImportError(name)
    return _b.__import__(name, globals, locals, fromlist, level)
safe_builtins["__import__"] = _imp

g = {"__builtins__": safe_builtins, "__name__": "adapter"}
exec(compile(tree, "<adapter>", "exec"), g)
out = g["parse"](raw)
if not isinstance(out, list): raise SystemExit("E:parse must return a list")
sys.stdout.write(json.dumps(out, default=str))
"""


def run_adapter(src: str, raw: Any, *, timeout: float = 5.0) -> list[dict[str, Any]]:
    """Execute ``parse(raw)`` from ``src`` in a child interpreter; return its records."""
    validate_source(src)
    runner = _RUNNER % {
        "allowed": sorted(ALLOWED_MODULES),
        "forbidden": sorted(FORBIDDEN_NAMES),
        "safe": list(SAFE_BUILTINS),
    }
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-c", runner],
            input=json.dumps({"src": src, "raw": raw}, default=str),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise SandboxViolation(f"adapter exceeded {timeout}s") from exc
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = err[-1] if err else f"exit {proc.returncode}"
        raise SandboxViolation(f"adapter failed: {tail}")
    try:
        out = json.loads(proc.stdout)
    except ValueError as exc:
        raise SandboxViolation("adapter produced non-JSON output") from exc
    if not isinstance(out, list) or not all(isinstance(r, dict) for r in out):
        raise SandboxViolation("adapter must return a list of dicts")
    return out
