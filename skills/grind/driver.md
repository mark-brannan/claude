# What a grind driver runs

For the driver of one plan in a grind batch. Its brief sends it here, and where
the brief or `/pickup` §6 says otherwise, this file is the rule. `/pickup` §1
makes the session a driver and gives every worker its shell block. The brief is
`/scoping`'s [on-the-yes.md](../scoping/on-the-yes.md): order, rounds and their
cap, arete, maxims, walk, close. This file is what those leave open, the
Workflow's shape, and where a grind batch differs: `prt` is the merge gate, a
head CI's review could not cover gets the driver's own, and the batch's target
and clock end new work, in steps: SKILL.md §3, "The bands".

## The script

Load the `workflow-authoring` skill, then write one script for the plan. First
make the driver's own worktree of the state repo,
`~/.claude/bin/worker-start -C <state repo checkout> --new grind-<parent-id>`:
the walk, the arete brief and a report plan's reports are written there. The
driver reaches it with `git -C` and absolute paths and never calls
EnterWorktree: calling it strands every sub-agent already running, whose Bash
the harness then refuses from the shared checkout, `cd` or not.

- **Children come from the cards,** read before the script is written: number,
  repo, model, effort, the `After:` line and its kind, `lane=gated` from the
  child's log, and the open PR a child lands or the report it writes. A fact the
  gate turns on is read from a card or from `prt`, never taken from a worker's
  report.

- **The stops come from the take.** A plan is built before any order, so its
  brief has none: they are the parent's newest `taken=` line, `share=` and
  `clock=` (`none`: leave `--clock` out below).

- **Series in code.** Each run of `After:` lines is one chain, awaited child by
  child; chains run side by side. After a `same file` child the next starts when
  that child has ended, merged or not; after a `needs` child it starts only if
  the PR reached main, and otherwise ends `not started`.

- **Admission, one at a time.** Before a child's worker starts, an agent on
  `haiku` makes the stop check, then waits for room in one Bash call at the
  tool's longest timeout, `~/.claude/bin/dispatch-room --wait`, and again, after
  a stop check, when that ends with no room (exit 1). Room found, it makes the
  recheck, last before the worker starts. One call returns within the prompt
  cache's five minutes, so each loop turn reads its context warm. Admissions run
  in series across the whole script, so starts are spaced and each reads the
  machine after the last. No semaphore and no worker count.

- **The stop check** is the admission agent's and each worker's step 0, and no
  later agent's:

  ```sh
  ~/.claude/bin/grind-watch stopped --clock <clock, epoch seconds> <parent-id>
  ```

  It prints `clear`, or `stopped:` and why (the clock, or the parent's `stop=`
  line; exit 1). With no clock, leave the flag out. Stopped: do nothing, return
  `not-dispatched`; the first one ends admission. A child past step 0 runs to
  its end, its fix rounds and its merge included; the round cap bounds it, and
  so do the wrap check and the hard stop.

- **The recheck** is the admission agent's, once per child, after the wait for
  room, so nothing moves unseen while the child waits: has anything it was
  graded against moved (docs/distributed-grind.md §2)?

  ```sh
  ~/.claude/bin/grind-watch recheck <id>
  ```

  `clear` (exit 0): go on. `moved:` (exit 1): the child ends `moved`, its why
  the `moved:` lines whole. No worker starts and no PR opens; the card stays as
  the take left it, ready and unclaimed, and the next survey grades it afresh. A
  file changed only by this plan's own merges has not moved, since the plan's
  order allowed for them; the `clear:` line names them. Anyone else's change
  beside them is a move. `unread:` (exit 2): run it once more, past the reset
  when GitHub's quota is spent; unread still, the child ends `left` with that
  line, since nothing shows its source held still.

- **The wrap check** is step 2's, made before a fixer, the driver's own review
  or a verdict agent starts:

  ```sh
  ~/.claude/bin/grind-watch wrapping <parent-id>
  ```

  It prints `clear`, or `wrapping:` and the parent's `wrap=` or `stop=hard` line
  (exit 1): the batch is past its target. Wrapping: start none of the three; the
  child ends `left`, its why `wrap up:` and then `prt`'s line. A `merge` still
  runs: it is one command.

- **One line back.** Every agent returns against a schema, and a worker's `note`
  travels whole to every later step for its child.

