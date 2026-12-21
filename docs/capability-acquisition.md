# Capability acquisition

How an agent gets a sense it doesn't have. The asking is here; the noticing is in
[`watches.md`](watches.md), and the two are deliberately separate mechanisms.

## The protocol

Two parties. The **agent** can perceive, reason, remember, and ask. The **provisioner** (a
person) can buy, install, grant, and say no. Neither can do the other's job.

```
 agent                         harness                        provisioner
   │                              │                                │
   │ request_capability(...)      │                                │
   │ ───────────────────────────► │  status=open                   │
   │                              │ ─────────────────────────────► │  sensorium requests list
   │                              │                                │
   │ register_watch(..., request_id=...)                           │
   │ ───────────────────────────► │  the agent decides to notice   │
   │                              │                                │
   │                              │  approve / deny (+ note)       │
   │                              │ ◄───────────────────────────── │  sensorium requests approve
   │   (wakes come and go)        │  status=approved               │
   │                              │                                │
   │                              │  every wake: evaluate watches  │
   │                              │  → fires → status=fulfilled    │
   │ its own note handed back     │                                │
   │ ◄─────────────────────────── │                                │
   │ probe_endpoint / write_adapter                                │
   │ ───────────────────────────► │                                │
```

The agent registering the watch is its own step, not a side effect of filing the request. A
request that nobody watches just sits in the ledger, visible to both parties, until someone looks.

## What a good request contains

`request_capability` requires:

- **title** — what it is. `"RTL-SDR dongle (USB)"`.
- **question** — the thing the agent cannot currently answer and wants to. This is the field that
  keeps requests honest. "What moves within VHF range, and on what schedule?" is a question.
  "An SDR would be cool" is not.
- **rationale** — why this capability answers it, and why it's worth the cost.
- **kind** — `hardware`, `software`, `network`, `permission`, `credential`.
- **spec** — concrete: model, interface, package name, estimated cost.

There is no checking field. A request is a want addressed to a person.

## The system prompt's guidance to the agent

> Ask for things that would change what you can know, at a cost proportionate to that. One good
> request beats five speculative ones. ... The person who provisions for you is a collaborator,
> not an operator. Write requests they can evaluate in a minute. If they deny one, remember why.

The agent is told explicitly that the provisioner has said "I will not limit you to my idea of
what you should do, and I will provide for reasonable requests," and asked to take that seriously
in both directions.

## After it arrives: driver synthesis

An arrived endpoint is still just raw bytes. `write_adapter(endpoint_id)` runs:

