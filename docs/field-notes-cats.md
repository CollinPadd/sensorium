# Field notes: sensorium pointed at two cats

Written 2026-12-24, on the first evening. These are notes from a small home project that uses parts
of sensorium to follow two cats and a dog, on an old laptop with a USB camera and an action camera.
It does not translate cats, and nothing here is a result yet.

## What is used, and what is not

| Part of sensorium | Used for |
|---|---|
| **Observations** | One row per animal seen (what, which bed, how sure), and one row for each finished look, so "nobody there" is a fact and not a gap |
| **Watches** | Things to notice between sessions, tested after every camera check |
| **Memory** | What is known about the animals, and what happened lately, for whichever Claude session comes next |

The wake loop, capability requests, adapters and sandbox are not used. The senses were wired up by
hand, by a person and Claude Code together, so this says nothing about an agent growing its own.
A once-a-day scheduled Claude call writes a short evening note, with a daily spending cap.

## What the first evening taught

- **Record the empty looks.** Without a row for each finished look, "the cat left" and "the camera
  stopped" are the same silence.
- **A fixed camera knows things the detector doesn't.** In dim light the detector called a cat a dog.
  A dog does not climb the cat tower, so anything animal-shaped in that zone is counted as a cat.
  The cost: the rule is only true while the camera stays where it is.
- **A place is not an identity.** Each cat has a usual bed, but they swap and share. The log says
  "cat in the grey bed", not which cat.
- **Self-improvement needs a referee.** The system may tune one number per zone, its detection
  threshold. It learns only from what the owner says was there, never from its own guesses, needs 20
  confirmed looks over 3 days, and keeps a change only if it makes at least two fewer mistakes on
  days it was not tuned on. It has not had enough answers to change anything yet.
- **When in doubt about a person, keep no picture.** The level for "might be a person" is set lower
  than the level for counting one.

## The open question: does being spoken to matter to a cat?

A small speaker now sits near the tower. The first attempts were not controlled: a computer voice said
hello, and one cat knocked something off the wall. That is an anecdote.

So greetings became trials:

1. An **arrival** is a cat on the tower after two checks in a row (5 minutes apart) without one.
2. A coin flip decides between a short spoken greeting and **silence**.
3. The next three checks record whether a cat is still there.

The silent arrivals are the point. Without them, "I said hello and he stayed" can't be told apart from
"he was going to stay anyway". Greetings are quiet, at most six a day, at least an hour apart, and
never at night. No conclusion will be drawn from fewer than 20 arrivals of each kind.

What it can't show, even then:

- which cat it was, or whether it was the same cat at each check;
- why a cat stayed or left; staying is not the same as liking it;
- whether the words matter, or only that there was a sound;
- anything about cats in general, from two of them in one home.

Two easy ways for people to spoil it: speaking to the cats by hand during a trial, and reading the
results early and stopping when they look good.
