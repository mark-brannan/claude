# stop-continuity.sh: requirements

What the Stop hook does: its thirteen jobs as `stop-continuity.sh` does
them, and the session's item, which the one-entry-point curia's questions
14 to 16 set. The acceptance cases at the end are the test list: the Python
rewrite (question 17) is generated from this file and tested against them.
Where the doc runs ahead of the code, the case says so.

Two sources. Sections 1 to 13 describe the bash as it runs today and are
checkable against it and its tests; a line there is a fact, not a rule,
until the Python replaces the bash. Section 14 is prescriptive and cites
the curia; a line there holds only while its ruling does, and a
disagreement goes back to the curia, never to this file. Where the two
disagree, the table records a `no` row naming the item that closes the
gap, and neither side is edited to match the other here. Once the Python
lands and the bash is retired, this file is the source and the code
derives from it. Job numbers are the audit's, not the run order; the order
is under Interfaces.

## The whole hook

- Runs on every Stop and needs nothing from the conversation: a session
  that ends any way at all is recorded.
- Always exits 0. A failure in one job never fails the Stop.
- `stop-sequence.py` runs it first, then `metrics-live.sh`'s readout, which
  reads this hook's verdict back. It gets 290 s (`STOP_CONTINUITY_SECS`)
  and is killed as a process group (`SIGKILL`) past that: no trap runs.
  The push lock is a kernel lock, so a killed hook's lock is dropped with
  it and the next Stop takes it with no reclaim.
- Its git steps share one deadline, 15 s short of that cap: each waits
  at most its own bound or what the deadline leaves, whichever is less,
  and one with too little left is skipped. The kill so lands after the
  git work has ended and the hook has come off its locks, never mid-pull.
- Every file it writes under the state dir is the session's own, except
  `metrics-rollup.sh`'s untracked rollup (job 3), a curia digest (job 10)
  and the state commit (jobs 12, 13). The metrics and the checkpoint are
  sharded by `state_shard_path` (`lib/state.py`). Two parallel sessions
  never write the same session file.

## Interfaces

- Run order: 1, 2, 3, 4, 5, 7, 6, 8, 9, 10, 11, 12, 13 (the verdict is
  taken after the salvage).
- Environment read: `CLAUDE_STOP_COMMIT` (`off` skips the salvage),
  `CLAUDE_CODE_REMOTE` (`true` is the cloud), `CLAUDE_STATE_REPO`, `CI` and
  `GITHUB_ACTIONS` (refuse the salvage), `GIT_AUTHOR_NAME` and
  `GIT_AUTHOR_EMAIL` (the state commit's author), `TMPDIR`,
  `STATE_LOCK_DIR`, `STATE_LOCK_STALE_SECS`, `STOP_CONTINUITY_SECS` (the
  cap `stop-sequence.py` kills it at, default 290; the deadline above),
  `WORK_ITEM_DIR`, `WORK_ITEM_BIN`.
- The state repo clone's git dir: `claude-state-push.lock` (job 5;
  under `${TMPDIR:-/tmp}` when there is no state repo).
- Files under `${TMPDIR:-/tmp}`: `claude-stop-home.<pid>` (the home line, job 6 to job 9),
  `claude-branch-home.*` (the gate's own), `claude-pr-miss.*` (job 9's
  10-minute miss), `claude-stop-last.*` (the time of the session's last
  Stop and its PR, job 9).
- Scripts called: `branch-home-gate.py --check` prints `home:<…>` or
  `unverified:<…>`, else nothing; `claim-stamp.py refresh|release`;
  `metrics-rollup.sh`. The transcript's fields are whatever
  `session-metrics.jq` emits, which is the contract for job 2.
- The push stamp is the literal `$SR/.git/claude-last-state-push` in the
  state repo, on purpose: a worktree's git dir would not do.
- Writes: the checkpoint and the metrics files are truncated and rewritten
  in place; the verdict line goes through a temp file and a rename.

## 1. Read the Stop

Reads `transcript_path`, `session_id` and `cwd` from the event; `cwd`
defaults to the working directory. With no `jq`, no transcript, no session
id or no `session-metrics.jq`, it writes nothing. The metrics come from one
`jq -s` over the transcript; a failed parse never fails the Stop. As built,
a failed parse, empty metrics or a failed `mkdir` exits before every later
job, the state commit included; whether that should hold is open
(section 14).

