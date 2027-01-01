# Service levels: how fast, reliable and honest this layer stays

The hooks and tools here run inside every session, so their faults are paid for
in a person's waiting time and attention. This spec says what good enough means
for each, so a slow slide is noticed as a miss and not felt as a mood.

It covers this layer, and the wait languette's guards add to each tool call.
What each number means and how it is counted is in the
[metrics dashboard spec](metrics-dashboard-spec.md); this document only says
which numbers have a target.

A line here is one of three kinds:

| Kind | Says | Example |
| -- | -- | -- |
| Service level objective (SLO) | how often a measure must be good enough, over a window | 95% of session starts brief in under 5 s, over 7 days |
| Invariant | what is always true; one exception is a fault | every run that can spend money records its cost |
| Watched measure | no target; a real change in it is shown | friction per 100 prompts |

Every set point is a first guess, to be revisited once it has been lived with.

## Speed

Measured in real sessions over the last 7 days, on a machine doing its usual
work. The stores these tools read grow every day, so a tool can slow down with
no change to its code, and a test on a pull request would not see it.

| Someone waits for | SLO |
| -- | -- |
| The brief at session start | 95% under 5 s |
| The save and checks at the end of a turn | 95% under 10 s |
| The hooks after one tool call | 95% under 1 s |
| languette's guards before one tool call | 95% under 0.5 s |
| A listing typed by hand, such as `worklist` | 95% under 3 s |

A time limit is not an SLO. When a limit cuts something off, that run is a miss,
however quickly it ended.

## Reliability

| Measure | SLO |
| -- | -- |
| Runs of a hook that end in an error or a time limit, swallowed ones included | under 1% of each hook's runs, over 7 days |

The share is per hook, so one that fails often is not hidden by one that runs
often.

## Attention

| Measure | SLO |
| -- | -- |
| Permission dialogs a person answers by hand | under 10 per 100 sessions, over 7 days |
| Noise: the share of alerts that led to nothing | set once it is measured |

Hours spent waiting at a dialog are watched, not targeted: most of that time may
be a person away from the desk.

### Guards: paired indicators

A guard is measured by two numbers that pull against each other, and meets its
SLO only when both are inside their limits. Tightening a guard to improve one
shows up in the other.

| Indicator | Counts |
| -- | -- |
| Missed | harm the guard exists to stop, that got through |
| Wrongly stopped | calls it denied or asked about that should have passed |

Both limits are set once wrongly stopped calls are counted, for each guard.

## Watched: friction and rebukes

These record what a person told the system. They have no target, because the
cheapest way to meet one is to hide trouble or to make it harder to complain.

- **Rate:** events per 100 typed prompts. Prompts are the chances for friction
  to happen; hours at the desk also count reading and thinking.
- **Smoothed average:** an exponentially weighted moving average of the daily
  rate, each new day weighing 0.2.
- **Band:** three standard errors either side of the rate over the 28 days
  before the last 7, widened for how much days really vary. This is a control
  chart: the top of the band is today's normal plus headroom.
- **A change is real when the smoothed average leaves the band,** in either
  direction. A fall is worth knowing too: things got better, or people stopped
  saying.

The band moves with the baseline, so a slow rise can carry it along. The chart
therefore also shows the rate of 12 weeks ago.

## Metrics

| Line | Kind |
| -- | -- |
| A daily measure is less than 26 hours old, 95% of the time | SLO |
| Missing data is shown as missing, never as zero | invariant |
| Every measure named in this spec is on the dashboard | invariant |

## Cost

| Line | Kind |
| -- | -- |
| Every program that can start a session, or call a model, leaves that run's cost on record | invariant |
| A run whose cost could not be read is recorded as unpriced, never as free | invariant |

What counts as on record, and the list of what runs, is in
[headless run costs](headless-run-costs.md).

## Security

An invariant enters here with the threat it answers: who, how, what they would
get, and why it is likely here. One without a threat is left out.

| Invariant | Threat |
| -- | -- |
| Hooks run only code that was merged to `main` | Anyone who gets a change into the live copy runs commands in every session, with its credentials and nobody watching |
| No credential is in a tracked file | This repo is public: bots collect keys from public commits, and history keeps what a later commit deletes |

## Open

- What a missed SLO sets off: a card, or a block on merging.
- Whether the save at the end of a turn holds people up. If they type past it,
  10 s is stricter than it needs to be.
- Whether every target must name the action its miss leads to.
- How an alert is known to have led to nothing, and a guard's stop to be wrong.
- Whether languette and dotfiles state their own service levels in this form.
