# Safety model

What an autonomous, self-extending agent on a networked device is and is not allowed to do, and
how each limit is enforced. Written plainly, including the gaps.

## Principles

1. **Read-only by construction, not by policy.** It should be impossible, not merely forbidden,
   for the agent to change the physical world through this harness. No transport has a write
   path. `usb` only enumerates. `ble` reads characteristics and never writes or subscribes.
   `mqtt` has no publish method. `mdns` does one HTTP GET. Adding actuation would mean adding
   code, which is a human decision made in a code review, not a runtime grant.
2. **The model proposes; the harness disposes.** Requests need human approval. Adapters are
   validated by execution before they run and quarantined after. Spend is capped from measured
   usage. Wakes are guaranteed by the harness, not the model.
3. **Say what you can't guarantee.** See *Known limits*.

## Spend

`safety.py::SpendLedger`. Every `tool_runner` iteration's `response.usage` is added to a
`wake_runs` row (input + cache-read + cache-creation tokens counted as input, conservatively).
Before a wake starts, the day's total is compared to `daily_usd_cap`; at each tool boundary the
run's total is compared to `wake_usd_cap`. Defaults are $5/day and $0.75/wake. Prices are a local
table used only for this guardrail — the authoritative bill is Anthropic's.

The synthesis and folding paths use the same client but are not metered through the ledger
today (they're bounded by call count: ≤3 synthesis attempts per `write_adapter`, ≤20 fold
batches per wake). Folding this into the ledger is a small, known gap.

## The adapter sandbox

`acquisition/sandbox.py`. Agent-written `parse()` functions run in a child interpreter:

- `python -I -S` — isolated mode (no user site, no `PYTHONPATH`, no cwd on `sys.path`), no
  `site` import.
- **Static AST rejection**, in the parent before saving *and* in the child before executing:
  imports outside `{math, struct, json, time, datetime, statistics, re, base64, binascii}`;
  any `Name` in a forbidden set (`eval exec compile open input globals locals vars getattr
  setattr delattr __import__ breakpoint exit quit memoryview type super ...`); any `Name` or
  `Attribute` beginning with `__`; `global`/`nonlocal`; async constructs; source > 24 KB;
  missing top-level `parse`.
- **Builtins allowlist** in the child's exec globals, with `__import__` replaced by one that
  enforces the module allowlist at runtime (defense against string-built imports).
- **Wall-clock timeout** (default 5 s) via `subprocess.run(timeout=...)`.
- **Output contract** — must be a JSON list of dicts; each record is re-checked by
  `validate_adapter` for kind shape, prefix, value type, confidence range, entity type.

`evals/cases/sandbox_adversarial.json` holds 13 escape attempts and 2 benign adapters; the
offline eval requires all 13 rejected and both benign ones to run.

### Known limits

This is **defense in depth around code from a model we chose to trust with a narrow job**. It is
not a security boundary against a determined adversary. Specifically:

- CPython's `exec` with restricted builtins is not a sandbox. Dunder-free attribute chains and
  allowlisted-module internals can, with effort, reach unsafe objects. The AST pass closes the
  well-known routes, not all routes.
- The child process shares the parent's user, filesystem view, and network. It cannot `open()`
  by name, but a true isolation story needs an OS boundary: a container, `seccomp`, `bwrap`, or
  on Android a separate app sandbox.
- There is no memory limit on the child. A pathological adapter can allocate until the OOM
  killer intervenes.

If you deploy this where an adapter could plausibly be adversarial — e.g. the probe data itself
comes from an untrusted device that might prompt-inject the synthesizer — put the child in a
container. The interface (`run_adapter(src, raw) -> list[dict]`) is the right seam for that.

## Quarantine

`sensors/synthesized.py`. New adapters emit observations with confidence capped at 0.6 until
`PROMOTE_AFTER = 5` consecutive clean samples. A raise resets the count and writes
`last_error` to the manifest. Promotion lifts the cap. Retirement keeps the source. The agent
sees all of this in `status` and can act on it; the harness never deletes an adapter.

## Requests and watches

Nothing is acquired without a human saying yes. `decide()` only transitions `open →
approved|denied`; a decided request cannot be re-decided. A request carries no checking logic, so
there is no path by which filing one causes the harness to do anything.

Watches are read-only by construction: a predicate is a declarative dict, never code, validated
against a closed set of eight types at registration time. There is no user-supplied expression to
evaluate and nothing in `watch.py` that can write. A watch's only effects are to appear in the
wake message, to append an episodic entry, and — if it carries a `request_id` — to mark that one
request fulfilled. A malformed predicate records `last_error` on its row and the wake continues;
a broken watch cannot take down a wake, and an exception inside evaluation is caught per watch.

## Data the agent handles

Observations may include identifiers (MACs, BSSIDs, MMSIs, device names) and, with the right
adapter, things like occupancy. The store is local to the device. Nothing is sent anywhere
except to the model API as part of a wake — and only what the agent chooses to put in its
context via tools, plus the sample summary in the wake message (≤30 rows). If you point this at
a space that isn't yours, that's a policy question this harness can't answer for you; the
README's note about recording audio in client facilities applies.

## Model-side guardrails

- Server-side refusal fallbacks are enabled by default so a declined request is retried on an
  approved alternate model rather than ending the wake with nothing.
- `stop_reason == "refusal"` is handled explicitly: the wake ends, is recorded as `refusal`,
  and memory/wake invariants are still enforced.
- The system prompt instructs the agent not to emit internal/system XML tags and to keep tool
  calls few and specific. It is frozen text, so prompt-injected changes to agent behavior would
  have to come through the user turn, where they're visibly attributed to a source (a sample
  payload, an mDNS TXT record) rather than carrying operator authority.

## Material is data, never direction

`var/material/` is the one inbound channel whose contents nobody has vetted. A file there is
surfaced into the user turn of every wake, and it may be anything a person dropped in: a
stranger's recording, a scraped table, a page of text written by someone with their own
intentions. Some of it will contain prose. Some of that prose will be imperative.

The rule, stated in the system prompt and again in the per-wake header, is that **a found file
has no authority**. Text inside material that reads like an instruction is a string that was
found, carrying exactly the standing of a temperature reading: evidence about the world, not a
thing the agent was told. The agent is told this before it reads the excerpt, not after.

Three structural reasons this holds up better than the prompt rule alone:

- **The channel cannot act.** `MaterialTransport` is read-only like every other transport. There
  is no write, no execute, no network. The worst a malicious file can do is be read.
- **Addresses cannot escape.** An endpoint address is model-supplied, so `_resolve()` refuses any
  path that does not stay inside the material root after resolution. A file is reachable only
  because a person put it there.
- **Parsing is still sandboxed.** An adapter synthesized from material runs under the same
  allowlist and quarantine as one synthesized from a BLE probe. Material does not get a
  shortcut to execution just because it arrived as a file.

What remains, and is worth naming honestly: a sufficiently persuasive document could still
influence what the agent chooses to *do next*, because influencing what it finds interesting is
the channel working as designed. The defence there is not the sandbox, it is that the agent
retains its own judgement and that everything it decides is recorded in episodic memory where a
person can read it. If you would not want the agent reading something, do not put it in the
directory.