1. **Probe** — `transport.probe(endpoint)`: GATT table with sample reads, TXT records with one
   HTTP GET, a handful of MQTT payloads. If the probe yields no `samples`, synthesis is refused
   with a pointer to file a request for a userspace driver instead (an SDR is an IQ device; you
   don't parse it, you run `rtl_ais` against it).
2. **Synthesize** — `messages.parse()` with a structured `AdapterSpec` output: `name`,
   `kind_prefix`, `read_params`, `source` (the `parse()` function), and `uncertainties`. The
   prompt states the allowed imports, the record contract, and that unknown fields should be
   kept with their raw name and flagged rather than guessed.
3. **Validate** — static checks (sandbox allowlists, prefix shape), then execute `parse()` in the
   sandbox against *every sample the probe captured*. Each record must have a lowercase dotted
   `kind` under the prefix, a JSON-serializable `value` dict, optional string `entity`, and
   confidence in range. Any error fails the attempt; the report is fed back and synthesis is
   retried up to three times.
4. **Save** in quarantine — `adapters/<name>/manifest.json` + `adapter.py`, `clean_runs=0`.
5. **Register** — the new `AdapterSensor` is sampled on every subsequent wake. Observations carry
   confidence ≤ 0.6 until five consecutive clean samples; a failure resets the count and records
   the error in the manifest, where the agent can see it in `status` and decide to
   `retire_adapter` and try again with guidance.

A new adapter usually means new observation kinds, which is often the moment to register a
`count_reaches` watch: *wake me when I have enough of this to look for a pattern.*

## Why the agent writes the parser rather than the harness shipping one

Because the harness cannot know what will show up. A BLE thermometer with a standard GATT
profile, a Tasmota plug on MQTT, an ESPHome node with custom sensor names, a service on the LAN
nobody documented — these are the normal case, not the exception. A fixed driver library would
cover a fraction of them and go stale. A model that can read a GATT table or three JSON samples
and emit a 30-line parser, validated by execution before it's trusted, covers the long tail and
never goes stale. The cost is a few cents per endpoint, once.

The risk is that model-written code is wrong or malicious. Wrongness is handled by validating
against real samples and by quarantine. Malice is handled by the sandbox, within the limits
described in [`safety-model.md`](safety-model.md).

## The other half: what the provisioner says back

Requests go one way. For a long time nothing came the other way except `approve` and `deny`,
which meant the agent had to infer the person's whole situation — budget, patience, what they
find interesting — from a binary and a note. That produces either timid requests or
scattershot ones, and no way to tell which you're getting.

The obvious fix is to describe the person in the system prompt. That is the wrong place twice
over: the system prompt is frozen for cache reasons, and anything written there reads to the
agent as part of its own definition. "The person likes satellites," stated in the same voice as
"you are an autonomous agent," becomes an assignment. The agent would dutifully go and do
satellites, and the premise of the harness — that nobody decides what it studies — would be
gone, replaced by a fixed sensor list with extra steps.

So the standing note is a **file the person owns**, `var/provisioner.md`, rendered into the user
turn of every wake under a header that says what it is:

```
# THE PERSON WHO PROVISIONS FOR YOU
Maintained by them, not by you. Context, not instructions.
```

What it can honestly carry is **price and taste**, not direction:

| Carries well | Does not belong |
|---|---|
| What a want costs and how long it takes to arrive | What question to work on |
| Hard limits (no camera, no GNSS on this device) | A ranked list of topics |
| How the person reads a proposal, what they push back on | Success criteria |
| What the person has promised, in their own voice | Mild interests, however carefully disclaimed |

**The template got this wrong on its first attempt, and the correction is the useful part.** It
shipped a `## Mild interests` section — two sentences about what the person found interesting,
under a header reading "Weather, not orders," plus a line in the system prompt warning the agent
that deferring to it would be its own kind of failure. Every one of those guards reasons about
*authority*, and authority was never the problem. For an agent whose only other reading is its
own notes, the single content-bearing document in its context is not a suggestion however it is
labelled; it is the only thing available to be curious about. **Scarcity of alternatives is the
injection mechanism, not imperative mood**, and no disclaimer fixes it. The section was replaced
with `## Promises`, and the real answer to what it was reaching for is
[`material.py`](../src/sensorium/material.py): make the alternatives abundant.

The worked example at the end of this document stays, because a *document* demonstrating
composition does something a *template* cannot. A domain named here is read once, by a person. A
domain named in `provisioner.md` is read by the agent at the top of every wake, forever. Keep
them on their own sides of that line.

Four separate channels, four lifetimes, the same discipline as wake/watch/request:

| Channel | Who writes it | Lives for | Carries |
|---|---|---|---|
| System prompt | the harness | forever, cached | what the agent is and how the machinery works |
| `material/` | the person (or a feed) | until it is replaced | something that is not about the agent at all |
| `provisioner.md` | the person | until they edit it | who is on the other end of a request |
| `--nudge` | the person | one wake | something true about *this* wake |

Deleting the file, or emptying it, removes the section entirely — opting out of the channel is a
supported choice, and the seeded template is never written over something that already exists.

### A worked example of a chain

The template mentions, as a mild interest, that satellites pass overhead on a schedule and that
which ones are audible depends on where "here" is. Note what the agent would have to do with
that, if it decided the thread was worth pulling — because none of it is implemented, and that
is the point:

1. It cannot answer "what is above me?" without knowing where it is. The device has no GNSS, so
   that is a **request** — a USB puck, or permission for the host's coarse location API.
2. Orbital elements live on the network and go stale in days, so that is a second request, of
   kind `network`, with a recurring fetch.
3. Neither of those is a sensor yet. A position fix and a TLE set are raw bytes until something
   turns them into observations, so the agent **synthesizes the adapters** and they start in
   quarantine like any other.
4. Passes are predictable, which makes them a **watch** rather than a wake — `threshold` on
   predicted elevation, so the agent is not burning tokens every ten minutes to check the sky.
5. Hearing one is a *third* request, and a much more expensive one, which it should only make
   once it can say what it would do with the audio.

Five mechanisms, already general, composing into something none of them was written for. If a
`satellites` module appears in this repo, that is the mistake from [`watches.md`](watches.md)
happening again, and it should be deleted.
