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
sensorium init                     # state dir, SQLite, memory tiers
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

That sentence is the whole design brief. An intention survived two weeks and a few hundred
context resets because it was stored as a *scheduled check*, not as a line in a transcript. The
agent had a standing want, a way to detect fulfillment, and a sense of its own continuity.

Sensorium generalizes that into a harness with five parts, none of which know what a ferry is:

| Part | What it is | Why it's shaped that way |
|---|---|---|
| **Observations** | One append-only record type every sensor emits: `kind`, `entity`, `value`, `ts`, `confidence` | So a sensor nobody anticipated is queryable with the same tool as a built-in one |
| **Wakes** | Rows in a table: *when*, *why* (in the agent's words), *how often* | Intentions must outlive the context window that formed them |
| **Memory** | Four Markdown tiers with hard token budgets; episodic folds into semantic when full | Unbounded memory gets re-read every wake; budgets force the agent to decide what mattered |
| **Capability requests** | The agent asks for hardware/software/permission with the *question it can't answer*, a spec, and a machine-checkable **arrival check** | The harness, not the human, watches for arrival on every wake |
| **Adapters** | `parse(raw) -> observations`, written by the model from a probe, validated in a sandbox, promoted out of quarantine after clean runs | New senses without a code change here |

Transports (USB, BLE, mDNS, MQTT, simulated) sit underneath and only know how to *find* things
and *read raw bytes*. Meaning is the adapter's job. That separation is what lets the agent attach
code it wrote itself to an endpoint the transport merely noticed.

## The loop

```
          ┌─────────────────────────────────────────────────────────────┐
          │  wake fires (its intent is the first thing the agent reads) │
          └──────────────────────────┬──────────────────────────────────┘
                                     ▼
   discover endpoints on every available transport
                                     ▼
   run every APPROVED request's arrival_check against them ──► "X has arrived" ─┐
                                                                                │
   sample every sensor (built-in + agent-written adapters) → observations       │
                                     ▼                                          │
   compose: memory tiers · intent · arrivals · samples · status ◄───────────────┘
                                     ▼
   agent runs with tools until done or per-wake $ cap ───► observe / discover / probe
                                     │                      write_adapter / request_capability
                                     ▼                      schedule_wake / remember
   save closing note verbatim · enforce budgets (truncate verbatim, fold episodic)
   guarantee a pending wake · account spend from response.usage
```

The agent's tools are deliberately few and general. There is no `read_temperature`. There is
`observe`, which reads any kind, and `write_adapter`, which makes new kinds exist.

## What a session looks like

Illustrative, from the simulated world (real output varies; the model writes its own notes):

```
$ sensorium wake
wake (manual): completed
  7 model turn(s), 31k in / 2.1k out tokens, ~$0.21, 48s
  recorded 3 observation(s)
  note: First wake. Two endpoints reachable: a BLE environmental sensor with a clean GATT
        table, and an mDNS service with terse JSON. I wrote an adapter for the BLE sensor
        (quarantined; three kinds). Filed one request: an RTL-SDR, because nothing I can
        currently reach tells me anything about the world outside this room. Next wake in 6h
        to see whether the readings have a daily rhythm.

$ sensorium requests list
[open] 3f9a1c2b7e  RTL-SDR dongle (USB)  (hardware, filed 0h ago)
  question:  What moves within VHF range of this device, and on what schedule?
  rationale: AIS and ADS-B are unencrypted and carry the transmitter's own GPS fix, so I can
             map traffic without knowing where I am. ~$40 one-time.
  spec:      {"device":"RTL-SDR Blog V4","interface":"usb","est_cost_usd":40}
  arrival:   {"transport":"usb","match":{"vid":"0bda","pid":"2838"}}

$ sensorium requests approve 3f9a1c2b7e --note "ordered"
$ sensorium --sim-elapsed 600 wake        # simulated dongle is now on the bus
wake 8c1d…: completed
  arrivals: RTL-SDR dongle (USB)
  note: It's here. The harness saw it before I did — 0bda:2838 on the bus. It's an IQ device,
        not something I can parse, so I've asked for rtl_ais to be run as a process and
        scheduled a nightly wake to look for AIS sentences in the topic it will publish to.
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

**CapabilityRequest** — `title`, `question`, `rationale`, `kind ∈ {hardware, software, network,
permission, credential}`, `spec`, `arrival_check`, `status ∈ {open, approved, denied, fulfilled,
withdrawn}`. Arrival checks come in two shapes:

```json
{"transport": "usb", "match": {"vid": "0bda", "pid": "2838"}}
{"import": "bleak"}
```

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
the agent can file a `software` request about, with `{"import": "bleak"}` as its arrival check.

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
pytest                               # 42 tests, no credentials: store, wakes, memory, sandbox,
                                     #   requests, simulated transport, adapter quarantine,
                                     #   and the wake loop against a fake model
python evals/run_evals.py            # 13 adversarial adapter sources must be rejected,
                                     #   2 benign ones must run
python evals/run_evals.py --online   # model writes adapters for both simulated endpoints;
                                     #   must pass validation and emit the expected kinds
```

## Layout

```
src/sensorium/
  observations.py       Observation + ObservationStore (append-only, SQLite)
  clock.py              Wake + WakeTable
  memory/               tiers with budgets; model-driven folding
  transports/           protocol + simulated, usb, ble, mdns, mqtt
  sensors/              Sensor protocol, PhysiologySensor, AdapterSensor (quarantine)
  acquisition/          RequestLedger + arrival checks; sandbox; driver synthesis
  agent/                frozen system prompt, tools, the wake loop
  safety.py             spend ledger, actuation policy
  cli.py                operator commands
evals/                  offline sandbox corpus; online synthesis eval
docs/                   architecture, capability acquisition, safety model, Thor deployment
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
5. **Retrieval over observations** — embeddings for `acoustic.*` kinds, so an array-mic
   adapter can cluster what it hears and ask the model to name the clusters.

## License

MIT. Lineage: the design brief is a paraphrase of one agent's experience as reported in the
LessWrong post above; the "Heartwood" harness described there is that author's own, and this
is an independent implementation of the ideas, not a port.
