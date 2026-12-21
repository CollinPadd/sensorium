# The harness before this one

Sensorium is the second agent harness I built in 2026. The first ran from March to August inside
a closed enterprise warehouse-management platform, for a consulting practice that implemented
that platform at customer sites. It cannot be published: the knowledge inside it belongs to the
company that paid for it, and the company's own planning documents said so in as many words.
The *shape* of it can be published, and six of its decisions are load-bearing in this repository.
This document is the lineage, so that the reasoning here doesn't look like it arrived fully formed.

The README's "Lineage" line is about something else -- the LessWrong post that supplied the design
brief. This file is about the harness that supplied the habits.

## What it was

A set of Claude Code skills organised by the phase of a consulting engagement (define, build,
validate, deploy), reading from a knowledge store and writing documents, SQL, and exported
workflow packages for a platform that had no public documentation. The parts that matter here:

| Part | What it did |
|---|---|
| **Four-layer knowledge store** | `core` (reusable methodology), `domain-pack` (one per functional area), `customer-overlay` (one JSON per tenant, never in core), `execution-memory` (run logs, scores, corrections; append-only) |
| **Seven required tags** on every artifact | layer, phase, module, artifact type, confidence (`draft / tested / production`), scope, source of truth -- so the agent could read metadata for the whole corpus in a few hundred tokens and open only what matched |
| **A written retrieval policy** | index pass, then focus pass, then synthesis; *"do not load full raw files unless explicitly requested"* |
| **A promotion gate** | each knowledge pack had an owner, a backup reviewer, and a concrete testable rule for moving `draft → tested → production` |
| **A generate-and-verify loop** | a machine-readable template spec as the contract between extraction and generation; an evaluator comparing generated documents to human-written references on ~15 boolean checks; an iteration log with a `learnings` field addressed to the skill itself |
| **A shared error taxonomy** | one file of codes with severity and a logging minimum, referenced by every tool |
| **A read-only SQL gate** | a query ran only if it started with an allowed token *and* contained no blocked keyword; every run ended by stating that no writes had occurred |
| **Tenant overlays with secret references** | `password_secret_ref: "secret://tenant/purpose"`, resolved at runtime, never a value |

It worked. The document generator reached 15/15 against a human reference on its third flow type.
The automation it was built around cut a 400-row handoff workbook from four to six hours of
manual work to two or three.

## What carried over, and what changed in the carrying

| There | Here | What changed |
|---|---|---|
| Four knowledge layers, with a retrieval policy the *model* was asked to follow | Four memory tiers with hard token budgets; the harness folds episodic into semantic when over budget | The discipline moved from an instruction to a mechanism. The first harness said "index first"; this one cannot exceed the budget at rest, whatever the model does |
| A promotion gate run by people -- owner, reviewer, rule | Adapter quarantine: confidence capped at 0.6, promoted to `trusted` after five consecutive clean samples, reset on failure | The gate became mechanical. The parked next step -- promotion when a formal contract discharges -- is the same idea with the sample test replaced by a proof |
| An evaluator measuring *output* against a human reference, with a persistent iteration log | `evals/` for adversarial adapter sources, and a regression test that fails the build if any topic word re-enters the system prompt or the provisioner template | The thing under test moved from the output to the *prompt*. The first loop asked "is this document right?"; this one asks "has anything leaked into the frozen text that would make the agent's wants not its own?" |
| Tenant overlays: what is about one customer never enters core; secrets are references | `var/provisioner.md`: what is about the person never enters the frozen system prompt; it carries price and promises, never direction | Same separation, learned twice for different reasons. There it was confidentiality -- a client's config must not leak into another client's skill. Here it is steering -- a person's interests in the frozen text turn into the agent's assignment |
| A read-only SQL gate by regex, plus an explicit "no writes occurred" statement per run | Transports with no write path; a sandbox for model-written code; spend caps from `response.usage` | There is nothing to gate. The first harness filtered writes out of a channel that could write; this one has no such channel, and actuation is a single switch, default off |
| Session-economics rules in `CLAUDE.md` -- don't re-read, output costs ~5x input, compact at task boundaries -- and a tool that audited transcripts and found cost grows quadratically with session length because every request re-reads the prefix | A frozen system prompt with a cache breakpoint; everything volatile in the user turn; a fresh conversation per wake | The first harness told the operator how to be cheap. This one is cheap by structure, because the device it runs on cannot afford to be otherwise |

