# Service levels: how fast, reliable and honest this layer stays

The hooks and tools here run inside every session, so people pay for their
faults in waiting and attention. This spec says what good enough means, so a
slow slide shows up as a miss. It covers this layer, and the wait languette's
guards add to a tool call.

A **service level objective (SLO)** is how often a measure must be good enough,
over the last 7 days of real use. An **invariant** is always true; one exception
is a fault. A **watched** measure has no target. Every set point is a first
guess, except the end of a turn: about twice what September 2026 held.

## Speed

| Someone waits for | Counted as | SLO |
| -- | -- | -- |
| The brief at session start | each start: the brief hook's run | 95% under 5 s |
| The end of a turn | each turn: the longest of its Stop hooks | 95% under 5 s, 99% under 10 s |
| The hooks after a tool call | each call: the longest of its hooks | 95% under 1 s |
| languette before a tool call | each call: its one run | 95% under 0.5 s |
| A listing typed by hand | each run, start to exit | 95% under 3 s |

Hooks on one event run side by side, so the longest is the wait. A run cut off
by a time limit is a miss, however soon it ended. The stores these tools read
grow daily, so a pull request's tests can pass while real use slows down.

## Reliability and attention

| Measure | Counted as | SLO |
| -- | -- | -- |
| Hook failures | errors and time-outs, swallowed ones too, as a share of each hook's runs | under 1% |
| Permission dialogs | answered by hand, per 100 typed prompts | under 10 |
| Noise | alerts that led to nothing, as a share of alerts | not set: not yet counted |

**Guards have paired indicators:** harm that got through, and calls wrongly
stopped. A guard meets its SLO only when both are inside their limits, so
tightening one cannot pass by itself. The limits are not set: wrongly stopped
calls are not yet counted.

## Watched: friction and rebukes

These are what a person told the system. A target on them would reward hiding
trouble.

- **Rate:** events per 100 typed prompts, by day.
- **Chart:** an EWMA control chart, a smoothed average with limits around it.
  Each new day weighs 0.2. The centre is the rate over the 28 days before the
  last 7; the limits are three times that period's daily standard deviation,
  times √(0.2 / 1.8).
- **Signal:** the average leaves the limits, up or down. The rate of 12 weeks
  ago is drawn too, since a slow rise carries the limits with it.

## Invariants

| Always true | Because |
| -- | -- |
| Every program that starts a session or calls a model [records the run's cost](headless-run-costs.md), or that it is unknown | spend nobody sees is not controlled |
| Missing data shows as missing, never as zero | a broken measure would read as a good week |
| Hooks run only code merged to `main` | whoever changes the live copy runs commands in every session, with its credentials |
| No credential is in a tracked file | the repo is public, bots collect keys, and history keeps them |

A security line enters only with the threat it answers.

## On a miss

A miss opens one card for that measure, and a repeat adds to it. A queue can be
long enough to hide a card, so some misses are also shown louder, where a person
already looks.

## Open

- Which misses are louder. Proposed: a broken invariant, and any miss whose card
  has waited 7 days.
- What would make the end of a turn trustworthy, not only quick.
- Whether every target must name the action its miss leads to.
- How an alert is known to have led to nothing, and a guard's stop to be wrong.
