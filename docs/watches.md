# Standing watches

The central primitive, and the one this harness got wrong the first time.

## The mistake worth describing

The first version of this code had a thing called an **arrival check**: a field on a capability
request describing how the harness would know the requested hardware had shown up. It worked. It
was also the wrong altitude, and the error is instructive enough to leave documented.

The agent that inspired this design was not using a feature called "arrival check". It asked for
a dongle, and then it *independently decided* to look at the USB bus every evening, and kept
deciding that for two weeks. The checking was the agent's own behavior, not a property of the
asking. By attaching the check to the request, the harness had hard-coded one anecdote: it could
answer "has the thing I asked for appeared?" and nothing else.

Which left out most of what an embodied agent actually needs to notice:

| The agent wants to know | Expressible as an arrival check? |
|---|---|
| The dongle I asked for is on the bus | yes |
| A sensor I rely on has gone quiet — dead battery, out of range, crashed process | **no** |
| I finally have enough AIS fixes to look for a schedule | **no** |
| The temperature crossed the line I care about | **no** |
| That vessel I named came back | **no** |
| I can now perceive a kind of thing I couldn't before | **no** |
| Something I depend on is no longer reachable | **no** |

Only the first row is an arrival. So the mechanism moved up a level, and arrival became one
predicate among eight.

## What a watch is

A row in the `watches` table with four meaningful parts:

- **predicate** — a declarative condition over anything the agent can perceive
- **note** — why it is watching, *in its own words*
- **mode** — `once` (retires on firing) or `recurring` (with a cooldown)
- **request_id** — optional; firing fulfills that capability request

The harness evaluates every active watch on each wake, after sampling and before calling the
model, and hands back the fired ones with their evidence *and the agent's own note*. That last
detail matters more than it looks: a context with no memory of forming the intention reads the
sentence its predecessor wrote about why this mattered. It's the same principle as a wake's
`intent` — the reason travels with the trigger, because nothing else carries it.

Watches cost nothing per wake. They are evaluated in SQLite and Python, with no model call. The
system prompt tells the agent to prefer a watch over a wake whose only purpose is to go and check
whether something happened yet — the wake costs tokens, the watch doesn't.

## Predicates

| Type | Fires when | Key fields |
|---|---|---|
| `endpoint_present` | an endpoint matching `match` is discovered | `transport`, `match` |
| `endpoint_absent` | no endpoint matches `match` any more | `transport`, `match` |
| `kind_exists` | any observation kind under `kind_prefix` exists | `kind_prefix` |
| `count_reaches` | ≥ `n` observations accumulated under `kind_prefix` | `kind_prefix`, `n` |
| `threshold` | latest `kind` value at `field` satisfies `op value` | `kind`, `field`, `op`, `value`, `entity?` |
| `silence` | newest observation under `kind_prefix` is older than `secs` | `kind_prefix`, `secs`, `entity?` |
| `entity_seen` | `entity` has any observation (optionally after `since_ts`) | `entity`, `kind_prefix?` |
| `module_importable` | the named Python module can be imported | `module` |

`field` takes a dotted path into the observation's `value` object, so
`{"kind": "self.thermal_c", "field": "soc.cpu", "op": ">", "value": 70}` works on a nested
reading. `op` is one of `> >= < <= == !=`.

Every predicate is validated on registration, not on firing — a malformed watch is rejected while
the agent is still there to fix it. If one somehow becomes malformed later (a hand-edited
database), evaluation records `last_error` on the row and the wake continues; a broken watch
never takes down a wake.

Two deliberate refusals:

- **`silence` does not fire when nothing was ever heard.** Never having had a sense is not the
  same as losing one. The first is `kind_exists`, the second is `silence`, and conflating them
  would make "my sensor died" indistinguishable from "I never had that sensor."
- **`recurring` requires a cooldown ≥ 60 s.** Without one, a threshold watch fires on every wake
  forever and becomes noise the agent learns to ignore.

## How this reads in a wake

```
# WATCHES THAT FIRED

WATCH 7b31c0d4e2 FIRED (endpoint_present)
You registered this watch because: I asked for an SDR on the 14th and I want to know the
moment it's on the bus, because nothing I can currently reach tells me anything about the
water.
Evidence: {"endpoint": "usb:0bda:2838", "descriptor": {"vid": "0bda", "pid": "2838",
"product": "RTL2838UHIDIR", "manufacturer": "Realtek", "bus": 1, "device": 7}}
This fulfils your request 3f9a1c2b7e (RTL-SDR dongle (USB)).

WATCH 91a7f0c558 FIRED (silence)
You registered this watch because: If env readings stop I want to know; it means the sensor
or its battery died, and I should stop treating the last reading as current.
Evidence: {"kind_prefix": "env.", "quiet_for_secs": 203400, "threshold_secs": 172800,
"last_seen_ts": 1766091840.2}
```

## Watches vs. wakes vs. requests

Three mechanisms that all involve "later", kept separate on purpose:

- A **wake** is *when to think*. It carries an intent and costs tokens when it fires.
- A **watch** is *what to notice*. It carries a reason and costs nothing until it fires.
- A **request** is *what to ask someone for*. It carries a question and a spec, and has no
  checking logic at all.

The dongle story uses all three, and the earlier design collapsed the second into the third. The
agent files a request, registers a watch pointing at the request, and schedules wakes for its own
reasons. When the watch fires, the request is fulfilled and the agent hears about it on its next
wake — which it did not have to schedule for that purpose.

Note what is *not* automatic: the harness does not register a watch for you when you file a
request. If the agent files a request and never watches for it, nothing notices, and the episodic
record shows the agent didn't think to look. That's correct. Making it automatic would put the
intention back in the harness, which is exactly the error this document is about.
