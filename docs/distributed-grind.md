# Distributed grind

Several machines grind in parallel off one shared queue of plans built ahead of
time. This is the design; `skills/grind/` is brought into line with it.

## Why

A `/grind 1%` test on 2026-12-17 (state repo `log/2026-12-17T01-15-grind.md`)
ran end to end on one machine and opened claude#639. It also showed what breaks
once there are two machines:

| seen | cause |
| -- | -- |
| the 1% budget reached its target before any child started | the bands read the account-wide weekly meter, which other sessions' spend moves |
| two machines could claim the same card | card claims sync only on the end-of-turn push |
| the plan lock was atomic, but it guarded nothing once work started | it is released before any work starts |
| a live driver was read as DEAD | liveness is read from this machine's own session list |
| the test ran a card an agent wrote from a thread where the user had rejected its reasoning | an id's makeup was taken for a choice a revert undoes; the survey never read what doing a card would cause |

## 1. What a budget spends

A budget is measured by the batch's own meter: the dollars its own sessions
spend (survey, filing, drivers, workers, CI review). Work outside the batch is
assumed to keep running beside it.

- `/grind N%` spends N% of the week's dollars, at the week's measured ratio. The
  target and the bands (taper, target, wrap up, hard stop) are set on the
  batch's own dollars, not on the meter.
- `pace` and `drain` read the account meter once, at the order, only to size the
  budget: what is spare is the even spend (`pace`) or what is left before the
  reset (`drain`), less the reserve, less the other sessions' spend projected to
  the end at their rate since the reset. From then on the batch spends against
  its own meter like any percent order.
- The account meter keeps one job while the batch runs: a guard. Reaching
  `100 - drain_reserve_pct` stops the batch, whatever its own meter says.

This replaces an agent's default in claude#624 ("the target counts every session
on the account"), not a ruling of the user's. The user's words there still hold:
"when I say '20%' we reliably shoot for 20%".

## 2. A pre-built plan

A plan is built ahead of any order and kept: the survey's grade, the cut into
plans, and the filed parent and child cards, each child with its brief, model
and effort, and `After:` order. Each child records what it was graded against:
the commit of the file it reads, or the issue's or PR's `updatedAt`.

| part | goes stale |
| -- | -- |
| a child that lands an open PR | in hours: the PR moves |
| grades, briefs, a repo's traps | in days |
| models, effort, order | rarely |

A child checks itself when taken: if what it was graded against has moved, it
goes back to the survey instead of running. A file changed only by merges from
the child's own plan has not moved: the plan's order allowed for them. A child
whose branch already carries a holder's pushes is resumed (§3), not checked
again: a takeover continues the first holder's work, and the check belongs to a
child's first take. The budget is no part of a plan: an order has one budget
over every machine that works it, and sets a plan's share when it admits the
plan.

## 3. The shared queue

The queue lives in the state repo, where the cards already are, on origin. The
unit taken is one child, not a plan, so several machines work through one plan
together.

- **Take** is one push to origin, built on origin's tip, as `bin/scoping-lock`
  takes its lock: a push that loses the race is refused, so exactly one machine
  holds the child.
- **A claim is a lease.** The holder renews it on origin while it works. A lease
  not renewed in time lapses, and the lapse is the release.
- **A stale claim** is taken over by the next machine to want it. The branch and
  PR stay, so the new holder resumes from them.

## 4. What waits for the user

A card an agent wrote runs like any other. Work is held for what doing it would
cause, never for who wrote the card: the survey reads each card, and a worker
each decision it meets, against the six reasons a finished PR waits
([PR ownership](../rules/code.md#pr-ownership)). An unknown the agent can settle
by looking is settled first. A held decision stops its own child; the batch runs
on.

## 5. Liveness across machines

Liveness is read from origin alone: the lease and its renewals. No machine reads
another's session as DEAD from its own session list; a session it does not know
is not dead. A successor starts only once the lease has lapsed on origin, and
taking over is the same atomic push, so two machines cannot both win. Because
one claim holds one child, two drivers working the same plan from different
machines is normal and safe; two holding the same child cannot happen.

A lease can lapse under a holder still at work, so the holder renews it on
origin before each push to the child's branch, rebuilt on origin's tip as a take
is. A renewal that finds the lease held by another means the child is no longer
this holder's: it stops the child and pushes nothing.

## Not here

Machine identifiers in the queue or the lease are the user's to introduce: no
agent adds or acts on one without the user's word.
