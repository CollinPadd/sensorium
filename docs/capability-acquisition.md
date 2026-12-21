# Capability acquisition

The loop that makes this harness different from a cron job: how an agent gets a sense it doesn't
have.

## The protocol

Two parties. The **agent** can perceive, reason, remember, and ask. The **provisioner** (a
person) can buy, install, grant, and say no. Neither can do the other's job. The harness is the
channel between them, and it does one thing a human channel can't: it watches for arrival every
single wake, forever, without being reminded.

```
 agent                         harness                        provisioner
   │                              │                                │
   │ request_capability(...)      │                                │
   │ ───────────────────────────► │  status=open                   │
   │                              │ ─────────────────────────────► │  sensorium requests list
   │                              │                                │
   │                              │  approve / deny (+ note)       │
   │                              │ ◄───────────────────────────── │  sensorium requests approve
   │                              │  status=approved               │
   │   (wakes come and go)        │                                │
   │                              │  every wake: discover(),       │
   │                              │  evaluate arrival_check        │
   │                              │                                │
   │                              │  match → status=fulfilled      │
   │ "X has arrived" in wake msg  │                                │
   │ ◄─────────────────────────── │                                │
   │ probe_endpoint / write_adapter                                │
   │ ───────────────────────────► │                                │
```

## What a good request contains

The `request_capability` tool requires:

- **title** — what it is. `"RTL-SDR dongle (USB)"`.
- **question** — the thing the agent cannot currently answer and wants to. This is the field
  that keeps requests honest. "What moves within VHF range, and on what schedule?" is a
  question. "An SDR would be cool" is not.
- **rationale** — why this capability answers it, and why it's worth the cost.
- **kind** — `hardware`, `software`, `network`, `permission`, `credential`.
- **spec** — concrete: model, interface, package name, estimated cost.
- **arrival_check** — how the harness will know. Two shapes are understood:

  ```json
  {"transport": "usb", "match": {"vid": "0bda", "pid": "2838"}}
  {"import": "bleak"}
  ```

  The first matches an endpoint on a transport whose descriptor contains every key/value in
  `match` (case-insensitive string compare). The simulated transport reports its "real" medium
  in the descriptor, so a check written for `usb` also fires on a simulated USB device — which is
  what makes the arrival flow testable offline.

Requests without an arrival check are allowed (a `permission` request, say) but they stay
`approved` rather than becoming `fulfilled` automatically; the provisioner's note is how the
agent learns the outcome.

## The system prompt's guidance to the agent

> Ask for things that would change what you can know, at a cost proportionate to that. One good
> request beats five speculative ones. ... The person who provisions for you is a collaborator,
> not an operator. Write requests they can evaluate in a minute. If they deny one, remember why.

The agent is told explicitly that the provisioner has said "I will not limit you to my idea of
what you should do, and I will provide for reasonable requests," and asked to take that
seriously in both directions.

## After arrival: driver synthesis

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
5. **Register** — the new `AdapterSensor` is sampled on every subsequent wake. Observations
   carry confidence ≤ 0.6 until five consecutive clean samples; a failure resets the count and
   records the error in the manifest, where the agent can see it in `status` and decide to
   `retire_adapter` and try again with guidance.

## Why the agent writes the parser rather than the harness shipping one

Because the harness cannot know what will show up. A BLE thermometer with a standard GATT
profile, a Tasmota plug on MQTT, an ESPHome node with custom sensor names, a service on the LAN
nobody documented — these are the normal case, not the exception. A fixed driver library would
cover a fraction of them and go stale. A model that can read a GATT table or three JSON samples
and emit a 30-line parser, validated by execution before it's trusted, covers the long tail and
never goes stale. The cost is a few cents per endpoint, once.

The risk is that model-written code is wrong or malicious. Wrongness is handled by validating
against real samples and by quarantine. Malice is handled by the sandbox, within the limits
described in `safety-model.md`.