- **The parent's log is the run's memory.** A worker logs `child=<n> pr=<ref>`
  as its PR opens, and the agent that ends a child logs
  `child=<n> outcome=<outcome> pr=<ref> <why>`, each with
  `~/.claude/bin/work-item log <parent-id>`; with no PR, `pr=` is left out. A
  script a successor writes, or one written again after a stall, starts from
  those lines: a child with an outcome is finished, one with a PR and no outcome
  enters at step 2, the rest start at step 1.

- **The script ends with each child's outcome** and nothing else: the walk, the
  arete check and the maxims checks run after it returns.

## A child, start to end

**1. Work.** The child's model and effort, and this prompt, blanks filled, then
`/pickup` §1's shell block:

```
You are the worker for child <n> of batch <parent-id>, work item <id>,
in <owner/repo>, main checkout <repo>. Driver-session <sid8>.

Step 0, the stop check: <the line above>. `stopped:` and exit 1: do
nothing else and return not-dispatched.

Your task is the card: `~/.claude/bin/work-item show <id>`. Its brief is
the whole job. The batch's rules are the parent's brief,
`~/.claude/bin/work-item show <parent-id>`: read its "Traps for every
worker" passage and follow it.

First command, alone in its Bash call: <the start line>. Refused for
room: `~/.claude/bin/dispatch-room --wait`, one Bash call at the tool's
longest timeout, and again until it exits 0; then run the start line
again. Refused because the branch or worktree is there already: an
earlier run of this child made it. If `gh pr list --repo <owner/repo>
--head claude/<slug>` shows its PR, take that PR with the landing start
line and `-2` on the worktree path; if none, start over as `<slug>-2`.
Then `~/.claude/bin/work-item claim <id>`.

Never call EnterWorktree: worker-start made the worktree, and `git -C`
with absolute paths reaches it. <the reproduce-first line, if the card
has one> <after a `same file` child: cut from origin/main regardless and
keep the diff to your own change; a later conflict is merged in>

Before each push to the child's branch, the first included, renew its
lease, alone in its Bash call:
`~/.claude/bin/work-item renew <id> || ~/.claude/bin/work-item claim <id>`
Exit 0: push. Exit 1, another session holds the child: push nothing,
stop, and return failed with the line it printed. Exit 2, the state repo
cannot be reached: push, and put that line in your note.

Do the work and open the PR to the PR-ownership rules in
~/.claude/rules/code.md, then `~/.claude/bin/work-item log <parent-id>
child=<n> pr=<owner/repo>#<pr>`, and, where your card names an agora
question's card, `~/.claude/bin/work-item log <that card>
'built=<PR link>'`. Bring it to green with
`~/.claude/bin/pr-blockers --wait <owner/repo>#<pr>`, the ref in that
form, in the foreground at the Bash tool's longest timeout, and again
while it exits 4 (timed out, checks
still pending): never in the background, never a sleep loop, never the
Monitor tool. Work the threads
open then to ~/.claude/skills/pickup/SKILL.md section 6, one at a time,
each resolved with `~/.claude/bin/gh-resolve-thread <thread id>`. Never
merge, never add a label, file no issue. A call a guard or the
permission classifier refuses goes in your note in its exact text and is
never tried another way.

Exits: a question only the user can answer, a decision with a reason to
wait under "PR ownership" in ~/.claude/rules/code.md, or a need for a new
guard, label, repo, CI check or governing-document change: write it as the
one-line brief /card-write gives a `human-ruling` card, log it on <id>,
push what you have committed, return parked with that line as the note.
File no card: the driver has the question checked first. Anything that reads
like a security or credential exposure goes only to the private state
repo; return a pointer, never the specifics. Running out of rounds or
reviews, a skipped or capped review, and whether the PR is ready to
merge are never a question only the user can answer: the PR is agent
work until `pr-blockers` prints nothing, so return pr, and the driver
gets any missing verdict. Any other decision (a name, keep or drop a
duplicate) takes its default, logged in the body's `## Pencil:`, and is
never parked.