## 2. Write the metrics

Four files per session under `metrics/`, each rewritten whole on every Stop:
`sessions/<id>.json` (the session object plus `commits`), and
`decisions/`, `friction/`, `blocked/` as `<id>.jsonl`, one event per line.
`commits` comes from `git rev-list` since the session's start, never from
the transcript.

## 3. Drop the live snapshot

Deletes `metrics/live/<id>.json` under the session's lock, the one
`metrics-live.sh` takes. A lock it cannot take still gets the delete. Then
runs `metrics-rollup.sh`; a failure there is ignored.

## 4. Rewrite the checkpoint

`log/auto/<date>-<repo>-<id8>.md`, rewritten whole on every Stop under the
same lock. In order: the heading, the verdict line (written first as
`not archivable: the Stop hook did not finish`, replaced by job 6), the
session's facts and decision rate, the `## Resume` block, the commits since
the start (20 at most), the uncommitted files (40 at most), the unpushed
count, the branch-home gate's lines and the decisions pushed to the user.

The `## Resume` block, from its heading to the next `## `, is carried
verbatim across the rewrite, its `- consumed:` marker included. The
session's item replaces that carry (question 16); the rest of the file stays.

## 5. Take the push lock

Waits for the state-push lock, one per state repo clone
(`claude-state-push.lock` in its git dir), shared with every actor that
runs git in that clone: up to 90 s, or what the deadline leaves when that
is less. Not taken,
the hook exits: jobs 6 to 13 do not run and the checkpoint keeps its
placeholder verdict. The exit releases every lock the hook holds.

## 6. The archive verdict

One verdict per Stop, computed after the salvage (job 7) so it describes the
tree the salvage leaves. `archivable` only when every condition holds;
otherwise `not archivable: ` and the reasons, comma-joined, in this order:

1. `worktree dirty`
2. `<n> commit(s) unpushed`: counted as `HEAD --not --remotes=origin`,
   `origin/wip/*` excluded. With no upstream and commits ahead:
   `` `<branch>` has no upstream (never pushed) ``, or `detached HEAD, no
   upstream to compare against`. A count that fails: `could not count
   unpushed commits`. No origin refs at all, or nothing ahead of any origin
   branch, is clear.
3. `` no PR and no pointer for `<branch>` ``, by `branch-home-gate.py
   --check`; `branch home unverified (<detail>)` when the gate cannot say
4. `session live`: another session's fresh claim stamp on the branch's card;
   the session's own never counts
5. the caller's own: `not a git repo`; `state repo not committed (git
   filter <f> unconfigured)`; `state-repo commit failed`; and in the cloud
   only, `state-repo push failed`

The strings are the interface: `verdict_explain` in `lib/state.py` matches
them to explain the verdict, so a rewrite emits them byte for byte.

Reason 3 is asked only when 1 and 2 are clear, reason 4 only when 1 to 3
are. Could not verify is never a pass: a count git cannot make, or a home
check that cannot reach GitHub, is a reason. The home check runs once per
Stop; job 9 reuses its answer and asks again only when it printed nothing.
The verdict replaces the
checkpoint's verdict line, never adds a second, and goes into the session
record as `verdict` and `verdict_at` (epoch seconds).

## 7. Salvage the work repo

A dirty work repo is committed to this session's own `wip/<session-id>` ref
and that ref is pushed; the session's branch never keeps or pushes the commit.

Silent, with nothing done, when: not in a git repo; the work repo is the
state repo; `CLAUDE_STOP_COMMIT=off`; nothing uncommitted. Otherwise the
branch is re-read, then the salvage is refused, the reason under
`## Stop-commit` in the checkpoint and the files left on disk, when:

- the checkout is `$HOME`
- the branch is `main`, `master`, a detached `HEAD` or unnamed
- neither the path is under `.claude/worktrees/` nor the branch starts
  `claude/`
- there is no `origin` remote
- `GITHUB_ACTIONS` or `CI` is set; checked before any fetch
- after a fetch, the branch is behind `origin/<branch>`
- a tracked file the branch changed now matches base (`origin/HEAD`, else
  `origin/main`, else `origin/master`) byte for byte: a revert; files named
- the repo is shallow and cannot be unshallowed
- an untracked path was tracked in `HEAD`'s history, is absent from base,
  and matches its last tracked content: a stale leftover; paths named

