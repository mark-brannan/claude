# Claude Code runbook

Things to run. Hooks, cloud environments, PR workflows, and what to do when one
misbehaves. What the layer is and how it is laid out: [README.md](README.md).

## Where things are

**Cloud environments**

- [Create a cloud environment](#create-a-cloud-environment)
- [Attach the state repo to a running session](#attach-the-state-repo-to-a-running-session)
- [Add a file to the cloud seed](#add-a-file-to-the-cloud-seed)
- [Refresh the MCP connector deny list](#refresh-the-mcp-connector-deny-list)

**A real machine**

- [Set up a new machine](#set-up-a-new-machine)
- [Emergency: halt everything](#emergency-halt-everything)
- [Emergency: turn a guard off](#emergency-turn-a-guard-off)
- [Work without an agent](#work-without-an-agent)
- [Install the languette plugin](#install-the-languette-plugin)
- [Change what the metrics readouts show](#change-what-the-metrics-readouts-show)
- [Compare or turn off the friction shadow](#compare-or-turn-off-the-friction-shadow)
- [Check a repo's prose budgets](#check-a-repos-prose-budgets)
- [Prune stale Stop-hook salvage refs](#prune-stale-stop-hook-salvage-refs)
- [Prune stale worktrees](#prune-stale-worktrees)
- [Prune old session scratch dirs](#prune-old-session-scratch-dirs)
- [See what needs a hand](#see-what-needs-a-hand)
- See what is stuck at a permission dialog, and what languette denied:
  `~/.claude/bin/stall-report`
- [Open the metrics dashboard](#open-the-metrics-dashboard)
- Open the board page of cards, curia and reports:
  `~/.claude/bin/board-page ensure`; `stop` first after an update
- Audit which pull requests needed you: `~/.claude/bin/board-page ensure`, then
  http://localhost:8741/attention
- [See the backlog and what it would cost](#see-the-backlog-and-what-it-would-cost)
- [Read the pickup list](#read-the-pickup-list)
- [Bring the telemetry stack up or down](#bring-the-telemetry-stack-up-or-down)
- Restore edits clone-sync replaced: the
  `git -C <clone> checkout refs/clone-sync/<stamp> -- <files>` line it printed
- Drop clone-sync's backups in a clone:
  `git for-each-ref --format='%(refname)' refs/clone-sync | xargs -rn1 git update-ref -d`
- Push unpushed state-repo commits: `~/.claude/bin/state-push`; a scheduled job
  in dotfiles' `~/.config/jobs` runs it
- Reprice session records from local transcripts:
  `python3 ~/.claude/lib/claude_costing backfill`
- [Check a curia's roll is recording](#check-a-curias-roll-is-recording)
- List the pen decisions with no embedded or effective state, and overdue
  reviews: `~/.claude/bin/ledger-review` (`--json` for machines)

**GitHub repository**

- [Set up a new repo](#set-up-a-new-repo)
- [Set the auth token for the PR review workflows](#set-the-auth-token-for-the-pr-review-workflows)
- [Act on GitHub as the agent App](#act-on-github-as-the-agent-app)

**PRs**

- [Find the pull requests waiting on you](#find-the-pull-requests-waiting-on-you)
- List the review threads and PRs that need you, across the vended repos:
  `~/.claude/bin/review-subset`
- Count the week's fixer commits and signed rejections across the vended repos:
  `~/.claude/bin/fixer-audit` (`--write` files it under the state repo's
  `reports/`; `--json` for machines)
- See whether our prose is getting longer, and what could be cut:
  `~/.claude/bin/prose-drift` (`--write` files it under `reports/` too)
- Count a run's human touches per merged PR, the agent's writes that ran as you
  subtracted:
  `~/.claude/bin/touch-count --repo <owner/repo> --since <time> --until <time> [--session <id>]`
  (its header says what it cannot see)
- [Pick up what the CI fixer left](#pick-up-what-the-ci-fixer-left)
- [Sweep up the nits merged PRs left](#sweep-up-the-nits-merged-prs-left)
- [Audit the `awaiting-human` label](#audit-the-awaiting-human-label)
- [Find out which session holds a branch](#find-out-which-session-holds-a-branch)
- [Re-sign a PR's commits by hand](#re-sign-a-prs-commits-by-hand)
- [Waive the mixed-loops gate on a PR](#waive-the-mixed-loops-gate-on-a-pr)
- [Post a PR or issue comment from a file](#post-a-pr-or-issue-comment-from-a-file)

**Troubleshooting**

- [Notices stopped](#notices-stopped)
- [Session state went to `~/.claude/state/global`](#session-state-went-to-claudestateglobal)
- [A hook didn't fire in a cloud session](#a-hook-didnt-fire-in-a-cloud-session)
- [A cloud session is running an old rule](#a-cloud-session-is-running-an-old-rule)
- [A deleted hook keeps running](#a-deleted-hook-keeps-running)
- [PR checks fail immediately with an empty credential](#pr-checks-fail-immediately-with-an-empty-credential)

______________________________________________________________________

## Create a cloud environment

A Claude Code cloud environment configures exactly four things: **name, network
access, environment variables, and a setup script.** Repositories are *not* part
of the environment — they attach per session, as sources.

**1 — Setup script.** Paste the variant for the environment, verbatim, into
**every** environment — one with no seed looks fine until something is missing.

`Trusted` and `Full network access`:

```sh
git clone -q https://github.com/mark-brannan/claude \
  "$HOME/.local/share/claude-seed" 2>/dev/null
CLOUD_SESSION=1 sh "$HOME/.local/share/claude-seed/bin/cloud-session-setup.sh" || true
```

`Default (with tailscale)`: the contents of
[`cloud-session-setup-tailscale.sh`](bin/cloud-session-setup-tailscale.sh).

Re-paste only when that block or that file changes. A rule edited in this repo
reaches the next session on its own; `session-start-seed-refresh.py` re-runs the
seed at every SessionStart.

**2 — Sources.** Add **both**:

- `mark-brannan/claude` — carries `settings.json`, so any session started on
  this repo gets the hooks even with no user-scope settings at all.
- `mark-brannan/claude_prompts_scratch` — the private state repo. The continuity
  hooks read the board from it and write their state back to it. **The setup
  script cannot clone this**: a VM has no credentials for a private repo at
  setup time, and the GitHub proxy 403s any repo not attached. Without it the
  hooks still run but write to `~/.claude/state/global`, which dies with the
  container.

**3 — Network access.** Outbound HTTPS goes through the environment's proxy.
Leave it at whatever policy the other environments use unless a session actually
needs a host that is being blocked; widening it is a deliberate decision, not a
default.

**4 — Environment variables.** Nothing in this repo requires one. The two the
seed script reads are set inline by the paste blob (`CLOUD_SESSION=1`) or by the
harness (`CLAUDE_CODE_REMOTE=true`), so the field stays empty.

**Verify** on the next session: `session-start-continuity.py` prints a
`config: <channel>@<sha> (installed <timestamp>)` line, then the worklist brief.
A `config: DEGRADED` line means the installer never ran or didn't finish — see
[a deleted hook keeps running](#a-deleted-hook-keeps-running) for the same
`~/.claude/.sync-status.json` check. If it instead prints a "state repo NOT
available" notice, step 2 did not take — see
[attaching it to a running session](#attach-the-state-repo-to-a-running-session).

## Attach the state repo to a running session

Needed every cold session where `claude_prompts_scratch` was not attached as a
source. There is no environment setting that does this for you.

1. `mcp__Claude_Code_Remote__add_repo` with owner `mark-brannan`, repo
   `claude_prompts_scratch`, access `push`.
2. Clone it to `/workspace/claude_prompts_scratch` — a path `state_repo()` in
   `.claude/lib/state.py` already searches.

The places it searches are `state_repo.search` in `config.json`, after
`$CLAUDE_STATE_REPO`, which wins if the clone landed somewhere else. The repo's
name and owner are `state_repo.github` there too.

## Add a file to the cloud seed

Edit the `INSTALL` allowlist in `bin/cloud-session-setup.sh` — paths relative to
the repo root (which is `~/.claude`), one per line, copied to the same path
under `~/.claude`. Expand deliberately: every line lands in every cloud session.

```bash
$EDITOR bin/cloud-session-setup.sh
# the installer refuses on a real machine, so give the dry run a scratch HOME
# that holds the seed (claude-seed under .local/share)
HOME=$(mktemp -d) sh bin/cloud-session-setup.sh --dry-run
```

Two guards make expansion safe, and both will simply refuse rather than warn:

- `SKIP_GLOBS` hard-blocks `.gitconfig*`, `.gitignore` and anything sops-shaped
  even if added to `INSTALL` by mistake.
- The script refuses to run where `$HOME` is yadm-managed or `~/.claude` is a
  git checkout, and skips entirely unless `CLOUD_SESSION=1` or
  `CLAUDE_CODE_REMOTE=true`.

If the new file lives in a directory not already in `OWNED_DIRS`, decide whether
that directory is *wholly owned* by this script. Only wholly-owned leaf
directories go in `OWNED_DIRS` — the script links them into `$HOME` as a single
symlink to the staged release rather than mirroring them file by file;
`OWNED_NEVER` lists the shared ones that must never be linked that way.

**Every hook `settings.json` references must be in `INSTALL`, and so must every
library a hook loads (`lib-*.awk`).** The worktree, private-terms, GitHub-issue
and prose-budget-commit guards are not hooks here: the languette plugin carries
them (`guard-worktrees`, `guard-private-terms`, `guard-github-issues`,
`prose-budget-commit`). A convenience hook wired in settings but missing from
the seed is a silent no-op in every cloud session — its settings entry is
`[ -f ]`-guarded and ends in `|| true`, so it looks identical to a hook that ran
and found nothing to do. A gate hook (`guard-git-work-loss`,
`guard-recursive-delete`, `no-unsigned-push`) is the opposite: its entry denies
when the file is missing or crashes, so a seed gap there blocks every Bash call
with a message naming the hook. After editing either file, diff the two lists
(CI runs the same check):

```bash
{ grep -o 'hooks/[a-z-]*\.sh' settings.json
  grep -ho 'lib-[a-z-]*\.awk' hooks/*.sh | sed 's|^|hooks/|'; } | sort -u
sed -n '/^INSTALL=/,/^"$/p' bin/cloud-session-setup.sh | grep -v '^[A-Z_]*="'|grep hooks/
```

## Refresh the MCP connector deny list

Cloud sessions get claude.ai connectors delivered server-side, and their tool
schemas are the largest fixed cost in the context floor. Deny is **by name**, so
a connector added to the account later is not covered until this list is
refreshed.

1. Run the `ListConnectors` tool in a session to get the live list.
2. Server names are the connector's display name with spaces replaced by
   underscores.
3. Update the `DENY` array in `cloud-setup.sh`, and mirror any addition into
   `deniedMcpServers` in `.claude/settings.json`.

`cloud-setup.sh` merges rather than clobbers — an existing `settings.json` keeps
its other keys and its existing `deniedMcpServers` entries are unioned with the
new ones — and it degrades to a non-`jq` path when `jq` is absent.

```bash
sh cloud-setup.sh
jq '.deniedMcpServers | length' ~/.claude/settings.json
```

Note `disableClaudeAiConnectors` in `.claude/settings.json` does **not** do this
job: it governs the CLI's own auto-fetch path, not the server-side delivery
cloud sessions use. `deniedMcpServers` merges across all settings sources and
beats every allowlist.

## Set up a new machine

```bash
git clone https://github.com/mark-brannan/claude.git ~/.claude
```

```bash
git clone https://github.com/mark-brannan/claude_prompts_scratch.git ~/claude_prompts_scratch
```

```bash
claude plugin marketplace add mark-brannan/languette && claude plugin install languette@languette
```

```bash
~/.claude/bin/vale-install    # the wording check's Vale, checksum pinned
```

```bash
grep -q '.claude/bin' ~/.profile || printf '\nPATH="$HOME/.claude/bin:$PATH"\n' >> ~/.profile; export PATH="$HOME/.claude/bin:$PATH"
```

Verify: start a session. The first line printed is the worklist brief. No brief
→ [state repo not found](#session-state-went-to-claudestateglobal).

## Emergency: halt everything

Every agent on this machine frozen and every cord linked here pulled, from any
terminal:

```bash
~/.claude/bin/andon pull           # freeze: pause, snapshot, name what runs on, offer the hard stop; exit 1: a cord runs on, or none is linked
~/.claude/bin/andon pull --hard    # the same, then every cord stopped for real; exit 1: stop those by hand
~/.claude/bin/andon                # pulled or not, and what each cord sees; exit 1: a cord is broken, or none is linked
~/.claude/bin/andon reset          # yours alone: agents and machines may start again
```

Cords are the executables in `~/.config/andon/cords/`, one per machine, each
linked from the repo that owns it. Each answers `pause`, `status` and `stop`;
one with no `pause` runs on until `andon pull --hard`.

**When an agent pulls it.** A stop the user asks for, in any words, never waits.
An agent may also pull the cord unasked, against a bar weighted by cost. A pull
is always a high-cost event: every one brings a review of the pulling agent's
full session transcript, at least once, and a post-mortem with root-cause
analysis of the whole event, paid for in the user's time, toil and attention. So
an agent pulls unasked only when the harm it sees under way is serious enough to
be worth that cost, and when it is prepared to answer for the call, wrong pulls
included. That something might be risky is not that bar: the cord is for harm
under way, not a reflex to halt when unsure. Before it pulls unasked, the agent
writes the harm it sees and why that harm is worth the pull's cost in its
message text immediately before the pull call, so the post-mortem checks a claim
the agent committed to beforehand, not one reconstructed afterwards.

## Emergency: turn a guard off

A languette guard blocking a git command you mean to run:

```bash
claude plugin disable languette@languette
```

What each guard blocks and why:
[languette README](https://github.com/mark-brannan/languette#readme). Still
blocked → the gate is a hook in `settings.json`, not the plugin. Back on:
`claude plugin enable languette@languette`.

## Work without an agent

What to run by hand when there is no session to ask.

```bash
worklist                      # the board: decisions, click work, the queue
```

```bash
pickup-list                   # the hand-offs and cards ready to take, newest first
```

```bash
gh auth status || gh auth login    # most "403" and "could not resolve" errors are this
```

```bash
git -C ~/.claude pull --rebase --autostash && git -C ~/claude_prompts_scratch pull --rebase --autostash
```

## Install the languette plugin

The rm, footgun and stacked-base guards also come from the languette plugin,
alongside their copies in `~/.claude/hooks/`. `settings.json` enables it but
nothing installs it on a real machine; `cloud-session-setup.sh` does on a VM.

```bash
claude plugin marketplace add mark-brannan/languette
claude plugin install languette@languette
```

Verify. Don't skip this: while the copies run, a missing plugin changes nothing
you can see, because the copy denies in its place.

```bash
root=$(claude plugin list --json \
  | jq -r '.[] | select(.id == "languette@languette" and .scope == "user" and .enabled) | .installPath')
[ -n "$root" ] && echo "plugin loaded: $root" || echo "plugin ABSENT"
jq -n '{tool_name:"Bash",tool_input:{command:"git add -A"},cwd:env.HOME}' \
  | CLAUDE_PLUGIN_ROOT="$root" sh "$root/hooks/guard-git-work-loss.sh" \
  | jq -r .hookSpecificOutput.permissionDecisionReason
```

Loaded prints the install path, then a reason starting
``  `git add -A` is blocked ``. A reason starting `[dotfiles copy]` came from a
copy, not the plugin; `plugin ABSENT` or an error from `sh` means it is not
installed.

## Change what the metrics readouts show

Two readouts print session metrics: the **statusline row**, always on, and the
**event block**, shown at a question, a git event and session end. Each has its
own home: edit `lib-metrics-fmt.jq` for the row, `metrics_format.py` and
`metrics-live.py` for the block. An edit to the jq changes nothing in the block.

| File | What it owns |
| -- | -- |
| `session-metrics.jq` | the measurement — tokens, turns, decisions, time |
| `metrics-live.py` | writes the cache; prints the event block, up to four lines (`block()` sets their order) |
| `statusline-metrics.py` | prints the one-line statusline row |
| `lib-metrics-fmt.jq` | **the statusline row**: its fields and their order |
| `metrics_format.py` | **the event block's text fields**: dollars, tokens, the turn and sessions count, git state |

The decision count is measured, never alarmed: `metrics-live.py` has no decision
line on screen or to the model. The decisions-per-session-hour ratio (session
clock, first prompt to last) appears in exactly two places, the session-start
"Decision load, last 7 days" block and the Stop checkpoint's `- decision rate:`
line. Do not add it to the statusline or the event block. Verify:
`grep -c 'decision rate' ~/claude_prompts_scratch/state/global/log/auto/*/*.md | tail -3`
after a session with two or more prompts.

A decision is tagged `junk` in the session record when a non-retracted human
friction record lands within 30 transcript entries after it
(`session-metrics.jq`; self-reports do not count). `metrics-rollup.py` reports
`totals.junk`, `totals.junk_rate` and `totals.junk_by_day` (by session start
date). Test: `python3 hooks/metrics-junk.test.py`.

The row's fields are `env`, `cost`, `usd`, `dec`, `fric`, `blk`, `time`, `turns`
and `work` (plus `split`, unused). The block's last line is the turn, the
sessions typed in this hour, and git state; the row shows turns and tool calls
instead. Where both files define a field (`usd`, `turns`, `work`),
`metrics_format.test.py` holds the two to the same text.

**Hooks load from `$HOME/.claude/hooks/`, not from a clone.** Edit the file
under `$HOME`, or copy it there afterwards — a change made only in another
checkout of this repo will render nothing different and give no error.

Then verify — this is the step that matters, because **every call site ends in
`2>/dev/null`**. That is correct for a hook, since a broken format must never
break a session, but it means a jq syntax error looks exactly like "no metrics
yet":

```bash
metrics-preview.sh --fields
```

It runs the real scripts — not a copy of their jq — against your newest
transcript, and prints: the compile check, the two paths that must stay silent,
the event block for all three event types, the statusline row, each field with
its width, and a column ruler. Exit status is non-zero if any check fails, so it
also works as a pre-commit or CI step:

```bash
metrics-preview.sh --quiet
```

Silent and exit 0 when everything passes; prints only the failures otherwise.

The two silence checks are there because a regression in either is invisible
during a session rather than noisy: a leak on the `prompt` event turns the block
into model context instead of display, and a leak in the git-command filter runs
a transcript-wide jq pass after every `ls`.

Widths worth knowing: the block's header pads to 30 columns, and the desktop UI
prefixes **each line** with `PostToolUse:<tool> says:` — 50 characters on its
own for a long MCP tool name — then wraps around 75. `--fields` shows which
field is eating the budget when a line wraps.

## Compare or turn off the friction shadow

After each Stop, Haiku labels your new prompts for contradiction and
frustration, beside the regex's count. No readout or nag reads the labels.

```bash
python3 ~/.claude/hooks/friction-shadow.py --report      # regex against shadow, last 7 days
python3 ~/.claude/hooks/friction-shadow.py --report 30   # last 30
```

Off, on this machine, at once:

```bash
mkdir -p ~/.local/state/friction-shadow && touch ~/.local/state/friction-shadow/off   # rm it to turn it back on
```

A call already running ends within 14 seconds. Off everywhere: set
`friction_shadow.enabled` to `false` in `config.json`; live once it merges and
`~/.claude` syncs.

Verify: `--report` ends with `Off on this machine`.

## Check a repo's prose budgets

`prose-budget` reads `docs/budgets.json` (or `.prose-budgets.json`), walking up
from the current directory; a repo with neither is skipped. The commit hook runs
`--staged` and denies the commit on findings. `--base` is not yet wired into
this repository's CI — `ci.yml`'s `tool-tests` job only runs the engine's own
test suite — so a finding that a local commit lets through (`--file`, `--only`,
an uncommitted skip) has no CI backstop today.

```bash
prose-budget --tree                     # every tree rule, whole repo
prose-budget --staged                   # what the commit hook sees
prose-budget --base origin/main         # what CI sees for this branch
prose-budget --tree --file docs/x.md    # one file, as the edit hook does
```

Exit 0 is clean, 1 lists findings as `file:line: rule: message`, 2 is a bad
config. Cut the prose first; the config, never the engine, is where a limit that
is genuinely wrong gets changed (the `narration` message prints the hash to
grandfather).

A config change that weakens the guard — a cap raised, an exemption added, a
rule switched off — is itself a finding unless it is the only thing in the diff.
A raise MAY ride in the same PR as the work that needs it, with the reason in
the PR body; the `mixed-loops-ok` label, which the user SHOULD add, makes the
shared workflow pass `--allow-relax` (headroom still applies). Landing it alone
also passes:

```bash
git add docs/budgets.json && git commit          # nothing else staged
prose-budget --staged                            # "config: weakened, landing alone -- ..."
```

Staging anything beside it fails, and names what rode along:

```bash
prose-budget --base origin/main | grep ': config:'   # empty unless a weakening rode along
```

```bash
prose-budget --tree; echo "exit $?"     # 0, and one "OK" line
```

## Prune stale Stop-hook salvage refs

The Stop hook's salvage pushes `refs/heads/wip/<session-id>` to origin, and
nothing else deletes them. Run on a machine with the state repo checked out: the
checkpoint is how a ref is proven landed.

```bash
prune-wip-refs           # preview
prune-wip-refs --delete
```

Verify: exit 0 and a final `deleted N wip ref(s)` line; each deletion line
carries its undo. `prune-wip-refs --help` has the rules.

## Prune stale worktrees

A daily scheduled job (dotfiles' `~/.config/jobs`, installed by
`~/.local/bin/cron-jobs install`) removes every clean worktree whose commits are
on a remote, or on none for three days (its HEAD is saved under
`refs/archive/worktrees/` first), across all repos under `$HOME`, and drops
plugin entries for directories that are gone.

By hand: `prune-worktrees` previews, `prune-worktrees --delete` acts; each
removal line carries its undo.

Verify: `cron-jobs status` shows its last run at exit 0, today.

## Prune old session scratch dirs

A scheduled job runs `prune-scratch --delete` every six hours. It deletes Claude
Code's per-session scratch dirs untouched for 10 days, unless a process is
inside one or a git checkout in it holds uncommitted or unpushed work. Those it
holds, never deletes, and lists in `~/.local/state/prune-scratch/held.json`; a
session start names them.

Preview:

```bash
~/.claude/bin/prune-scratch
```

Verify: the summary line reads `would remove N session dir(s), SIZE; M held`,
and `cron-jobs status` shows the job's last run at exit 0.

## See what needs a hand

One list of what needs a hand on this machine; a session start counts it, the
`needs-a-hand` skill triages it.

```bash
~/.claude/bin/needs-a-hand             # local only, well under a second
~/.claude/bin/needs-a-hand --github    # also GitHub: tens of seconds
```

A job item's detail is in that job's log, `~/.local/state/jobs/NAME.log`.
First-seen dates live in `~/.local/state/needs-a-hand/items.json`.
`state repo: N pushes in a row failed` lists from the third failure and clears
itself when a push lands; run `~/.claude/bin/state-push` to try one now.

Verify: after the fix, the item is gone from the next run; an empty list prints
`needs a hand: nothing` and exits 0.

## Open the metrics dashboard

One page of charts from the state repo's metrics, the GitHub issue and PR
timestamps and the local transcripts. `metrics-db` builds one SQLite file;
`metrics-dashboard` renders it. Both write under the state repo's
`state/global/metrics/dashboard/`, which must be gitignored in that repo (the
file holds private issue titles and blocked-command text, and the Stop hook
commits `state/`); `metrics-db` refuses to write otherwise and exits 4.

```bash
metrics-db --quiet && metrics-dashboard    # warm: seconds; prints the page path
```

`--github` also re-pulls issues and PRs (about a minute cold, a few dozen API
calls). `--rescan-typing` rereads every transcript. The scan fills `typing` (one
row per transcript) and `typed_prompts` (one row per typed prompt, with its
timestamp) together, and replaces a transcript's rows whole when it changes. A
session with no transcript on this machine is counted from the state repo's
typed-words archive, which every machine adds to nightly, so another machine's
typing shows up a day late. A typed slash command counts as a touch; headless
sessions count in the sessions tile and are listed apart.

`--github` also collects the CI review checks' `headless-run` artifacts
(claude-review, claude-maxims, claude-arete: one row per check per run) from
every non-archived repo into
`metrics/headless-runs/<run id prefix>/ci-<run id>.jsonl`, incrementally (a run
already collected is skipped), because Actions expires artifacts after 90 days.
The dashboard's "CI review checks" section reads view `ci_checks` (deduped by
repo, run and check, trusted runs only): total, runs and mean per check, dollars
per week, and cuts by repo and model. The cost is `total_cost_usd` from the CLI,
not an estimate. Cold backfill: one list call per repo plus one download per
artifact, about 130 calls for 79 artifacts; warm, one call per repo. What every
headless run records, and who prices which kind: `docs/headless-run-costs.md`.

`--github` also lists, with a warning at the end of the run and in table
`unpriced_workflows`, every workflow that runs Claude (`claude-code-action`,
`claude -p`) and records no cost: neither the shared `headless-run-cost` action,
a `headless-run` upload nor a call of the shared `claude-review.yml`. One
contents listing per repo plus one fetch per workflow file whose blob sha is not
in `metrics/dashboard/workflow-verdicts.json`; warm, one call per repo. Exit
status is unchanged.

`--github` also reads the CI fixer's review-thread replies, with
`bin/fixer-audit`'s code, into table `fixer_threads`: the "CI fixer" section on
the Work landed tab. Only repos whose pull requests changed since the last run
are read. A new database fills over about three runs, and until then the page
names the repos still unread.

A scheduled job in dotfiles' `~/.config/jobs` rebuilds both every four hours,
and it is the only scheduled harvest of the CI artifacts before they expire.
`~/.local/bin/cron-jobs install` puts it on a machine.

Verify: `cron-jobs status` shows its last run at exit 0, and the page's header
shows a `built` time within the last four hours.

Without the job, harvest by hand well inside every 90 days (3m39s on NucBoxK12,
2026-11-06, mostly GitHub calls):

```bash
~/.claude/bin/metrics-db --github --quiet
```

`spend --refresh` does the same GitHub load and harvest of CI review artifacts,
so a grind walk's `spend --by pr --refresh` shows the CI cost of PRs opened
since the last scheduled run.

## See what is using the GitHub API quota

The metrics page's GitHub API tab: how near each hourly budget came to running
out, which tool spent it, and the heaviest hours. A budget running out now is
said at session start. For a reading this minute:

```bash
github-meter
```

`github-meter` runs every five minutes from dotfiles' `~/.config/jobs` and costs
no quota. The `gh` shim notes each call's tool and subcommand, never its
arguments, in `~/.local/state/github-limits/calls/`; both are local to the
machine and kept 100 days. A call that skips the shim (an MCP server, CI,
another machine) shows as "not seen on this machine". Thresholds are in
`lib/ghquota.py`.

Verify: `cron-jobs status` shows `github-meter` at exit 0.

## See the backlog and what it would cost

`backlog` prints what the agent's queue would cost now, without running a
survey; `backlog page` prints the whole board as one HTML page. The dashboard's
"Backlog" tab is the same page as of its build, and
`http://localhost:8740/backlog` is it live.

```bash
backlog                                  # --repo NAME keeps one repo
backlog page > "$TMPDIR/backlog.html"    # then open the file in a browser
```

The grades come from the last grind survey (`skills/grind/SKILL.md` §4), kept in
the state repo's `state/global/backlog/`, one file per survey. For each card the
latest survey that names it wins.

| Column | Means |
| -- | -- |
| worker sessions | the survey's guess, split evenly over the cards it covers; a closed card takes its part with it |
| cost | sessions times a low and a high rate per session, measured over 28 days; an unsized card counts at its own estimate |
| no price | cards with neither a size nor an estimate |
| changed since graded | cards whose log has a line newer than their grade |

The page opens on the grind backlog and what is blocked on you, cards and open
issues and pull requests together; click any number for its list, and a row to
read it. `/` searches, `j` and `k` move, and the address keeps the filters.

Breakdown groups the same items by what they are about: by project, by function
of the Claude layer, by kind of work, or by what the next step waits on, as rows
that open or as a map. The labels are a model's, kept in the state repo's
`state/global/backlog/topics/`; `map.json` there is the list it picks from, and
the place to rename or add an area. An item opened since the last run shows as
"Not labelled yet" until the next one. A run also marks a new card that repeats
an open item, and about once a week adds a category to `map.json` when items
that fit none have formed the same group twice. Take a name a run added out of
`map.json` and it stays out; the next run labels its items again. Nothing is renamed,
merged or closed:

```bash
backlog label --dry-run    # how many items, how many calls
backlog label              # about $0.04 a call of 45 items
backlog categories --dry-run    # the groups it sees now; about $0.01
```

Exit 1, and a note on the page, when the board could not be read.

## Bring the telemetry stack up or down

Claude Code sends metrics and events over OTLP gRPC to `localhost:4317`, the
exporter's default; the stack in home-automation's `telemetry/` folder receives
them. Prompts and tool details are not sent.

```bash
docker compose --project-directory ~/home-automation/telemetry up -d
docker compose --project-directory ~/home-automation/telemetry down    # data stays in the volumes
```

Verify, after one Claude session: the query returns at least one series.

```bash
curl -s 'http://localhost:8428/api/v1/series?match[]={__name__=~"claude_code[._].*"}'
```

On a machine pointing elsewhere, export `OTEL_EXPORTER_OTLP_ENDPOINT` in the
shell profile (dotfiles).

## Read the pickup list

```bash
pickup-list                  # top five, newest first, plus the docket count
pickup-list --all            # every ready item
pickup-list find <word>
```

To continue an item, `/pickup` in a new session, or `pickup-list take <id>` by
hand. A question for the user is a board card (`/card-write`); the user's words
in a curia sitting land in that curia's `roll.md`, by `curia-roll.py`.

Verify: `pickup-list` lists a session's hand-off as soon as it is written, and
`pickup-list show <id>` prints it.

## Check a curia's roll is recording

`curia-roll.py` runs on every prompt, queued ones included, and after every
AskUserQuestion dialog. When the session is named in a curia's `LIVE` file, it
appends the prompt verbatim to that curia's `roll.md` under a stamp heading. A
dialog becomes one entry of its free-text answers and typed notes; a picked
option label and a dismissal stay out, as do task notifications, other sessions'
messages and the app's worktree and fork notices. It skips a curia folder with
no `digest.md`: there `roll.md` is still the curated document, and appending
prompts would corrupt it. The hook prints nothing and always exits 0, so a roll
that silently stopped looks the same as one that works. Check the roll itself:

```bash
d="$(python3 ~/.claude/lib/state.py state_dir)/curia/<id>"
cat "$d/LIVE"; ls "$d/digest.md"
tail -n 8 "$d/roll.md"
```

Verify: the last `### <stamp>` heading is the time of the prompt just sent
(`20261002t054107z`: UTC date and time, no separators, lower-case `t` and `z`;
GitHub anchors it as `#20261002t054107z`), and the fenced text beneath it is
that prompt. After a dialog answered in your own words, the last entry is those
words alone, one blank line between answers. No entry means one of four things:
the hook is not wired for that event
(`jq '.hooks.PostToolUse[] | select(.matcher=="AskUserQuestion")' ~/.claude/settings.json`
prints nothing), the session id in `LIVE` is not this one, `digest.md` is
missing, or `~/.claude/hooks/curia-roll.py` is absent (`dotsync`).

## Set up a new repo

`NAME` is the new repository. Steps marked **you** need your own login.

1. **You:** create the repository. If the agent App or Mergify is limited to
   selected repositories, add it: <https://github.com/settings/installations>

2. Add `NAME` to `.local/share/vended-repos.txt` in dotfiles, by PR.

3. Open the first PR in `NAME`, with the files
   [crankenstein#2](https://github.com/mark-brannan/crankenstein/pull/2) added,
   plus `LICENSE`, `SECURITY.md`, `AGENTS.md` and `CLAUDE.md`. A private repo
   takes no `.github/workflows/`, and skips step 4.

4. **You:** set the Actions secrets:

   ```bash
   ~/.claude/bin/vend-secrets --repo NAME
   ```

   A repo that releases with release-please also needs
   `~/.local/bin/repo_release_please_app_vars.sh`.

5. Create the labels on every listed repo:

   ```bash
   sh ~/.claude/bin/create-pr-labels.sh
   ```

6. Once the first PR has merged, see what is left:

   ```bash
   ~/.claude/bin/repo-setup-check NAME
   ```

7. **You:** run the commands it prints, in order (CodeQL goes on before the
   ruleset requires its results).

Done when `repo-setup-check NAME` shows no gaps.

Coverage becomes a gap once `NAME` has tests. To go without it, keep the job
that calls `coverage.yml` and give it `if: false`.

## Set the auth token for the PR review workflows

`claude-code-review.yml` runs on every PR via
`anthropics/claude-code-action@v1`, authenticating through the
`claude_code_oauth_token` input, which reads the `CLAUDE_CODE_OAUTH_TOKEN`
secret. The OAuth token bills against a Claude subscription rather than metered
API credit.

This is a **GitHub repo secret, not a sops secret.** Nothing about it lives in
this repo: `secrets/`, `.sops.yaml` and the bootstrap are not involved. It is
set once per repository, and no machine setup does it for you.

**1 — Mint the token.** From Claude Code on a machine already logged in:

```bash
claude setup-token
```

It prints a long-lived token tied to your subscription. It is not an API key and
will not work in `ANTHROPIC_API_KEY`.

**2 — Set it.** Never paste a token onto the command line — it lands in shell
history. Let `gh` prompt, or pipe it in:

```bash
gh secret set CLAUDE_CODE_OAUTH_TOKEN --repo mark-brannan/dotfiles
# reads from the prompt; nothing is echoed, nothing is stored locally
```

Without `gh`: the repo's Settings → Secrets and variables → Actions → New
repository secret. Name it exactly `CLAUDE_CODE_OAUTH_TOKEN`.

**3 — Verify.** `gh` never prints a secret's value, so the only proof is that
the name exists and that a run goes green:

```bash
gh secret list --repo mark-brannan/dotfiles     # the name, with a set date
```

Then re-run the failed checks on any open PR. **Setting a secret does not
retroactively rerun anything** — a PR that failed before it existed stays red
until something kicks it:

```bash
gh run list --repo mark-brannan/dotfiles --limit 5
gh run rerun <run-id> --failed --repo mark-brannan/dotfiles
```

`review` should now complete and comment on the PR.

The token expires. When `review` starts failing on PRs that used to pass and
nothing about the workflow changed, re-run `claude setup-token` and set the
secret again — same procedure, no other cleanup.

This repo is public. Actions secrets are not exposed to workflows triggered by
forked PRs, so this is safe under the current setup — true here because only the
owner pushes.

CodeRabbit is configured by `.coderabbit.yaml` and authenticates as a GitHub
App. It needs no secret, so none of this affects it.

## Act on GitHub as the agent App

In a Claude Code session, what agents post on GitHub is authored by the
`mark-brannan-agent` App, not by you, so you can approve their PRs. Shells you
type in are untouched.

| Call | Runs as |
| -- | -- |
| `gh ...` in a session (hooks and headless runs too) | the App, through `bin/gh-agent` |
| `gh api user`, `gh auth ...`, `gh pr merge` | you: who you are, your credentials and a merge by hand; an agent merges through `prt queue`, as the App |
| GitHub MCP server | the App, through `bin/github-mcp-headers` |
| `git push` | you |
| one command with `AGENT_BOT_OFF=$$` on it, once you approve it | you |
| anything outside a session | you |

`bin/gh` is the router. No App secret, or a failed mint, fails the call with a
`gh-agent:` message; it never falls back to you. A `GH_TOKEN` of yours that a
session inherited is replaced by the App's. Mergify refuses the App's commands
(it lacks write access), so `pr-label-audit` posts `@mergifyio` comments with
`AGENT_BOT_OFF=$$`.

A `gh` that isn't the router fails in a session, saying to run `gh auth login`;
don't: the session hides your login, and the router and the `git` credential
helper in `settings.json` give it back for the calls that are yours.

Each machine needs the App secret at `~/.config/secrets/agent-bot.env` and
`~/.claude/bin` first on the PATH the Claude app starts sessions with (dotfiles'
`.zprofile`). Apply on a Mac: `yadm status` shows no ` M .zprofile` (if it does,
`yadm checkout -- .zprofile`), then quit and relaunch the Claude app. Check, in
a session: `~/.claude/bin/self-check`; its `gh for agents` row reads `OK`, or
`FAIL` naming the `gh` in the way and the fix.

Which identity is live:

```bash
gh api /installation/repositories --jq .total_count   # a number: gh is the App; 403: it is you
gh-agent --login                                      # the App's login: mark-brannan-agent[bot]
gh pr view <n> --json author --jq .author.login       # app/mark-brannan-agent on an agent's PR
```

Turn it off for one command: `AGENT_BOT_OFF=$$ gh ...`, which asks you first.
There is no switch for a whole session. The App's setup and undo:
`gh-agent --agent-help`.

## Find the pull requests waiting on you

| View | What it lists |
| -- | -- |
| https://github.com/pulls/reviews | The ones that are your turn |
| https://github.com/pulls?q=is%3Apr+is%3Aopen+archived%3Afalse+user%3Amark-brannan+sort%3Aupdated-desc | Every open one, in every repo you own |

`prt requests` keeps the first true. It also puts a pull request nobody is on
onto the agents' queue, and the one thing only you can do onto your click work.
Your own pull requests never show there, since GitHub lets nobody review their
own: they are under "Authored by me".

Bring it up to date now, or see what it would change:

```bash
~/.claude/bin/prt requests             # every repo; add owner/repo#n for one
~/.claude/bin/prt requests --dry-run
```

To take one off the list yourself, review it or remove yourself as reviewer: it
stays off until a new commit lands and it is still your turn.

## Pick up what the CI fixer left

A review thread the CI fixer answers "Left for the author" is never taken by the
fixer again. The `prt-sweep` job starts a background `/prt` session on those
pull requests, and only when one of them has work an agent can do.

```bash
~/.claude/bin/prt --left --dry-run     # which pull requests, and each one's next step
~/.claude/bin/prt-sweep --dry-run      # what the job would start
~/.claude/bin/prt-sweep                # start it now
```

It worked when the session named `prt sweep <time>` shows in Desktop or at
https://claude.ai/code and the next `prt --left --dry-run` lists fewer. Its
spend is under `limits.prt` in `config.json`.

## Sweep up the nits merged PRs left

Resolve any `[nit]` thread to unblock a pull request, with or without a reply:
once it merges, the sweep finds the nit, fixes it if it still holds, and opens a
pull request that goes through normal review. To have one left alone, reply
`Dropped:` and why.

```bash
~/.claude/bin/nit-sweep --list          # what is waiting, per repo; changes nothing
~/.claude/bin/nit-sweep --watch         # the hourly job: fix only where enough wait
~/.claude/bin/nit-sweep searoom         # fix one repo's; no name is every repo
```

It worked when the pull requests it prints are open and the next `--list` shows
that repo with none to fix. Its caps are `limits.nit_sweep` in `config.json`.

## Audit the `awaiting-human` label

The search above only finds pull requests the label *reached*. Two silent
failures keep it away: a repository that never defined the label (Mergify's
label action is then a no-op and reports nothing), and a repository with no
`ci-gate / gate` check (the rule never matches). Both look exactly like "no work
waiting". Run the audit to tell them apart.

```bash
~/dotfiles/.local/bin/pr-label-audit
```

Read-only by default — it reports, it never labels, pushes or merges. Override
the account with `PR_LABEL_AUDIT_OWNER=<owner>`. Three flags, combinable:

| Flag | What it does |
| -- | -- |
| `--json` | One JSON object per open PR (mergeable, labels, head sha, unresolved threads, failing checks, and the `section` it fell in), then one `repos_base_red` object. With `--pr` that fleet-wide object is omitted |
| `--pr owner/repo#n` | The same report for one pull request, text or `--json`. Drafts print a note on stderr and nothing else |
| `--refresh` | The one write: posts `@mergifyio refresh` on every PR in the two "label disagrees with reality" sections below. Skips a PR whose last comment is already that, from this account, within 24h |

It prints up to seven diagnostic sections, each with its own fix, and then
`## Your turn` with the pull requests that really are yours:

| Section | What to do |
| -- | -- |
| Repositories whose labels could not be read | The lookup failed — neither confirmed missing nor present. Re-run; if it persists, `gh auth status`, or the repo was renamed/archived. Do **not** create the label on the strength of this |
| Repositories that do not define the label | `gh label create awaiting-human -R mark-brannan/<repo> -d "Green and thread-free: it is your turn"` — the command is in the output |
| No `ci-gate / gate` check | Adopt the reusable ci-gate workflow, or accept that those PRs are manual |
| Gated, unlabelled | Hand each to a session to finish; nothing updates them meanwhile |
| Green and thread-free but NOT labelled | Re-run with `--refresh` first. If it stays, the Mergify rule itself is broken — read `mark-brannan/.github`'s `.mergify.yml` |
| Labelled but no longer green | The toggle hasn't caught up: re-run with `--refresh`, and re-check before treating it as your turn |

Verify:

```bash
~/dotfiles/.local/bin/pr-label-audit | grep '^## '
```

Every run ends with a `## Your turn (N)` line, so that line alone means the
audit completed and found nothing wrong — not that it failed. A run that prints
nothing, or exits non-zero with `the GitHub query failed`, is a credential or
rate-limit problem: check `gh auth status`. An empty section is omitted rather
than printed empty, so the heading count varies by day.

The audit refuses rather than under-reports: it follows the search cursor, and
if the account ever exceeds GitHub search's 1000-result ceiling it exits
non-zero with `more than 1000 open pull requests` instead of printing a
truncated report that looks complete.

## Find out which session holds a branch

Every session that opens on a branch with a PR or a pointer issue stamps that
card with a claim — session id, branch, an opaque machine token and the UTC time
of the claim. `git worktree list` only sees this machine; the stamp is what a
second machine can read.

From a checkout of the branch:

```bash
~/.claude/hooks/claim-stamp.py read -C .
```

One line per claim: `live` or `stale`, the session, the machine, the age, the
card. `live` means assume the other session is still working — don't push to the
branch. `stale` means the session let go without releasing it; the next `claim`
on that card deletes it, so there is nothing to clean up by hand. `free` means
the card carries no claim at all. `no card` means the branch has no PR and no
pointer issue, so there is nowhere to stamp: `branch-home-gate.py` will say the
same thing at the end of the session.

Fleet-wide, the `claimed` label is the cheap filter — `pr-label-audit --json`
reports it per PR. The first claim on a repo creates the label (the issues
endpoint creates a label it is asked for), so a repo where it never appears is
one where no session has ever claimed a card, not one missing setup.

Verify the whole loop by hand: open a second session on the same branch and it
prints a warning naming the first at start-up; `/wrapup` the first and
`claim-stamp.py read -C .` no longer lists it.

## Re-sign a PR's commits by hand

A PR blocked on unsigned commits ("Commits must have verified signatures"), on
the machine that holds the signing key. Name the PR; no checkout needed:

```bash
sign-commits owner/repo#n --dry-run
```

It fetches, prints the branch's facts (ahead, behind, conflicts, unsigned,
merges) and the one command `branch_brief` recommends. When that is a signing
rebase or amend, run it for real:

```bash
sign-commits owner/repo#n
```

That runs the command and `git push --force-with-lease`. Anything else the brief
recommends (a conflict, a hand-resolved merge, no key here) it prints and leaves
alone, exit 1; do that step by hand. It worked when `pr-blockers <owner/repo#n>`
no longer names an unsigned commit.

A commit can be signed and still refused (a key GitHub does not hold, an author
email no account owns). The brief counts it as signed, so `sign-commits` names
each such commit with its remedy and exits 1; do that step by hand.

## Waive the mixed-loops gate on a PR

`mixed-loops-ok` lets a design document and the implementation it governs land
in one PR (`.github/workflows/mixed-loops-guard.yml`). Human-applied: the
languette plugin's `guard-bypass-labels` blocks a session from adding it by `gh`
or MCP.

A design file whose change is mechanical (an image, format only, a rename the
code makes too) does not count, and the log says so: `neutral: <path> (<rule>)`.
Read that before reaching for the label.

```bash
gh pr edit <PR#> --repo mark-brannan/dotfiles --add-label mixed-loops-ok
```

Verify: the `mixed-loops` check on the PR reruns green and its log ends
`allowed by the mixed-loops-ok label`.

If it fails with `'mixed-loops-ok' not found`, create the label once:

```bash
gh label create mixed-loops-ok --repo mark-brannan/dotfiles --color BFD4F2 --description "Human waiver: design and implementation may land in this one PR"
```

## Post a PR or issue comment from a file

Write the body into the session scratchpad (or `$RUNNER_TEMP` in CI), then:

```bash
post-comment pr 42 --repo owner/name --body-file <scratchpad>/comment.md
```

It runs with no dialog. It takes a body file only from a scratchpad, at most
65536 characters, and has the languette guards judge the equivalent
`gh pr comment --body-file` call before it posts; a refusal prints the guard's
reason and posts nothing. `issue` in place of `pr` comments on an issue;
`--marker <text>` edits the newest own comment holding that text instead. The
rules are in the script's header.

______________________________________________________________________

## Notices stopped

The statusline row, the event block or a hook's notes went quiet, or show stale
numbers. In the session, or in any terminal with the session id (bare, it lists
the newest):

```bash
~/.claude/bin/self-check
```

One table: the live `~/.claude` clone's branch and sha against `origin/main`,
its dirty files, this session's hook records by event and the last one, the
metrics cache's last event, and the metrics hook run by hand on this session's
transcript with its stderr kept. Exit 1 when any row is `FAIL`.

- `live ~/.claude` FAIL → the clone is off `main` or behind it, so no fix has
  reached the hooks. `git -C ~/.claude reflog -10` says how it got there;
  `git -C ~/.claude checkout main && git -C ~/.claude pull --ff-only` puts it
  back.
- `metrics hook by hand` FAIL → its stderr is the bug; every wiring hides it.
- `hook records` FAIL → nothing is wired; see
  [A hook didn't fire in a cloud session](#a-hook-didnt-fire-in-a-cloud-session).

Verify: a second `self-check` shows every row `OK` or `WARN`.

## Session state went to `~/.claude/state/global`

`claude_prompts_scratch` is not checked out where `state_repo()` looks, so the
hooks degraded to a local, unpushed directory. On a cloud session it dies with
the container.

```bash
ls -d /workspace/claude_prompts_scratch/.git ~/claude_prompts_scratch/.git 2>/dev/null
```

Cloud session: [attach it](#attach-the-state-repo-to-a-running-session). Real
machine: clone it to one of the searched paths, or export
`CLAUDE_STATE_REPO=/path/to/it`. Anything already written to
`~/.claude/state/global` can be copied across by hand; nothing does that for
you.

## A hook didn't fire in a cloud session

Check in this order:

```bash
ls ~/.claude/hooks/                              # did the seed run at all?
grep -n 'the-hook-name' ~/.claude/settings.json  # is it wired?
```

- Nothing in `~/.claude/hooks/` → the setup script did not run. The seed skips
  entirely unless `CLOUD_SESSION=1` or `CLAUDE_CODE_REMOTE=true`, so a paste
  blob missing the `CLOUD_SESSION=1` prefix is a silent no-op.
- Wired in settings but absent from `~/.claude/hooks/` → it is not in `INSTALL`.
  See [adding a file to the seed](#add-a-file-to-the-cloud-seed). This is the
  common one, and it is silent by design.
- Present and wired → run it by hand (`bash ~/.claude/hooks/<name>.sh`). A
  convenience hook's settings entry ends in `|| true` and most redirect stderr,
  so one that errors every time looks identical to one that is not wired. A gate
  hook that errors denies every Bash call instead and says so.

The seed is not the only path that works: a repo carrying its own
`.claude/settings.json` gets its project settings loaded in a cloud session even
with no user-scope settings at all. What the seed buys is the *other* repos.

## A cloud session is running an old rule

The seed checkouts at `~/.local/share/claude-seed` are a real clone, so ask
them:

```bash
git -C ~/.local/share/claude-seed log --oneline -1
```

Behind `origin/main` means the refresh is not running. Either the container
predates it — `ls ~/.claude/hooks/session-start-seed-refresh.*` — or the pull
failed, which the installer reports rather than swallowing:
`CLOUD_SESSION=1 sh ~/.local/share/claude-seed/bin/cloud-session-setup.sh`
prints the reason. A blocked proxy leaves the last-known-good seed in place on
purpose; that is a stale session, not a broken one.

## A deleted hook keeps running

`~/.claude/hooks` is a symlink to `~/.claude-config/current/hooks` (and `rules`,
`bin` and `lib` the same), so a file dropped from `INSTALL` simply isn't in the
next staged release — there is no separate prune step to fall out of sync,
unlike the per-file-copy design this replaced. If a stale hook is still running,
check first that its directory is actually in `OWNED_DIRS` in
`bin/cloud-session-setup.sh` — a file outside those directories is linked
individually and a rename can leave the old name behind:

```bash
ls -la ~/.claude/hooks   # should be a symlink -> ~/.claude-config/current/hooks
cat ~/.claude/.sync-status.json   # sha/installed_at of what's actually live
```

If the symlink target is stale (points at a release dir other than
`~/.claude-config/current`'s own target, or is missing), re-run the installer:
`CLOUD_SESSION=1 sh ~/.local/share/claude-seed/bin/cloud-session-setup.sh`. If
the hook's directory isn't in `OWNED_DIRS` at all, add it there — that's the
structural fix, not a one-off `rm`.

## PR checks fail immediately with an empty credential

A check goes red about 30 seconds in, on every PR, including ones that change
nothing relevant. The tell is in the job log's env group:

```bash
gh run view <run-id> --repo mark-brannan/dotfiles --log \
  | grep -i 'CLAUDE_CODE_OAUTH_TOKEN'
```

A name with nothing after it means that repository secret is unset or empty —
the workflow is fine, the credential is missing. Then
[set it](#set-the-auth-token-for-the-pr-review-workflows) and rerun the failed
jobs; a secret does not apply retroactively.

Not this if the failure comes minutes in rather than seconds — that is a real
finding, a rate limit, or an expired token, not a missing one.