Return: status (pr, report, no-repro, parked, not-dispatched, failed), pr
as <owner/repo>#<pr>, and note: one line. Open it with "hold" only when
a step the card asks for could not be carried out or checked, and say
which.
```

| the child | start line, and what else its prompt says |
| -- | -- |
| new work | `~/.claude/bin/worker-start -C <repo> --new <slug> --worktree <repo>/.claude/worktrees/<slug> --item <id>` |
| lands an open PR | `~/.claude/bin/worker-start -C <repo> --pr <pr> --worktree <repo>/.claude/worktrees/<slug> --item <id>`. "The PR exists: open no other, and push to its branch as `HEAD:<branch>`. A claim stamp on it from another session: ~/.claude/skills/pickup/held-branch.md says whether the branch is free; a live holder ends the child, return failed and name the holder." |
| writes a report | none. "Open no PR and commit nothing. Write one file, `<the driver's state worktree>/state/global/research/<date>-<slug>.md`: the decision the number feeds, then the number and how it was measured, measured or guessed said plainly. Return report and the path." Steps 2 and 3 are skipped. |

**2. Read the PR's next step, never second-guess it.** An agent on `haiku` runs
`~/.claude/bin/pr-blockers --wait --leave-easy <ref>`, then
`~/.claude/bin/prt <ref> --dry-run --json`, and returns that PR's `next`, `why`,
`push`, `model`, `own_review`, `judge`, `head` and `head_oid`. `prt` counts the
threads by tag and reads the holds, so "clean" is its answer, the same for every
plan:

| `next` | the script |
| -- | -- |
| `merge` | step 3 |
| `fix` | one fresh fixer, below, one push at most; step 2 again unless it ended the child; cap: on-the-yes's "Reviews" |
| `wait`, `own_review` true | the driver's own review, below, then step 2 again |
| `wait` on checks pending or the CI review's fixer | step 2 again, however long CI takes: `pr-blockers --wait` is the wait |
| `wait`, `judge` not empty: its unattended-merge-review is due | `~/.claude/bin/pr-judge <ref>`, as `/prt` §2 says, then step 2 again; once per head, and once more when a round has worked an `unfinished` |
| any other `wait` | the child ends `waiting`, the `why` kept whole: outside the batch, as `/prt` §2's Stop has it |
| `you`, `park` | the child ends `left`, the `why` kept whole |

A GitHub rate limit, at any step, is a wait and never an outcome: the agent
returns the reset time the error names, and the script runs the same step again
once it has passed. No child ends `left` on a quota.

A nit never holds a PR. `push` is `prt`'s rule (its header): when every open
thread is a `[nit]` or `[easy]` it reads `last`, and the fixer ends each one in
that push under `rules/code.md`, "A nit never reaches me": fixed, or answered
`Dropped:` or `Deferred:` and resolved. The script remembers that push; a later
`last` is run as `none`, reply and resolve only, so a fresh review's nits open
no new round.

**The fixer** runs on the `model` step 2 returned, and its prompt is `/prt`
§3's, verbatim, with these changes. No claim was made: the sentence about the
claim and step 7 go. Step 1 is
`~/.claude/bin/worker-start -C <repo> --pr <pr> --worktree <repo>/.claude/worktrees/fix-<pr>-<round>`,
alone in its Bash call, the start-sha check made with `git -C`; refused for
room, it runs `~/.claude/bin/dispatch-room --wait`, one Bash call at the tool's
longest timeout, again until it exits 0, then the start line again. `<push>` is
step 2's, or `none` once the script has seen a `last`. "Never call
EnterWorktree" and `/pickup` §1's shell block follow it. So does the worker
prompt's passage on renewing the lease before each push, `<id>` filled, and one
more line in the fixer's record,
`stopped: <the line work-item printed, or none>`; stopped by it, the fixer
writes that line as `stopped:` and the child ends `left` with it, no step 2.

**A question is checked before it is filed,** a parked worker's and each line of
a fixer's `decide:` alike, by the two agents /card-write describes ("A question
from a grind or a `/prt` run").

- `settle`, a fixer's line: one fresh fixer takes the answer as `/prt` §5 says,
  then step 2 again. Before it starts, step 2's agent reads the PR again for its
  `head_oid`, and `<push>` is `yes`. It is a round like any other.
- `settle`, a parked worker's: step 1 again with a fresh worker, its prompt
  adding "Settled, do not ask again: <question>, <answer>". Its start line is
  the landing one where the PR is open. With no PR, the answer is logged on <id>
  first and the line is
  `~/.claude/bin/worker-start -C <repo> --head claude/<slug> --worktree <repo>/.claude/worktrees/<slug>-<restart> --item <id>`,
  pushing as `HEAD:claude/<slug>`; where nothing was pushed, it is new work as
  `<slug>-<restart>`. Each restart counts as a round against the same cap.
