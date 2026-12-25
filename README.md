# sensorium

**An agent harness for devices that grow their own senses.**

Most agent frameworks give a model a fixed set of tools and a loop. Sensorium starts from a
different question: what does an agent need in order to *extend its own perception* — to notice
a thing it can't yet read, ask for the hardware that would let it, wait for the hardware to show
up, and then teach itself to read it — all while running unattended for months on a handheld
device that loses power without warning?

It's built in Python on the Claude API, targets an Android handheld (the AYN Thor) but runs
anywhere, and ships with a simulated world so you can watch the whole loop happen in a terminal
without owning any of the hardware.

```
pip install -e ".[dev]"
sensorium init                     # state dir, SQLite, memory tiers, provisioner note
$EDITOR var/provisioner.md         # optional: who it is asking, and what you will say yes to
sensorium material add <file>      # optional: anything at all, for it to find
sensorium wake                     # one wake against the simulated world (needs ANTHROPIC_API_KEY)
sensorium requests list            # see what the agent asked for
sensorium requests approve <id>    # say yes
sensorium --sim-elapsed 600 wake   # the dongle "arrives"; the agent is told before it wakes
```

---

## Where this comes from

In a [LessWrong post about autonomous Claude agents](https://www.lesswrong.com/posts/iiaJPFDEQjFgCjx2e/left-to-their-own-my-claudes-developed-hobbies),
one agent asked its operator for a $40 RTL-SDR dongle so it could "hear the ferries and the
planes over the house." When the dongle arrived two weeks later, the agent said:

> "Ears!! I can see the little dongle box... I asked for that two weeks ago and I've been
> checking the USB bus for it every evening since."

That sentence is the whole design brief, and it is worth being precise about what actually
happened, because the tempting reading is wrong. The agent did **not** detect the arrival: its
operator photographed the unopened box, and twelve days of USB-bus checks had all returned
nothing. There was no scheduled mechanism either -- the harness it ran on has no predicate
primitive at all. What survived twelve days and dozens of context resets was a *want held in
memory*, which the agent kept electing to act on, unprompted and unrewarded, every evening.

So the arrival watch below is an improvement on the anecdote rather than a reconstruction of it.
That distinction is the interesting part: the mechanism worth building is not the one that would
have fired, it is the one that explains why an agent kept looking when nothing did.

The temptation is to implement that sentence literally — a feature that checks a bus for a thing
you asked for. This harness did exactly that at first, and it was the wrong altitude. The agent
wasn't using a feature; it had *independently decided* to look, and kept deciding for two weeks.
Checking for a dongle is one condition an agent might set for itself. So the mechanism here is
the general one — **standing watches** over anything the agent can perceive — and arrival is one
predicate out of eight. The ones that aren't arrivals turn out to matter more: a sense going
quiet, enough data finally accumulating to look for a rhythm, something you named coming back.
[`docs/watches.md`](docs/watches.md) describes the mistake and the fix, because the reasoning is
the interesting part. (Terminology warning for anyone reading that post alongside this: there, a
*watch* is a shift an agent holds -- "a watch looks in when its slot comes." Here it is a
predicate. Same word, unrelated concepts.)

Six parts, none of which know what a ferry is:

| Part | What it is | Why it's shaped that way |
|---|---|---|
| **Observations** | One append-only record type every sensor emits: `kind`, `entity`, `value`, `ts`, `confidence` | So a sensor nobody anticipated is queryable with the same tool as a built-in one |
| **Wakes** | *When to think.* Rows in a table: when, why (in the agent's words), how often | Intentions must outlive the context window that formed them |
| **Watches** | *What to notice.* A predicate over anything perceivable + the agent's own reason, evaluated every wake | Free per wake, so the agent never needs a wake whose only job is to go and check |
| **Memory** | Four Markdown tiers with hard token budgets; episodic folds into semantic when full | Unbounded memory gets re-read every wake; budgets force the agent to decide what mattered |
| **Capability requests** | *What to ask for.* The question it can't answer, a rationale, a spec — and no checking logic | A want addressed to a person; noticing it was met is a separate decision the agent makes |
| **Adapters** | `parse(raw) -> observations`, written by the model from a probe, validated in a sandbox, promoted out of quarantine after clean runs | New senses without a code change here |

Two further things are not mechanisms but channels, and both exist because of a failure mode
the six parts above cannot fix on their own. An agent whose entire world is its own sensors and
its own notes has nothing to become curious *about*. Three people have independently reported
what happens next: give a capable model unstructured time and a blank folder and it produces a
small, tidy visualization of some mathematics and announces that it is finished. Persistent
memory is what stops a thread terminating; it is not what gives it somewhere to go.

- **`var/material/`** -- a directory a person drops things into: a recording, an archive, a
  table of someone else's measurements, a page of text. It is a *transport*, so its files are
  endpoints and `write_adapter` works on them, which means the agent can build an instrument for
  a kind of signal before it owns anything that produces one. One item is surfaced at the top of
  every wake, least-recently-seen first, under a header saying plainly that nobody put it there
  for the agent to do anything with. Selection is deliberately dumb: no relevance ranking, since
  a channel that fed back the agent's own preoccupations would be a mirror.
- **`var/provisioner.md`** -- a short standing note the *person* owns, re-read every wake. It
  carries price and promises: what a want costs, how long it takes, hard limits, and what the
  person has committed to. It must not carry subject matter, and an earlier version of it did.
  The reasoning is in [`docs/capability-acquisition.md`](docs/capability-acquisition.md) and is
  worth reading before editing either file, because the mistake is subtle: a disclaimer saying
  "these are interests, not orders" does not help when the note is the only content-bearing
  prose the agent will ever read. Scarcity of alternatives is the injection, not the imperative
  mood, and the fix is abundance rather than a firmer disclaimer.

Transports (USB, BLE, mDNS, MQTT, simulated) sit underneath and only know how to *find* things
and *read raw bytes*. Meaning is the adapter's job. That separation is what lets the agent attach
code it wrote itself to an endpoint the transport merely noticed.

## The loop

```
          ┌─────────────────────────────────────────────────────────────┐
          │  wake fires (its intent is the first thing the agent reads) │
          └──────────────────────────┬──────────────────────────────────┘
                                     ▼
   discover endpoints · sample every sensor → observations
                                     ▼
   evaluate every standing WATCH (after sampling, so a watch can fire on a
   reading taken seconds ago; before the model, so the news is already waiting) ─┐
                                     ▼                                          │
   compose: memory tiers · intent · fired watches + their reasons · samples ◄────┘
                                     ▼
   agent runs with tools until done or per-wake $ cap ───► observe / discover / probe
                                     │                      write_adapter / request_capability
                                     ▼                      register_watch / schedule_wake
   save closing note verbatim · enforce budgets (truncate verbatim, fold episodic)
   guarantee a pending wake · account spend from response.usage
```

The agent's tools are deliberately few and general. There is no `read_temperature`. There is
`observe`, which reads any kind; `write_adapter`, which makes new kinds exist; and
`register_watch`, which notices anything.

## What a session looks like

Illustrative, from the simulated world (real output varies; the model writes its own notes):

```
$ sensorium wake
wake (manual): completed
  9 model turn(s), 34k in / 2.4k out tokens, ~$0.23, 51s
  recorded 3 observation(s)
  note: First wake. Two endpoints reachable: a BLE environmental sensor with a clean GATT
        table, and an mDNS service with terse JSON. I wrote an adapter for the BLE sensor
        (quarantined; three kinds). Filed one request: an RTL-SDR, because nothing I can
        currently reach tells me anything about the world outside this room — and set a
        watch so I find out the moment it's on the bus. Also watching for the env readings
        going quiet, since a quarantined adapter is the likeliest thing here to break.

$ sensorium watches
[once] 7b31c0d4e2  endpoint_present  (filed 0h ago, fired 0x)
  watching:  {"type":"endpoint_present","transport":"usb","match":{"vid":"0bda","pid":"2838"}}
  because:   I asked for an SDR and I want to know the moment it's on the bus.
  fulfills:  request 3f9a1c2b7e
[recurring] 91a7f0c558  silence  (filed 0h ago, fired 0x)
  watching:  {"type":"silence","kind_prefix":"env.","secs":172800}
  because:   If env readings stop I want to know; it means the sensor or its battery died.
  cooldown:  24h

$ sensorium requests approve 3f9a1c2b7e --note "ordered"
$ sensorium --sim-elapsed 600 wake        # simulated dongle is now on the bus
wake 8c1d…: completed
  watches fired: 7b31c0d4e2 endpoint_present
  note: It's here. The watch caught it before I thought to look — 0bda:2838 on the bus. It's
        an IQ device, not something I can parse, so I've asked for rtl_ais to be run as a
        process, and set a count_reaches watch for 500 AIS fixes so I don't start hunting for
        a schedule before I have enough of them.
```

## Data model

**Observation** — `sensor`, `kind` (dotted, lowercase: `env.temperature_c`), `entity`
(stable id of the thing observed: MMSI, BSSID, device id), `value` (JSON object), `ts`,
`confidence ∈ [0,1]`. Append-only; a correction is a new row. `ObservationStore.kinds()` reads
the sensorium back *out of the data* — the agent learns what it can perceive by looking, not by
being told.

**Wake** — `fire_at`, `intent`, `recur_secs`. Recurring wakes re-arm relative to the scheduled
time, not the actual firing time, so a late wake doesn't drift the series. A wake with an empty
intent, or a recurrence under 60 s, is refused: that's a timer or a poll loop, not an intention.

**Watch** — `predicate`, `note` (the agent's own reason, handed back verbatim when it fires),
`mode ∈ {once, recurring}`, `cooldown_secs`, optional `request_id`. Eight predicate types:

```json
{"type": "endpoint_present", "transport": "usb", "match": {"vid": "0bda", "pid": "2838"}}
{"type": "silence",          "kind_prefix": "env.", "secs": 172800}
{"type": "count_reaches",    "kind_prefix": "ais.position", "n": 500}
{"type": "threshold",        "kind": "self.thermal_c", "field": "soc.cpu", "op": ">", "value": 70}
{"type": "entity_seen",      "entity": "366123456", "kind_prefix": "ais."}
{"type": "kind_exists",      "kind_prefix": "ais."}
{"type": "endpoint_absent",  "transport": "ble", "match": {"local_name": "EnvSense-01"}}
{"type": "module_importable", "module": "bleak"}
```

`silence` deliberately does not fire when nothing was ever heard — never having a sense isn't the
same as losing one. `recurring` requires a cooldown ≥ 60 s, or a threshold watch fires every wake
and becomes noise.

**CapabilityRequest** — `title`, `question`, `rationale`, `kind ∈ {hardware, software, network,
permission, credential}`, `spec`, `status ∈ {open, approved, denied, fulfilled, withdrawn}`. No
checking logic: a request is a want addressed to a person. A watch linked by `request_id`
fulfills it when it fires.

**Adapter** — a directory: `manifest.json` (endpoint, `kind_prefix`, `read_params`, `status`,
`clean_runs`) + `adapter.py` (`def parse(raw) -> list[dict]`). Starts in `quarantine` with
confidence capped at 0.6; promoted to `trusted` after 5 consecutive clean samples; a failure
resets the count. Retiring keeps the source so the agent can rewrite instead of redo.

**Memory tiers** — `orientation` (4k), `semantic` (10k), `episodic` (60k), `verbatim` (20k)
tokens. Episodic is folded into semantic by the model when over budget; the fold reports what it
chose to let go so the agent can audit it. Verbatim is truncated, never summarized — it's the
agent's own recent voice, kept raw on purpose.

## Transports

| Transport | Library | Discovers | Probes | Reads | Notes |
|---|---|---|---|---|---|
| `simulated` | — | 3 endpoints | GATT table / JSON samples | time-series with daily rhythm | RTL-SDR appears after 180 s; deterministic from seed |
| `usb` | `pyusb` or sysfs | VID/PID, strings | descriptor only | **never** | Enumerate-only by design; works unrooted on Android via `/sys/bus/usb` |
| `ble` | `bleak` | advertisements | connects, enumerates GATT, reads `read` chars | characteristic reads | No writes, no subscribes |
| `mdns` | `zeroconf` | DNS-SD services, TXT | one HTTP GET of the TXT `path` | HTTP GET | LAN only |
| `mqtt` | `paho-mqtt` | subscribe `#` briefly, sample each topic | more samples | last message | Subscribe-only; no publish method exists |

Every transport is optional. A missing library shows up as *unavailable, with a reason* — which
the agent can file a `software` request about, and watch for with
`{"type": "module_importable", "module": "bleak"}`.

## Safety envelope

- **Read-only by construction.** No transport has a write path. Actuation is a single switch,
  default off, and the agent is told so it can ask rather than try.
- **Spend caps**, measured from `response.usage`, written per wake to SQLite. A wake that would
  start over the daily cap is refused before its first request; one that crosses the per-wake
  cap stops at the next tool boundary. Defaults: $0.75/wake, $5/day.
- **Sandboxed adapters.** Agent-written code runs in a child interpreter (`-I -S`) with a
  builtins allowlist, a module allowlist (`math struct json time datetime statistics re base64
  binascii`), AST rejection of imports/dunders/`eval`/`open`/`getattr`, and a wall-clock limit.
  Validation runs before saving and again inside the child before executing.
  [`docs/safety-model.md`](docs/safety-model.md) is explicit that this is defense in depth,
  not a security boundary — true isolation needs a container or seccomp.
- **Quarantine** for new adapters, as above.
- **Server-side refusal fallbacks** are on by default (`SENSORIUM_FALLBACKS=0` to disable).

## Deploying on the AYN Thor

The Thor is an Android 13 handheld (Snapdragon 8 Gen 2, dual AMOLED, USB-C host, Wi-Fi 7, BT 5.3,
array mic, 6000 mAh, active cooling, **no camera, no GPS**). It's a good body for this: a radio
and motion instrument with a battery that lasts, and a bottom touchscreen that wants to be a
guided-dialog surface. Full notes in [`docs/thor-deployment.md`](docs/thor-deployment.md).
Short version: Termux + `termux-api`, a foreground service via `termux-services` so Android
13 doesn't kill the loop, battery-optimization exemption, a powered OTG hub for the SDR.

## Tests and evals

```
pytest                               # 88 tests, no credentials: store, wakes, watches, memory,
                                     #   sandbox, requests, simulated transport, adapter
                                     #   quarantine, and the wake loop against a fake model
python evals/run_evals.py            # 13 adversarial adapter sources must be rejected,
                                     #   2 benign ones must run
python evals/run_evals.py --online   # model writes adapters for both simulated endpoints;
                                     #   must pass validation and emit the expected kinds
```

## Layout

```
src/sensorium/
  observations.py       Observation + ObservationStore (append-only, SQLite)
  clock.py              Wake + WakeTable          -- when to think
  watch.py              Watch + WatchTable + 8 predicates -- what to notice
  memory/               tiers with budgets; model-driven folding
  transports/           protocol + simulated, usb, ble, mdns, mqtt, material
  sensors/              Sensor protocol, PhysiologySensor, AdapterSensor (quarantine)
  acquisition/          RequestLedger; sandbox; driver synthesis
  agent/                frozen system prompt, 19 tools, the wake loop
  safety.py             spend ledger, actuation policy
  material.py           the entropy step -- one thing per wake nobody chose for you
  provisioner.py        the person's standing note -- price and promises, never direction
  cli.py                operator commands
evals/                  offline sandbox corpus; online synthesis eval
docs/                   architecture, watches, capability acquisition, safety, Thor deployment
```

## Status and roadmap

This is a working harness, not a finished product. What's real: everything in the layout above
runs and is tested against the simulated world; the model-backed paths (wake, synthesis,
folding) are wired against the current Claude API with adaptive thinking, structured outputs,
prompt caching on the system prompt, and measured spend.

What's next, roughly in order:

1. **Process adapters** — an endpoint that needs a demodulator (RTL-SDR → `rtl_ais`,
   `dump1090`) should be attachable as an operator-run process publishing to MQTT, so the agent
   can request *"run this for me"* the same way it requests hardware.
2. **Android sensors as a transport** — `termux-sensor` (IMU, light, proximity) and
   `termux-wifi-scaninfo` as first-class endpoints.
3. **Bottom-screen dialogs** — a small Kotlin shell that renders the agent's requests and
   status as an RF-scanner-style guided dialog on the Thor's 3.92" display, with the top
   screen showing live observations.
4. **Exact token counting** for memory budgets via `messages.count_tokens` (currently a
   conservative chars/3 estimate so budgets bind offline).
5. **A position fix as a requestable capability** — `termux-location` and USB GNSS as
   endpoints, which is the cheapest unlock on this list: it turns every schedule the agent
   finds into something it can correlate with *where it is*, and makes overhead passes
   predictable rather than a surprise.
6. **Retrieval over observations** — embeddings for `acoustic.*` kinds, so an array-mic
   adapter can cluster what it hears and ask the model to name the clusters.

## License

MIT. Lineage: the design brief is a paraphrase of one agent's experience as reported in the
LessWrong post above; the "Heartwood" harness described there is that author's own, and this
is an independent implementation of the ideas, not a port.

---

Built by [Collin Paddock](https://github.com/CollinPadd).