The commit: `git add -A`; signing forced on,
key or not; 30 s; message `wip: session <id8> at Stop (<date>)`. A failed
commit resets the index and is a refusal. The commit is written to
`refs/heads/wip/<session-id>`, the branch is reset (mixed) to where it was
whatever else happened, and only that ref is force-pushed, 120 s at most
(the deadline above). The
checkpoint says salvaged and pushed, or salvaged with the push failed.

- The commit message carries a `Co-Authored-By: Claude
  <noreply@anthropic.com>` trailer.
- A reset that fails after the commit leaves the commit on the branch; the
  checkpoint says so and names the commit.
- A fetch that fails skips the behind check.
- With no resolvable base (`origin/HEAD`, `origin/main`, `origin/master` all
  missing) the revert, shallow and stale checks are skipped.

## 8. Refresh or release the claim stamp

With a work repo: archivable releases the session's stamp on the branch's
card; anything else refreshes it. Failures are ignored, and a session that
never claimed pays no network call. The store's claim replaces the stamp
(question 16).

## 9. The hand-off and the PR lookup

A hand-off is an agent-owned work item at `ready` whose brief is what the
next session does first. A command writes it when it is given
(`handoff-start`, `pickup-list handoff`), so none waits for a Stop. The
hook writes no `pickup/` file; `pickup-list` still reads the old ones by id.

- It goes onto the item the session has, never a second one beside it: the
  one it holds, else its last hand-off's, else the one its Stop minted, else
  the one homed at the PR its link names, unless a hand-off about other work
  waits there. With none of these, a new one.
  Its last hand-off's is refused once another session holds it; `--new`
  writes a second item.
- A hand-off the last reply gave only as a fenced block is written by the
  hook, unless the session wrote one by command. It never rewrites an item
  the session holds: such a block is often a prompt for other work.
- The hook claims the item for the session itself when the hand-off stood at
  its last Stop and the session has since committed, not a merge, under that
  hand-off's link: the branch's PR, the branch, or a path in the checkout
  the commit touches. A hand-off written over that claim sets the item
  `ready` again.
- The PR is looked up only while unknown and once nothing is ahead of origin;
  it reuses the verdict's home check, and a miss is not asked again for
  10 minutes.

## 10. Stamp the curia floor

For each curia the user named in a prompt (a `state/global/curia/<id>`
path, `curia <id>` with or without the slash, or `confer <id>`), never one a
tool call only read: a floor block between its markers (last touched,
session, model, branch, PR) closes `## Where this stands` in `digest.md`,
else `thread.md`, else nothing. With no heading after that section, or no
such section, the block ends the file. The old block is dropped; text
above it and `roll.md` are never touched. The session's item replaces the
floor (question 16).

## 11. Refuse an unconfigured filter

When `.gitattributes` names a `filter=` with no `filter.<f>.clean` in this
clone, the state repo is not committed: the checkpoint says why and the
verdict gets the reason.

## 12. Commit the state repo