- `file`: no round follows. An agent on `haiku` files a fixer's line with
  `~/.claude/bin/prt decide <ref> -`, as `/prt` §5 does, and the child ends
  `left`; it files a parked worker's as a `human-ruling` card by /card-write,
  and the child ends `parked`. Either why is the question and its card.
- Both, in one fixer's `decide:`: the settled lines' fixer runs first, so their
  threads close, then the `file` lines are filed and the child ends `left`, with
  no step 2.
- Stopped first: where the wrap check, the stop check or the round cap keeps the
  check or the settling agent from running, the question is filed as `file`
  says. The wrap check does not hold that agent. On a hard stop or a `LOST`
  lease the script is gone: the walk, or the successor, files what the child's
  item logs as asked and the parent's log does not show as settled.

The agent that carries out a settled answer logs it once it is on the PR or the
item, and only then:
`~/.claude/bin/work-item log <parent-id> 'child=<n> settled=<question> answer=<answer> reason=<reason> undo=<undo> pr=<ref>'`.
A fixer logs its questions on <id> as it returns them, as a worker does.

**The driver's own review.** CI's review is the round, and the driver starts a
reviewer only where CI could not review the head: `own_review`, the case `/prt`
§2 gives one fresh agent. It runs on `sonnet`, the model CI's default tier
reviews on, and is never an agent that worked the PR. It runs the
critical-review skill, never calls EnterWorktree, and records
`~/.claude/bin/prt verdict <ref> <head sha> reviewed --by <agent id>`.

**3. Merge is one command,** run by an agent on `haiku`:
`~/.claude/bin/prt queue <ref> --merge`. It checks the PR as it stands against
`rules/code.md`, "PR ownership", and queues it or refuses with the reasons. No
agent runs `gh pr merge`. The step is skipped, and the child ends `left`, for a
gated child and for a `note` that opens with "hold".

**The labels are the driver's.** Where the PR needs `mixed-loops-ok` or `merge`
to go on, an agent on `opus` makes a small risk call, a limited authority the
user granted (2026-12-04): is merging this head reasonable and within acceptable
risk? It weighs whether the diff stays inside the plan's brief and has no reason
to wait under "PR ownership" in `~/.claude/rules/code.md`, CI's review is clean
on this head, and the guard's reason holds up (a split that would leave each
half standing alone, a governing change that is more than form). Reasonable: it
adds the label, posts one signed PR comment with the one-line reason and the
parent's id, logs it with `~/.claude/bin/agent-decision`, and runs the queue
command again. Not reasonable, or it cannot tell: no label, and the child ends
`left` with that reason. A guess made and recorded is the wanted outcome; a
refusal by default is not. A refusal ends the child `left` with its line. A call
the permission classifier denies ends it `denied`, the denial's exact text in
the outcome line, and is never tried another way: the PR is the user's to queue
with a word.

Merged means it reached main. When a later child waits on this one, the agent
waits for the PR to leave the open state:
`~/.claude/bin/grind-watch pr <owner/repo>#<pr>`, one Bash call at the longest
timeout, and again while it prints `OPEN` (exit 4) and the stop check is clear.
`MERGED` is `merged`; still open is `queued`. With no child waiting it reads the
state once, `--timeout 0`.

**4. Close at once,** by on-the-yes's "The close". The agent that ends a child
also reads, once each, the PR of every child still `queued`, with step 3's
`--timeout 0` line. That read and step 3's own are where the driver notices a
merge; a child found merged is logged again, `outcome=merged`. Then, for each
child merged and each report with nothing else asked (its `note` does not open
with "hold"), an agent on `sonnet` checks every card the child carries against
the PR or report and makes the closes. A report is committed and pushed first,
as the walk is, so its evidence is on main. A card that a child not yet started
also carries gets no line, a claim or a note included, until that child has
started or ended: its admission recheck reads any new line on the card as
`moved:`. A close held back so, or refused because another session's lease is
live, is tried again at each later child's end and at the final close. Each card
left open, a person's included, is logged on the parent for the walk and a
successor to read:
`~/.claude/bin/work-item log <parent-id> child=<n> open=<card id> note=<why>`.

## The watch

A hung agent sends no notification, so the driver never waits on notifications
alone. Once the Workflow is running, one `Monitor` at the longest timeout it
takes, armed again each time it expires and stopped when the script returns; it
prints no line twice, and logs this session's running dollars on the parent
(`spent=`), which is how a batch watched from another box counts them:

```sh
~/.claude/bin/grind-watch driver --session <session id> --parent <parent-id> --clock <clock, epoch seconds>
```

