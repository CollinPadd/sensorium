# Architecture

Sensorium is small on purpose: one process, one SQLite file, four Markdown files, and a
directory of adapters. This document explains the shape and the reasons for it.

## The constraint that shaped everything

The target is a battery-powered handheld that loses power without warning, runs an OS that
kills background work, and has no stable identity for the model between wakes. Every design
decision is downstream of that:

- **All state is in files.** SQLite in WAL mode with `synchronous=NORMAL` survives process
  death. Memory tiers are Markdown. Adapters are directories. `adb pull var/` is a full backup.
- **Nothing lives in the transcript between wakes.** A wake is a fresh conversation. The only
  continuity is what was written to the wake table, the memory tiers, the request ledger, and
  the observation store. If it isn't in one of those, it didn't happen.
- **Everything volatile is in the user turn.** The system prompt is frozen text with a cache
  breakpoint; memory, intent, fired watches, samples, and status arrive in the first user message.
  This keeps prompt caching effective across wakes and keeps operator instructions in the
  authoritative channel.

## Layers

```
 ┌──────────────────────────────────────────────────────────────────┐
 │ agent/      runtime.py (the wake loop)  tools.py  prompts.py    │
 ├──────────────────────────────────────────────────────────────────┤
 │ acquisition/  requests (ledger: wants addressed to a person)     │
 │               synthesis (model writes adapter; validate; save)   │
 │               sandbox  (child interpreter, allowlists, timeout)  │
 ├──────────────────────────────────────────────────────────────────┤
 │ sensors/    Sensor protocol · PhysiologySensor · AdapterSensor   │
 ├──────────────────────────────────────────────────────────────────┤
 │ transports/ Endpoint · Transport protocol · registry             │
 │             simulated · usb · ble · mdns · mqtt                  │
 ├──────────────────────────────────────────────────────────────────┤
 │ observations.py · clock.py · watch.py · memory/ · safety.py · db  │
 └──────────────────────────────────────────────────────────────────┘
```

Dependencies point downward only. `transports/` knows nothing about observations;
`sensors/` knows nothing about the model; `acquisition/` knows nothing about wakes or watches;
`watch.py` knows about observations and endpoints but nothing about requests (the `request_id` on
a watch is an opaque string it never dereferences — the runtime does that). `agent/runtime.py` is
the only module that imports from everything.

## Three mechanisms for "later"

Kept separate deliberately, because an earlier version collapsed two of them and lost generality
(the story is in [`watches.md`](watches.md)):

| | Carries | Costs | Answers |
|---|---|---|---|
| **Wake** (`clock.py`) | an intent | tokens, when it fires | *when should I think?* |
| **Watch** (`watch.py`) | a predicate + a reason | nothing until it fires | *what should I notice?* |
| **Request** (`acquisition/`) | a question + a spec | a person's attention | *what should I ask for?* |

## Transports vs. sensors vs. adapters

This is the separation that makes self-extension possible, so it's worth being precise.

- A **transport** finds **endpoints** and reads **raw** data from them. It returns a `dict` or
  `bytes` and has no opinion about meaning. `probe()` goes deeper than `discover()` — it
  enumerates a GATT table, fetches TXT records, collects a few sample payloads — and that probe
  is the raw material for synthesis.
- A **sensor** is anything with `sample() -> list[Observation]`. The registry doesn't care
  how. The agent's tools don't either.
- An **adapter** is a sensor made from an endpoint + a transport + a `parse()` function. The
  harness ships none; the agent writes them. `AdapterSensor.sample()` does
  `transport.read(endpoint, read_params)` → `run_adapter(source, raw)` → `Observation` rows,
  enforcing quarantine on the way.

Because every adapter emits the same record type, the `observe` tool and `ObservationStore.kinds()`
work on kinds that did not exist when the harness was written.

## The wake, in detail

`Runtime.wake()` in `agent/runtime.py`:

1. `spend.can_start()` — refuse if today's cap is reached. Nothing is requested.
2. `discover()` — every available transport; upsert into the `endpoints` table.
3. `sensors.sample_all()` — record everything; errors are reported, never fatal.
4. `_evaluate_watches(endpoints, out)` — build a `WatchContext` (endpoints, observation store,
   now) and evaluate every active watch. Ordering is deliberate on both sides: *after* sampling,
   so a watch can fire on a reading taken seconds ago rather than one from the previous wake;
   *before* the model call, so whatever the agent was watching for is already waiting for it
   instead of being something it has to go and look for. A fired watch that carries a
   `request_id` fulfills that request. Each firing is written into episodic memory *and* the
   wake message, with the agent's own note about why it was watching.
5. Compose the user message: `memory.render()` (all four tiers with budget headers), the wake's
   intent, fired watches, samples, `status_text()`, and a nudge on first wake.
6. `client.beta.messages.tool_runner(...)` with the frozen system prompt, adaptive thinking,
   configured effort, the tool list, `max_iterations`, and server-side fallbacks. Each yielded
   message's `usage` is added to the spend ledger; the loop stops on `refusal`, `max_tokens`,
   or the per-wake cap.
7. Close out: append the final text to `verbatim`; truncate `verbatim` to budget; if `episodic`
   is over budget, `fold_episodic()`; if no wake is pending, schedule one 24h out and say so
   in episodic; mark the fired wake (re-arming it if recurring); end the spend run.

The harness guarantees invariants the agent might forget: there is always a pending wake, the
tiers are always within budget at rest, every dollar is attributed to a run.

## Memory folding

`memory/compaction.py`. When `episodic` exceeds its budget, the oldest N entries are popped and
the model is asked, with structured output, to rewrite `semantic` so nothing durably true is
lost, and to list what it chose not to carry forward. The fold is itself recorded as an
episodic entry. If parsing fails, the popped entries are put back — the tier stays over budget
rather than lose data, and the next wake tries again.

`verbatim` is never folded. It is the raw tail of the agent's own closing notes, truncated
oldest-first. The point is that the agent can hear its own recent voice without a summarizer
smoothing it.

## Why SQLite and Markdown rather than a vector store

Because the device is the database. A handheld with intermittent connectivity and no server
needs a store that is one file, crash-safe, queryable by time and entity, and inspectable with
`sqlite3` from a shell. Embeddings for acoustic kinds are on the roadmap and will live in a
table alongside the observations they describe, not in a separate service.

## What the model is and isn't trusted with

The model decides what to attend to, what to ask for, what to remember, and how to parse a new
endpoint. The harness decides whether a request is approved (it asks a human), whether an
adapter is allowed to run (sandbox + validation), how much can be spent, and that the loop
continues. The model's code never touches the harness's state directly; it goes through tools
with validated arguments and returns records that are checked before they're stored.