## What the first one got wrong that this one fixes

**The learning loop was closed by a human.** After enough real runs you opened a new chat and
said *"read the patterns file and update the skill to close the gaps."* The log of what went
wrong was excellent; the step that acted on it was manual. Sensorium's adapter promotion and
the fold are the automated versions, and the evaluator-with-learnings is on the roadmap below
precisely because the automated versions are not yet as expressive as the manual one was.

**There was no entropy source.** The agent's world was a ticket tracker and a database schema.
Every skill was a document generator because the agent only ever produced what it was pointed
at; nothing in its inputs arrived from outside the work. That is the failure the README
describes -- persistent memory stops a thread terminating; it does not give it somewhere to go
-- and `var/material/` exists because the first harness demonstrated the gap for five months
without my noticing it was a gap.

**The altitude mistake was already there.** The `arrival_check` story in
[`watches.md`](watches.md) -- a specific anecdote hard-coded where a general primitive belonged
-- has an ancestor. An early skill encoded one customer's ticket-label workflow as the workflow,
until a second customer's labels differed and the rule had to become *"read the label from the
ticket and match by intent, not exact string."* Same lesson, smaller stakes, learned first.

## What the first one did that this one does not, yet

**A shared error taxonomy.** Codes, severity `P0`–`P3`, and a logging minimum (code, severity,
workflow, source, remediation hint, timestamp), referenced by every tool. Sensorium's errors are
reported and never fatal, which is the right default for an unattended device, but they are not
classified. A taxonomy would let a watch fire on *a class of failure* rather than on silence.

**A longitudinal evaluator.** The first loop kept an append-only log per flow with scores, gaps,
and a `learnings` field, and the generator's quality was visible as a series. Sensorium's evals
are pass/fail on a fixed corpus. The roadmap item is an eval that runs after each wake against a
small set of reference behaviours and logs the series, so drift in the agent's conduct is as
visible as drift in a parser.

Both are small. Both are listed here so the comparison is honest in both directions.

## Two stories from it, told without the platform

**The ghost inventory.** An inventory-adjustment procedure found the row to update with
`SELECT TOP 1` and no `ORDER BY`, matching on the *date part* of a timestamp. When two rows
shared a date but not a time -- which a midnight FIFO date made common -- the choice was
arbitrary. Grab the wrong row and the following `UPDATE` matched nothing; row count zero sent
the procedure into its `INSERT` fallback; the result was either a duplicate-key rollback or a
new row that should not exist, visible on the warehouse floor as a positive and negative
quantity sitting together at a fork location. Root cause came from tracing the call chain from
the handheld down three procedures. Reproducing it in a development database took three
attempts, the first two failing on reference data that existed only in production. The fix was
one `ORDER BY`. The iteration log's instruction -- *read this before writing a new reproduction
script* -- is the direct ancestor of the handoff convention this repo's `docs/` follows.

**The generator that was more right than the reference.** The first scored run of the document
generator came back 14/15. The one failed check was scenario count: it produced eleven where the
human reference had ten. The eleventh was correct -- the human had merged two paths that the
flow diagram kept separate. The evaluator was changed so that producing more than the reference
is not, by itself, a failure. The check that caught it was the one measuring the *shape* of the
output rather than its contents, which is why sensorium's regression test is shaped the way it is.

## What is not in this repository

The platform's object model, schema, and stored-procedure standard. The methodology content --
phase durations, workshop cycles, role definitions. Every customer name, hostname, and
configuration. The knowledge packs, which were identified internally as the competitive asset.
Three credentials that were found in the archive during extraction, and two more encoded in a
docstring as "examples." The extraction itself was done with a scanner that classifies files by
the markers they contain; that scanner, with its marker lists replaced by placeholders, is one of
the few artifacts from the first harness that can be shown directly.
