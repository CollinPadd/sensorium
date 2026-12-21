# sensorium — repository summary

**An agent harness for devices that grow their own senses.**

Python · Claude API · 88 tests passing · Apache-2.0 · research/portfolio project

---

## In one paragraph

Most agent frameworks hand a model a fixed set of tools and a loop. Sensorium starts
somewhere else: what does an agent need in order to *extend its own perception* — to
notice something it cannot yet read, ask a person for the hardware that would let it,
wait, and then teach itself to read what arrives — while running unattended for months
on a handheld that loses power without warning? The target device is an AYN Thor, but
it runs anywhere, and it ships with a simulated world so the whole loop can be watched
in a terminal without owning any hardware.

## The design, which is the point

Three mechanisms that are usually conflated are kept apart, because they have different
costs and different lifetimes:

| Primitive | Means | Costs |
|---|---|---|
| **Wake** | *when to think* — a row in a table, scheduled by the agent itself | tokens, every time |
| **Watch** | *what to notice* — a predicate over anything perceivable, 8 kinds | nothing until it fires |
| **Request** | *what to ask a person for* — hardware, software, access, permission | nothing; it is a want, not a check |

An intention that must survive a context reset has to be one of these. The separation is
load-bearing: an agent that can register a free standing condition never needs to spend a
wake going to look at something.

Two further channels carry what the harness cannot generate:

- **`var/material/`** — a directory a person drops things into: a recording, an archive,
  someone else's measurements, a page of text. It is a *transport*, so its files are
  endpoints and the adapter synthesiser works on them — the agent can build an instrument
  for a signal before it owns anything that produces one. One item surfaces at the top of
  every wake, least-recently-seen first.
- **`var/provisioner.md`** — a short standing note the *person* owns, re-read every wake.
  It carries price and promises. It must not carry subject matter, and an earlier version
  of it did; `docs/capability-acquisition.md` records why that was a mistake.

## Why `material/` exists, since it is the least obvious part

An agent whose entire world is its own sensors and its own notes has nothing to become
curious *about*. Three people have independently reported what happens next: give a capable
model unstructured time and a blank folder and it produces a small, tidy visualisation of
some mathematics and announces that it is finished. Persistent memory stops a thread
terminating; it does not give the thread anywhere to go. The channel is deliberately dumb —
least-recently-seen, no relevance ranking — because a channel that fed back the agent's own
preoccupations would be a mirror, which is the thing being avoided.

## Honest status

**Works and is tested:** everything in the layout below, against the simulated world. 88 tests.
Model-backed paths (wake, adapter synthesis, memory folding) are wired against the current
Claude API with adaptive thinking, structured outputs, prompt caching on the frozen system
prompt, and spend accounting from `response.usage`.

**Not yet done:** no online wake has run — no API key has been set against it. The emergence
evals (thread persistence, non-injection A/B, transfer) are specified but unwritten, and they
are the only way to know whether the design works rather than merely reads well. There is no
outbound channel yet, so the agent can file a request but cannot show a person a thing it made.

## Layout

```
src/sensorium/
  observations.py     Observation + store (append-only, SQLite)
  clock.py            Wake + WakeTable            -- when to think
  watch.py            Watch + WatchTable          -- what to notice, 8 predicates
  material.py         the entropy step -- one thing per wake nobody chose
  provisioner.py      the person's standing note -- price and promises, never direction
  memory/             four tiers with token budgets; model-driven folding
  transports/         protocol + simulated, usb, ble, mdns, mqtt, material
  sensors/            Sensor protocol, AdapterSensor (quarantine)
  acquisition/        request ledger; sandbox; model-written driver synthesis
  agent/              frozen system prompt, 19 tools, the wake loop
  safety.py           spend ledger, actuation policy
docs/                 architecture, watches, capability acquisition, safety, deployment
docs/rattle-orbital/  an adjacent experiment -- see below
evals/                sandbox adversarial corpus; online synthesis eval
```

## `docs/rattle-orbital/` — adjacent, unfinished, deliberately included

A port of some orbital-mechanics code into [Rattle](https://github.com/anthropics/rattle),
Anthropic's dependently-typed language for machine-checked contracts, released 2026-12-17.
Contracts are written against a real-valued reference model in ℝ, so *is the model right*
(read it against a textbook) separates cleanly from *does the code compute the model* (the
checker decides).

**Nothing here has been checked** — Rattle needs x86-64 Linux and a 4–6 hour bootstrap.
`HANDOFF.md` carries the verified facts, five open questions, and the order of work.

One result is worth the detour. A contract asserting the pass-geometry angle is strictly
positive is a **theorem in ℝ** and **false in binary64** — 654 counterexamples out of 400,006,
all landing exactly on zero where a rounded product cancels. Found by thirty seconds of random
search *before* any proof was attempted. Given that not-NaN for a single quadratic root is
~180 lines of AnTT in Anthropic's own example, falsify-before-proving is not laziness, it is
the correct order of operations.

## Running it

```sh
pip install -e ".[dev]"
sensorium init                     # state dir, SQLite, memory tiers, provisioner note
sensorium material add <file>      # optional: anything at all, for it to find
sensorium wake                     # one wake against the simulated world (needs ANTHROPIC_API_KEY)
sensorium requests list            # see what it asked for
sensorium requests approve <id>    # say yes
sensorium --sim-elapsed 600 wake   # the dongle "arrives"
pytest -q                          # 88 tests, no credentials needed
```

## Provenance

The design brief is a [LessWrong post](https://www.lesswrong.com/posts/iiaJPFDEQjFgCjx2e/left-to-their-own-my-claudes-developed-hobbies)
in which an unattended agent asked its operator for a $40 SDR dongle so it could "hear the
ferries and the planes over the house." The repo is precise about what actually happened there
— the agent never detected the arrival; its operator photographed the box, and twelve days of
USB-bus checks all returned nothing. The arrival watch here is an *improvement* on the anecdote
rather than a reconstruction of it, and `README.md` says so.