Not a git repo: nothing committed. Otherwise two commits. The first is
`git add state/`, the board's `items/` included. The second stages by path
every other path git reports changed or untracked, `.gitignore` respected,
except a file over 5 MB, and commits it through the state repo's own
pre-commit secret scan, message `State: <repo> session <id8> files (<date>)`.
A refused second commit is unstaged, and the first stands. The checkpoint
names each held-back path with its reason (over 5 MB, or the second commit
refused) and the clone that holds it (hostname and the state repo's path).
The next session on that clone gets a continuity brief
(`session-start-continuity.py`) that names it and asks that session to offer
the user a way to resolve it (commit, scrub, move or ignore), however the
file got there. A session on another clone is asked nothing. Nothing staged,
the hook exits with no commit and no push. Each commit: author
`Claude <noreply@anthropic.com>` unless the environment sets one, signed when
the clone has `user.signingkey`, 30 s; the first's message is
`State: <repo> session <id8> (<date>)`. A failed first commit is never
retried unsigned: the state stays staged for the next Stop and the verdict
says why.

## 13. Push the state repo

### Push rate

The state-repo push to the remote must not fire on every Stop hook.
Throttle, batch, or debounce in some form. The local commit is not
affected since it stays per-Stop, so nothing is lost.

The window and the force-through conditions are tuning and can change
freely. Removing the throttle entirely cannot.

Note that the GitHub recommended limit (6 pushes per minute per repo) must
account for all of our pushes combined and we should strive to stay far
below this limit.
https://docs.github.com/en/repositories/creating-and-managing-repositories/repository-limits

### As built

A 300 s window per clone, stamped at the literal
`$SR/.git/claude-last-state-push` in the state repo, never the tracked
tree. The stamp records the attempt, not the success. A cloud session
(`CLAUDE_CODE_REMOTE=true`) whose verdict is archivable skips the window.
Two attempts, each a fetch of origin's `main` (60 s) then a push (120 s)
of a commit built on that tip off the tree (`merge-tree --write-tree`;
both sides' appends to one `*.jsonl` log merge as a union of lines; an
old pickup file both sides wrote keeps one side: a
changed status over one only carried (both changed, or no common base:
done over taken over open), a new prompt since then reopening it unless
handed off, else the later `updated:`, origin's on a tie, and a hand-off
only the other side wrote is kept as its body; any other conflict pushes
nothing), then a fast-forward of the clone to what
landed; each step gets its bound or what is left of the deadline,
whichever is less. No pull, rebase or stash. In the cloud a failed push
becomes a verdict reason; locally the commit is the promise.

## 14. The session's item

The session's item is one work item in `state/global/items/`, written
through `work-item`. It replaces the pickup item, the claim stamp, the
checkpoint's `## Resume` carry and the curia floor (question 16); `pickup/`
is retired (question 14). Until item 5 retires them, the hook writes the
stamp and the floor as well (scoping item 3).

Session records are not work items: a record of a session with nothing
continuing never becomes a card, and its trail is the checkpoint and log
the hook already writes (easy-grind curia, 2026-11-06; it replaces the
one-entry-point curia's bias for not losing the trail).

- A session holding a claimed item writes onto that item and mints none
  (one id for the item's whole life, the sessions that touch it listed on
  it in order, pen, roll `20261001t064716z`; the claimed-item case is
  scoping item 3's reading, accepted at the yes).
- A session that holds no claimed item touches the board only in two ways
  (easy-grind curia, 2026-11-06):
  - **Through the PR's one item, when a PR exists**: the hook finds the
    item whose `home=` is the session's PR and writes the session's line onto
    it when it is open, nothing when it is done or closed; only when there
    is none does it mint one with that home. One item per PR, never a second.
  - **When the session states that work continues**: the statement is a
    hand-off, and the hand-off is the item (section 9). The hook mints
    nothing beside it, whether it still waits or another session holds it.
  - Neither: no item.
- A later Stop of the session that writes writes onto the same item,
  never a new one; how often it writes is open (below). The hook's
  hand-off is the item's log entry (question 14, pen).
- The item is created `open`, never `ready` (pen); the hook writes no
  `ready` line on it (pencil, scoping item 3) unless it writes a hand-off
  there (section 9).
- The hook never claims the item, a session's own hand-off apart (section 9).
  A session that takes it up logs `ready`,
  then `claimed` (`docs/work-item-lifecycle.md`): `open` never goes
  straight to `claimed`.
- Its brief is written once, at the mint, from the prompt's first line, and
  only a hand-off rewrites it; its home is the session's PR,
  `home=<owner/repo#n>`, once there is one (pencil, question 13).
- The brief carries one link; the store refuses a brief without one. A
  mint's is the PR. A hand-off with no link the store accepts gets its
  branch's page, else its repo's, else the session's checkpoint.
- A second mint of the same id is refused by the store and never retried
  under a fresh id (pen).
- The write lands before job 12, so the same Stop commits it.
- A refused or failed item write never stops the later jobs.
- An age sweep is the backstop: a minted item no session touched past an
  age is the sweep's to retire, on the same path as old cards (question 15,
  card 1791081938dc217c9b).

### Open, unruled

Neither the code nor a ruling settles these; the spec holds no requirement
on them.

- What a failed transcript parse (job 1) should still do. Today it skips
  every later job, the state commit included.
- How often the hook writes onto the item. Stop fires every turn.
- Which item a session writes after it mints one and then claims another.
- The owner of a minted item.
- Whether a session that crosses midnight UTC should keep one checkpoint.
  Its name carries the date, so today it writes two.
- Whether a lock-wait failure (job 5) should say more than the placeholder
  verdict.
- What replaces job 8's release and refresh once the store's claim holds:
  `work-item release` writes `status=ready`, which puts the item in the ready
  queue, and a claim goes stale two hours after its holder's last line,
  which ties this to how often the hook writes.
- What the hook needs from the environment to call `work-item`: the session
  id reaches `work-item` from the environment, the hook has it only in the
  event.

## Acceptance cases

Evidence: **test**, an assertion in `stop-continuity.test.py`; **feature**, a
scenario in `features/stop-continuity.feature` titled `row <id>`, which a
test joins to this table both ways; **code**, the code does it and no test
asserts it; **item N** or a card id, not built, and what builds it. Ids are
the job's number and a counter, appended, never
renumbered or reused; a retired row is struck through with a pointer. When
the Python lands the column goes: every id must then appear in a test name,
checked by a lint.

A Then may hold several assertions of one scenario, separated by `;`; a
test asserts each. A Given with `or` is two fixtures sharing the Then.

| # | Given | When | Then | Evidence |
|---|---|---|---|---|
| 0.1 | any input, including none | Stop | exit 0 | feature |
| 0.2 | a Stop killed past 290 s after the checkpoint write, before job 6 | the checkpoint is read before the next Stop | its verdict line reads `the Stop hook did not finish` | code |
| 0.3 | a push lock left by a hook killed past 290 s | the next Stop | it takes the lock | code |
| 1.1 | an event with no `transcript_path`, or one that does not exist | Stop | nothing written under the state dir | feature |
| 1.2 | an event with no `session_id` | Stop | nothing written | feature |
| 1.3 | a transcript `jq -s` cannot parse | Stop | exit 0 | code |
| 2.1 | a session with commits since its start | Stop | `sessions/<id>.json` has `commits` = `git rev-list --count --since=<start> HEAD` | code |
| 2.2 | a transcript whose text contains `git commit` but no commit was made | Stop | `commits` is 0 | code |
| 2.3 | an earlier Stop wrote `decisions/<id>.jsonl` | Stop again | the file holds this transcript's events only, not the earlier ones appended | code |
| 3.1 | `metrics/live/<id>.json` exists | Stop | it is gone | feature |
| 3.2 | `metrics-live.sh` holds the session's lock | Stop | the Stop completes inside 10 s and writes the checkpoint | test |
| 4.1 | a fresh session | Stop | the checkpoint's `**Verdict:**` line is the verdict | test |
| 4.2 | a checkpoint with a `## Resume` block and a `- consumed:` line | Stop | both survive verbatim, and the section after the block is still there | test |
| 5.1 | the state-push lock held past 90 s | Stop | exit 0; no salvage, no state commit; verdict line reads `the Stop hook did not finish` | code |
| 5.2 | `flock` missing | Stop | the state repo is still committed and pushed, and the clone's push lock is released | test |
| 6.1 | clean, pushed, an open PR, no foreign stamp | Stop | `archivable`, in the checkpoint and in `sessions/<id>.json` with `verdict_at` | test |
| 6.2 | a dirty tree with unpushed commits | Stop | reasons name dirty, then unpushed, in that order | test |
| 6.3 | no PR and no pointer | Stop | `no PR and no pointer for <branch>` | test |
| 6.4 | a branch never pushed, commits ahead | Stop | never pushed is a reason | test |
| 6.5 | a branch with no upstream and no commits ahead of any origin branch | Stop | not a reason | test |
| 6.6 | a detached `HEAD` whose commit lives on no remote branch | Stop | a reason; the same `HEAD` on a remote branch is not | test |
| 6.7 | `@{u}` is `main` and the commits are on a pushed `stack/` branch | Stop | not unpushed | test |
| 6.8 | the home check cannot reach GitHub | Stop | not archivable, `branch home unverified` | test |
| 6.9 | `cwd` outside any repo | Stop | `not archivable: not a git repo` | feature |
| 6.10 | a clean, pushed branch | Stop | `branch-home-gate.py --check` runs once | test |
| 6.11 | another session's fresh claim stamp on the branch's card | Stop | not archivable; the session's own stamp alone is not a reason | code |
| 7.1 | a dirty Claude-made worktree, level with origin | Stop | a signed commit on `wip/<id>`, pushed; branch `HEAD` and `@{u}` unchanged; files still dirty | test |
| 7.2 | 7.1 after a first salvage | Stop again | `wip/<id>` moves; the branch is untouched | test |
| 7.3 | no signing key | Stop | `refused: commit failed`; files left as they were | test |
| 7.4 | `GITHUB_ACTIONS` or `CI` set | Stop | `refused: running under CI` | test |
| 7.5 | a branch-changed file put back to base's bytes, with or without another real edit | Stop | refused as a revert, the file named | test |
| 7.6 | a branch-changed file edited to neither version | Stop | salvaged | test |
| 7.7 | an untracked stale leftover (7 in the job) | Stop | refused, the path named | test |
| 7.8 | a new untracked file, or a path the branch deleted and recreated with new bytes | Stop | salvaged | test |
| 7.9 | the branch behind `origin/<branch>` | Stop | refused, behind count named | test |
| 7.10 | the checkout is `$HOME` | Stop | refused, `yadm gate` | code |
| 7.11 | on `main` or `master`, or detached | Stop | refused, uncommitted work left in place | code |
| 7.12 | not under `.claude/worktrees/` and not a `claude/` branch | Stop | refused, `does not look Claude-made` | code |
| 7.13 | no `origin` remote | Stop | refused, `no origin remote` | code |
| 7.14 | a shallow clone that cannot unshallow | Stop | refused, `repo is shallow` | code |
| 7.15 | `CLAUDE_STOP_COMMIT=off`, a dirty tree | Stop | no commit, no `## Stop-commit` note | code |
| 8.1 | archivable, the session holds a stamp | Stop | `claim-stamp.py release` for this session | code |
| 8.2 | not archivable, the session holds a stamp | Stop | `claim-stamp.py refresh` for this session | code |
| ~~9.1~~ | ~~a fresh session~~ | ~~Stop~~ | ~~one `pickup/<start-minute>-<id8>.md`, `status: open`, body the last prompt~~ | 9.11 |
| ~~9.2~~ | ~~a body a model wrote~~ | ~~Stop again~~ | ~~the body survives~~ | 9.12 |
| ~~9.3~~ | ~~an `until:` header; or none~~ | ~~Stop again~~ | ~~carried; or no `until:` line~~ | 9.11 |
| ~~9.4~~ | ~~`status: done`, the prompt unchanged~~ | ~~Stop again~~ | ~~still `done`~~ | 9.11 |
| ~~9.5~~ | ~~the hook's own body, a new prompt~~ | ~~Stop again~~ | ~~body is the new prompt, `status: open`~~ | 9.11 |
| 9.6 | no PR known, nothing ahead, a lookup missed under 10 minutes ago | Stop | no `gh` call | code |
| ~~9.7~~ | ~~`status: taken`, a hand-off body, a new prompt~~ | ~~Stop again~~ | ~~still `taken`, the body kept~~ | 14.15 |
| ~~9.8~~ | ~~the last Stop's hand-off stood, a commit since under its link~~ | ~~Stop~~ | ~~`status: taken`, the checkpoint says why~~ | 9.15 |
| ~~9.9~~ | ~~9.8, then a new hand-off written over it~~ | ~~Stop again~~ | ~~`status: open`~~ | 9.16 |
| ~~9.10~~ | ~~taken by `pickup-list take`, the body changes~~ | ~~Stop again~~ | ~~still `taken`~~ | 14.15 |
| 9.11 | any session | Stop | no file written under `pickup/` | test |
| 9.12 | a hand-off written by command in the session's first turn | Stop | its item keeps the brief and stays `ready`; nothing minted beside it | test |
| 9.13 | a hand-off only in the last reply's fenced block | Stop | an item at `ready` with the block as its brief; the checkpoint names it | test |
| 9.14 | 9.13, and the session holds an item | Stop | the held item is unchanged | test |
| 9.15 | a hand-off that stood at the last Stop, a commit since under its link | Stop | this session claims its item; the checkpoint says why | test |
| 9.16 | 9.15 | the session writes a new hand-off | the same item, `ready` | test |
| 10.1 | a prompt naming `confer <id>`, its digest exists | Stop | one floor block closing `## Where this stands`; text above unchanged | test |
| 10.2 | 10.1 | Stop again | one block, never two | test |
| 10.3 | 10.1 | Stop again | the digest is byte-identical to after the first Stop | card 1790975613f676e0a7 |
| 10.4 | a tool call only read the digest | Stop | digest untouched | test |
| 10.5 | only `thread.md` exists; or neither | Stop | floor on `thread.md`; or no write | test |
| 11.1 | `.gitattributes` declares `filter=x`, `filter.x.clean` unset | Stop | no state commit; checkpoint says `NOT COMMITTED`; verdict names the filter | code |
| 12.1 | the clone has `user.signingkey`; or none | Stop | the state commit is signed; or unsigned | test |
| 12.2 | a new file under `state/global/items/` | Stop | it is in the state commit | test |
| 12.3 | nothing changed in the state repo | Stop | no commit, no push | code |
| 12.4 | signing fails | Stop | no unsigned commit; state staged; verdict `state-repo commit failed` | code |
| 12.5 | a new file outside `state/`, under 5 MB, no secret | Stop | it is in the second commit | card 1793161639e876a21f |
| 12.6 | a file over 5 MB; or a second commit the pre-commit scan refuses | Stop | not committed; the `state/` commit stands; the checkpoint names it, its reason and its clone | card 1793161639e876a21f |
| 12.7 | 12.6 | the next session on the same clone starts; or one on another clone | its continuity brief names the file and asks it to offer the user a resolution; or asks nothing | card 1793161639e876a21f |
| 13.1 | a push under 300 s ago from this clone | Stop | committed, not pushed | test |
| 13.2 | 13.1, the push stamp brought in by a pull | Stop | the window still holds | test |
| 13.3 | cloud, archivable, a push under 300 s ago | Stop | pushed | code |
| 13.4 | a pull that conflicts | Stop | rebase aborted, no rebase left in progress | test |
| 13.5 | cloud, the push fails | Stop | `not archivable: state-repo push failed` | test |
| 13.6 | local, the push fails | Stop | verdict unchanged; the next Stop in the window does not retry | test |
| 13.7 | an untracked file at a path the pull brings in | Stop | set aside, pulled, put back as a local change | test |
| 13.8 | files a killed run left set aside | Stop | put back where the path is still absent after the pull, else dropped | test |
| 14.1 | a session with no item, on a PR no open item is homed at | first Stop | one new item; its first log line `status=open` from this session | test |
| 14.2 | 14.1 | a later Stop that writes | it writes the same item; no second item is minted | test |
| 14.3 | a session that claimed an item with `work-item claim` | Stop | that item gets this session's line; nothing minted | test |
| 14.4 | a minted item, no hand-off | any Stop | no `status=ready` line from the hook | test |
| 14.5 | the session's branch has an open PR | Stop | the item carries `home=<owner/repo#n>` | test |
| 14.6 | a fresh session | first Stop | the minted item's brief is the prompt's first line; later Stops leave it unchanged | test |
| 14.7 | the store refuses the write, or `work-item` crashes | Stop | the state commit is made; exit 0 | test |
| 14.8 | a fresh session on a PR | first Stop | the item is in that Stop's state commit | test |
| 14.9 | the hook writes items and the duplicates are retired | Stop | no `pickup/` file, no claim-stamp call, no floor block, no `## Resume` carry | item 5 |
| 14.10 | an open item homed at the session's PR | Stop | that item gets this session's `stop` line; nothing minted | test |
| 14.13 | the item homed at the session's PR is done or closed | Stop | nothing written, nothing minted | test |
| 14.11 | no PR, no claimed item, no hand-off | Stop | no item; the checkpoint says why | test |
| ~~14.12~~ | ~~14.11, then the session writes a hand-off into its pickup item~~ | ~~the next Stop~~ | ~~one new item, its brief linking the checkpoint~~ | 9.12 |
| ~~14.14~~ | ~~a hand-off body and `status: taken`, as `handoff-start` leaves it~~ | ~~Stop~~ | ~~one new item, as 14.12~~ | 14.15 |
| 14.15 | the next session holds the hand-off's item, as `handoff-start` leaves it | Stop | that item is unchanged; nothing minted | test |
| 14.16 | an item homed at the PR a hand-off links | the hand-off is written | it goes onto that item; no second one | test |
| 14.17 | 14.16, and another session's hand-off about other work waits on that item | the hand-off is written | a new item; the waiting one is unchanged | test |
| 14.18 | a card the session filed itself, claimed, stopped on and released | the session hands off | a new item; the card is unchanged | test |
