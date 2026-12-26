# Distributed grind: the spec

The rules of [distributed grind](distributed-grind.md), one row each, and in the
last column the mechanism that enforces each. The rows lead the code: a
disagreement between a row and the code is the code's bug, not the row's. Each
section cites the decisions line its rows rest on.

A name in italics is the work item that builds the mechanism; until it lands,
that row is unenforced.

| Work item | Builds |
| -- | -- |
| *liveness on macOS* | a process test that answers unknown, never dead, where it cannot tell |
| *lease on origin* | `scoping-lock`'s atomic push and lease as a shared library, keyed by any state-repo path |
| *liveness from the lease* | every holder-is-dead check reads the lease on origin |
| *batch spend* | the bands read the batch's own dollars |
| *what waits for the user* | the survey and the worker read a card and a decision against the six reasons a finished PR waits |
| *plans built ahead* | a survey that runs before any order and keeps its plans |
| *recheck at take* | a child taken compares what it was graded against with now |
| *two-machine trial* | a 1% run on two machines from one queue, against the design's "Why" table |

## 1. What a budget spends

[Decisions](decisions.md), 2026-12-17: "a grind budget is measured by the
batch's own meter".

| Rule | Code |
| -- | -- |
| A budget is measured by the batch's own meter, its own sessions' dollars; other work runs beside it | `grind-watch spend` (*batch spend*) |
| The batch's meter counts survey, filing, drivers, workers and CI review | `grind-watch spend` (*batch spend*) |
| `/grind N%` spends N% of the week's dollars, at the week's measured ratio | the grind skill's ratio |
| Taper, target, wrap up and hard stop are set on the batch's dollars, never on the account meter | the grind skill's bands (*batch spend*) |
| `pace` and `drain` read the account meter once, at the order, only to size the budget | the grind skill (*batch spend*) |
| Spare is the even spend (`pace`) or what is left (`drain`), less the reserve and the others' projected spend | the grind skill (*batch spend*) |
| While the batch runs, the account meter is a guard only: `100 - drain_reserve_pct` stops it | the grind skill's hard stop |

## 2. A pre-built plan

[Decisions](decisions.md), 2026-12-17: "grind plans are built ahead of time and
kept in a shared queue", and 2026-12-26: "a grind order has one budget over
every machine that works it".

| Rule | Code |
| -- | -- |
| A plan is built ahead of any order and kept: the grade, the cut, the filed parent and children | the grind survey (*plans built ahead*) |
| Each child carries its brief, model, effort and `After:` order | `work-item create --model --effort`; the brief's `After:` line |
| Each child records what it was graded against: a file's commit, or an issue's or PR's `updatedAt` | a fact on the child (*plans built ahead*) |
| A child taken checks its source; if that has moved, it goes back to the survey instead of running | the take (*recheck at take*) |
| A child whose branch already carries a holder's pushes is resumed, not checked again | the take (*recheck at take*) |
| A plan carries no budget: its order has one over every machine, and sets the plan's share on admitting it | `grind-watch batch`; the grind skill's order (*plans built ahead*) |

## 3. The shared queue

Same 2026-12-17 decisions line as §2.

| Rule | Code |
| -- | -- |
| The queue lives in the state repo on origin, beside the cards | `work-item create`; the Stop hook's push |
| The unit taken is one child, not a plan, so several machines work one plan together | `work-item claim` as a lease (*lease on origin*) |
| Take is one push built on origin's tip; a push that loses the race is refused | the shared lease, from `scoping-lock` (*lease on origin*) |
| A claim is a lease the holder renews on origin; one not renewed in time lapses, and the lapse is the release | the shared lease (*lease on origin*) |
| A stale claim goes to the next machine to want it; the branch and PR stay, and the new holder resumes them | the shared lease's take-over (*lease on origin*) |

## 4. What waits for the user

[Decisions](decisions.md), 2026-12-22: "a card an agent wrote runs in a grind
like any other".

| Rule | Code |
| -- | -- |
| A card an agent wrote runs like any other; who wrote it holds nothing | the grind survey's grade (*what waits for the user*) |
| The survey reads each card, and a worker each decision it meets, against the six reasons a finished PR waits | the survey's grade and the worker's exits (*what waits for the user*) |
| An unknown the agent can settle by looking is settled first | the survey and the worker (*what waits for the user*) |
| A held decision stops its own child; the batch runs on | the driver's walk (*what waits for the user*) |

## 5. Liveness across machines

[Decisions](decisions.md), 2026-12-17: "liveness across machines is read from
the lease on origin".

| Rule | Code |
| -- | -- |
| Liveness is read from origin alone: the lease and its renewals | the shared lease (*liveness from the lease*) |
| No machine reads another's session as DEAD from its own list; one it does not know is not dead | `lib/sidlive.py` (*liveness on macOS*); its callers (*liveness from the lease*) |
| A successor starts only once the lease has lapsed on origin, by the same atomic push | `driver-start` (*liveness from the lease*) |
| Two drivers on one plan from two machines is normal; two holding one child cannot happen | the per-child lease (*lease on origin*) |
| A holder renews the lease before each push to the child's branch, rebuilt on origin's tip as a take is | the shared lease, at the worker's push (*lease on origin*) |
| A renewal that finds the lease held by another stops the child; nothing is pushed | the worker's push (*lease on origin*) |

Open, and the user's: machine identifiers in the queue or the lease.
