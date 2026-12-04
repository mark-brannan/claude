---
name: shift
description: Spend a chosen slice of the weekly plan capacity doing useful work — every backlog in parallel (Claude's cards, Ready issues, unfinished PRs, across repos), one grind per repo, until the budget is spent — then hand over every PR the shift opened or fixed, sorted for triage. Use on "/shift 15%", "/shift $300", "/shift drain", any time in the week. Not for one repo's queue with judgment (/orchestrate) or PR triage alone (/prt).
disable-model-invocation: true
---

# Shift

The order is "spend X doing useful work." The budget is the stop; a count
of PRs is not (the user, 2026-12-03: "it should stop at the budget
regardless"). Review is a separate, later step the user paces: the shift
ends by handing over one complete PR list, sorted so some merge unread,
some get a glance, and the riskiest get an agent's review.

## 1. The order

```
/shift <budget> [--pr-cap N] [--until <time>] [--dry-run]
```

| budget | means |
|---|---|
| `15%` | that share of the weekly meter, in dollars at this week's measured ratio |
| `$300` | dollars, as given |
| `drain` | everything left before the reset, less the reserve in `limits.shift.drain_reserve_pct` |

- `--pr-cap N` passes through to every grind: a repo pauses while N or more
  of its PRs await the user's look.
- `--until <time>`: no item starts after it; running workers finish.
- `--dry-run`: print the plan, spend nothing.

The invocation is the order: print the plan and start in the same turn,
no yes turn. The stops are the budget, every queue empty, the order's
flags, and whatever config.json's `limits.grind` turns on; every stop but
the budget ships off there.

## 2. Budget in dollars

Read the meter with the desktop app's `mcp__ccd_session_mgmt__get_usage`
(load it through ToolSearch): the `Weekly · all models` window's
`percentUsed` and `resetsAt`. The last reset is `resetsAt` less seven days.

The ratio is measured each time, from this week's numbers:

```sh
~/.claude/bin/spend --since <last reset> --tz UTC --json | jq '[.day[].cost] | add'
```

divided by `percentUsed`. On 2026-12-03 that was $535.59 at 25%, $21.42 per
1%. Say in the plan that the ratio is measured, and from what. Below
`limits.shift.ratio_min_pct` used the ratio is noise: use the last one a shift log recorded and say so.

Where the meter is unavailable (the CLI, or a status other than `ok`), a
percent or `drain` cannot be converted: say so in one line and take
dollars only.

## 3. Gather every backlog

The repo set is every repo a `## Claude's` card names (`worklist --json`
from any checkout; the board is global, `.buckets.claudes[].repo`) plus
every GitHub checkout under `$GRIND_CHECKOUTS` (default `$HOME`), where
Ready issues and unfinished PRs live. A repo with no local checkout cannot
be worked; the plan lists it as dropped.

Each repo's queue is grind's own: `grind --repo <r> --dry-run`, run in
parallel (the claude repo's 243 items took 1m47s, measured). Its item lines
give the kinds, each item's model and effort, and its soft cap. Plan and
run then read one queue.

**Estimate** an item at the mean cost of grind's past items for its model
(the session files under `~/.local/state/grind/`; on 2026-12-03, sonnet
$2.10 over 16 items, measured), else half its soft cap (pencil). Say which.

**Split** the budget across repos in proportion to each repo's estimate,
never more than the estimate; what that leaves over is the pool (§4).

**Runner.** grind, unless judgment matters: a repo whose queue has a
cluster (two or more items naming the same file) or an epic whose
sub-issues run in order goes to /orchestrate instead, as a fork sub-agent
that reads `skills/orchestrate/SKILL.md` and works under its share as the
budget cap. The plan names the cluster.

**Load.** How many grinds run at once is this box's answer, read each
time one would start: `~/.claude/bin/dispatch-room` exits 0 while
available memory is over `limits.dispatch.mem_available_floor_gb` and the
1-minute load per core is under `limits.dispatch.load_per_core_ceiling`.
No room: the next grind waits for one to end, then asks again. The plan
prints its line.

The plan, printed before anything starts:

```
/shift 15%   weekly meter 25% used, resets Tue 08 Dec 14:00 UTC (4d 11h)
ratio $21.42 per 1%, measured: $535.59 spent since Tue 01 Dec 14:00 UTC / 25%
budget 15% = $321   stops: budget, every queue empty   (no --pr-cap, no --until)
room: 4.0 GB available (floor 2.0), load 0.12 per core of 16 (ceiling 0.75)
estimate: sonnet $2.10/item measured (16 items); opus at half its soft cap, pencil

| repo                    | kinds                    | items | model/effort                  | est $ | share $ | runner      |
|-------------------------|--------------------------|------:|-------------------------------|------:|--------:|-------------|
| mark-brannan/claude     | 238 card, 4 pr, 1 issue  |   243 | 180 sonnet/med, 63 opus/high  |   731 |     135 | grind       |
| mark-brannan/portolani  | 112 card, 8 issue        |   120 | 101 sonnet/med, 19 opus/high  |   310 |      57 | grind       |
| mark-brannan/workshop   | 90 card, 6 pr            |    96 | 88 sonnet/med, 8 opus/med     |   240 |      44 | grind       |
| mark-brannan/searoom    | 55 card, 6 issue         |    61 | 52 sonnet/med, 9 opus/high    |   190 |      35 | grind       |
| mark-brannan/symphony   | 40 card, 12 issue        |    52 | 44 sonnet/med, 8 opus/high    |   150 |      28 | orchestrate |
| mark-brannan/languette  | 37 card, 3 pr            |    40 | 40 sonnet/med                 |   120 |      22 | grind       |
| total                   |                          |   612 |                               | 1,741 |     321 |             |

symphony: 3 issues edit diagrams/electrical/dc.drawio, run in series
dropped: mark-brannan/xylarium (no local checkout)
starting 5 grinds and 1 orchestrator now
```

Write the plan to the state repo first, `log/YYYY-MM-DD-shift.md` (the
ratio, the shares, each grind's session id), and append each end and
rebalance as it happens: compaction will come, and the log is what
survives it.

## 4. Run

Each grind repo gets one background Bash call, started while
`dispatch-room` says room (grind locks per repo, so two never work one):

```sh
~/.claude/bin/grind --repo <r> --session-budget <share> [--pr-cap N] [--until <time>]
```

Each end arrives as a notification; never poll. On each, read the
session file's `.ended.reason`:

| ended | then |
|---|---|
| `queue-exhausted` under its share | what is left of the share goes to the pool |
| `pause-budget` with queue left | while the pool holds, resume it with a bigger budget: `--session-budget <old + slice>`, slice by estimate left |
| `pause-band`, `pause-until` | that repo is done for this shift |
| `error`, `signal` | one `--resume`; a second failure is a row in the report, not a retry |

The shift is over when the budget is spent (shares plus pool), `--until`
has passed, or every queue is empty. Each grind's budget is soft: it stops
dispatching at its share and lets its last item finish, so the shift can
end over by up to one item's hard cap per repo in flight. The `drain`
reserve absorbs that; say the overshoot in the report. A grind waiting
for room when the budget is spent never starts.

## 5. Hand over

Where a repo's work was issues, run `~/.claude/bin/shift-report --repo <r>
--issues <n,n,...> --since <shift start>` for its file in the state repo.

Then one list, complete, never a delta: every PR the shift opened or fixed,
from each repo's PRs created since the shift began plus the pr items in
each grind's session file. Sorted for triage:

- **merge unread**: docs, lint, test-only, or a small diff; checks green.
- **glance**: the diff fits one screen; checks green.
- **agent review**: about one in three, the riskiest, each with its
  reason: a governing document (standing orders, rules, docs, an ADR), a
  hook or setting every session runs, a wide diff, red checks, or a worker
  report naming something undone or a decision for a human.

Merging is the user's; offer `/critical-review` on the agent-review rows.

```
shift 2026-12-03 18:10 to 2026-12-04 02:40 UTC   spent $327.80 of $321 (over by one item's cap in flight)
ended: budget   7 PRs opened or fixed: 3 merge unread, 2 glance, 2 agent review

merge unread
| PR                  | what                                       | diff     | checks |
|---------------------|--------------------------------------------|----------|--------|
| claude#530          | RUNBOOK: worklist flags                    | +6 -2    | green  |
| portolani#88        | test: cover the empty-tide case            | +41 -0   | green  |
| languette#61        | lint: shellcheck SC2086 in scan            | +3 -3    | green  |

glance
| PR                  | what                                       | diff     | checks |
|---------------------|--------------------------------------------|----------|--------|
| workshop#212        | shop ledger: grams per job in the summary  | +38 -9   | green  |
| searoom#145         | fix: berth list sorts by arrival           | +22 -14  | green  |

agent review   (/critical-review on these?)
| PR                  | what                                       | diff     | why                                  |
|---------------------|--------------------------------------------|----------|--------------------------------------|
| claude#541          | spend-gate reads the new price table       | +88 -31  | a hook every session runs            |
| symphony#212        | DC overview: split the house bank circuit  | +240 -96 | wide diff; worker left the fuse rating open |
```

End with what remains, in one line.