- `STOP clock`: `~/.claude/bin/work-item log <parent-id> stop=clock`. The stop
  check does the rest. With no clock, leave the flag out. The budget is the
  batch's, one for every plan, measured on the batch's own sessions' dollars:
  the batch session logs `stop=taper`, `stop=target`, `wrap=` and `stop=hard` on
  the parent as each band is reached, and `stop=hard` at the account meter's
  reserve guard, and the stop check and the wrap check read them. The plan's
  share is a target to pace by, never a stop.
- `WRAP`: the batch is past its target. The wrap check does the rest; the walk
  starts the moment the script returns.
- `STOP hard`: stop the Workflow now and resume nothing. Every child with no
  outcome is logged
  `child=<n> outcome=left pr=<its PR, if one is open> hard stop`, its branch and
  PR left as they are for a later batch, and the walk is written at once.
- `STALL <agent> <tool> <call>` names an agent whose last tool call has had no
  answer for `limits.grind.stall_minutes` past that call's own timeout. A Skill
  or Agent call whose own transcript is still being written is working. Anything
  else is hung: log `stall=<child, the call>` on the parent, stop the Workflow,
  and start it again with `resumeFromRunId` and the hung child ended
  `left: hung`. Finished agents replay from the journal; one cut off mid-work
  starts again, and a worker finds its branch as its prompt says.
- `REFUSAL <agent> <category> <request> <cut off>`: the API's safety classifier
  refused a request in that agent, and `<cut off>` did not run. A cause of its
  own, never a stall or a failure: log
  `refusal=<request> category=<category> agent=<agent>` on the parent. The agent
  goes on as Claude Code lets it; one that ends without its outcome ends
  `left: refused`, named in the hand-off. Nothing retries, rewords or routes
  around a refusal.
- `LOST <holder>`: session `<holder>` holds the parent's lease now, so it is the
  batch's driver. Stop the Workflow, resume nothing and log nothing more on the
  parent: the successor resumes the children from their branches and PRs.
  `LOST -`: no lease is there; `~/.claude/bin/work-item claim <parent-id>`, and
  if that is refused, as above.

A Workflow lives in the session that launched it, so the relay of `/pickup` §1
happens only between runs. A driver that says it is winding down or wants a
hand-off starts no new child and resumes none: a running child finishes, its own
fix rounds included, and returns its outcome (`queued` and `left` count), then
the hand-off is written. It never stops one partway (`/pickup` §1); a hung one
(`STALL`) is the exception, ended `left: hung`, not resumed, named in the
hand-off; the batch's wrap-up, which cuts its fix rounds short, and its hard
stop are the others. A notice that is not the Workflow's, the watch's or the
user's goes to a fresh sub-agent as its task; the driver reads the one line it
returns. A winding-down driver starts none for it: the notice goes into the
hand-off.

## The walk and the close

On-the-yes's, written by the driver itself after the script returns, in its
state worktree: committed by path, a report plan's reports with it, and pushed
`HEAD:main`, a refused push answered by merging `origin/main` in and pushing
again. A grind walk adds:

- **Every question settled without the user,** one line each, from the parent's
  `settled=` lines: the question, the answer taken, the reason, its undo and the
  PR. "None" when there were none.
- **A row for every child,** started or not: PR, outcome (`merged`, `queued`,
  `left`, `waiting`, `denied`, `report`, `no-repro`, `parked`, `moved`,
  `not started`) and the why, which for `left` and `waiting` is `prt`'s line,
  for `moved` the source and for `not started` the stop. A `queued` PR's state
  is read again first.
- **`actual=` is measured, with its parts:** `cost_usd` of every session a
  `driver_session=` line on the parent names (the live metrics file counts the
  Workflow's agents; `/orchestrate` §5 has the read), and CI's runs on the
  plan's PRs from `~/.claude/bin/spend --by pr`. A part that cannot be read is
  named as missing, with why, never dropped. An actual nobody measured is logged
  `actual=unmeasured`, never a typed guess;
  `python3 ~/.claude/lib/agent_est.py actual <id>` prints the sessions' share.
- **The stop that ended it:** all done, clock, taper, target, hard stop, budget,
  PR cap or `stop=`.

The close is a check for what step 4 missed, made by the same rule, before the
parent is logged done. Last, once the parent is logged done, the watch's line
without `--clock` and with `--once` logs the walk's dollars too.
