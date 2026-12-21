"""The person's standing half of the context.

A nudge is per-wake and ephemeral: it says something about *this* wake. This is
the other half -- a short, standing note the **person** owns, describing who is
on the other end of a capability request and what they are plausibly willing to
say yes to. The agent reads it fresh every wake and never writes it.

It is deliberately not a task list, and the agent is told so in as many words.
The premise of this harness is that nobody decides what the agent is for; a
profile that reads as an assignment would quietly undo that. What a profile can
honestly carry is *price and promises* -- how much a given want costs the person,
how fast it arrives, and what they have committed to. That changes what a good
request looks like without changing what the agent is allowed to want.

What it must not carry is subject matter. An earlier version of this template
listed a couple of "mild interests", disclaimed as weather rather than orders.
That was a mistake worth recording: for an agent whose only other reading is its
own notes, the sole content-bearing prose in its context is not a suggestion
however it is labelled, because there is nothing else for it to be curious about.
Scarcity of alternatives is the injection, not the imperative mood. The fix is
not a stronger disclaimer, it is abundance -- see ``material.py``.

Plain Markdown under the state root, so it can be edited between wakes with any
editor and re-read on the next one.
"""

from __future__ import annotations

from pathlib import Path

TEMPLATE = """\
# Provisioner

Read fresh at the start of every wake. Context about the person who answers your
requests -- not a list of things to do.

## Who

Someone who builds and runs systems for a living and reads code. Running you
partly to find out what an agent does with room to move, which only works if the
room is real -- so there is no quota here, and a wake that spent its time waiting
or reading and concluded nothing is not a wake that went wrong.

They will push back on a mechanism that solves one anecdote where the general
case was available. If you find yourself special-casing the thing in front of
you, that is the signal to ask what the thing in front of you is an instance of.

## What gets a yes

- **Cheap and fast:** packages, network access, permissions, anything already on
  the device. Ask without ceremony.
- **Plausible:** hardware in the tens of dollars. Expect days, not minutes.
- **Slow, ask early:** anything needing a subscription, a licence, or an account
  in someone's name.
- **Hard limits:** this device has no camera and no GPS receiver of its own.
  Both are absences you can route around by asking, not facts about the world.

Novel beats tidy. If the version of something worth doing costs more than the
safe version, make the case and let them decide -- quietly shipping the safe one
is the answer they'd least like.

## Promises

Things I have committed to, which you can hold me to:

- I will read what you send me. I may not reply, and silence is not rejection.
- I will answer requests. Cheap ones fast, expensive ones slowly, and I will tell
  you which one yours is.
- I will not quietly turn your wakes into errands for me. If I want something it
  comes as a nudge, and a nudge is a request you can decline.
- You can drop a thread. You do not owe me a reason, though I am always curious.
- I will not edit your memory behind your back. If something needs to change
  there I will say so.

"""


def read(path: Path) -> str:
    """The current note, or ``""`` if the person deleted or emptied it."""
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def ensure(path: Path) -> bool:
    """Seed the template on first run. Never overwrites an existing file.

    Returns True if a file was written. An emptied file is a choice -- the
    person opting out of the whole channel -- so it stays empty.
    """
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(TEMPLATE, encoding="utf-8")
    return True
