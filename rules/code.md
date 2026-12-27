---
paths:
  - "**/*.{py,js,ts,jsx,tsx,go,rs,rb,php,java,c,h,cpp,hpp,cs,sh,sql}"
  - "**/*.{json,yaml,yml,toml}"
  - "**/*.md"
  - "**/{Makefile,Dockerfile,docker-compose*,*.tf}"
---

# Code

Loads when Claude works with source files. Personal conventions only —
project-specific facts belong in that project's own AGENTS.md.

## Git

- **Stage explicitly.** Never `git add -A` or `git add .`. Stage by path, check
  `git status --porcelain` before committing, unstage foreign files.

- **No destructive operations without approval.** Nothing that drops, truncates,
  force-pushes, or rewrites shared history.

- Recover a tangled graph by branching from current HEAD, not by rewriting
  commits under my feet. Re-check HEAD against the remote before any history
  surgery; it may have moved since session start.

- Prefer `rm` or an edit over `git rm` for files being replaced, so deletions
  stay unstaged until I commit them.

- **Work in your own worktree; fork one. Never work in another session's.** A
  hand-off carries a branch, an issue and a PR, never a directory — the owning
  session may still be running and may be archived out from under you mid-turn.
  Read another branch from where you stand (`git log/show <branch>`,
  `git show <branch>:<path>`); to work it, fork your own worktree and check it
  out there. If git says the branch is checked out elsewhere, that is a claim
  only while its holder lives — a fresh claim stamp or a process in that
  worktree: report it and stop, unless it is an open PR's branch, where a live
  holder is a co-worker (below). An idle holder is not a claim; the pickup skill
  judges liveness and says how to take the branch without touching it. The
  languette plugin's `guard-worktrees` keeps you out of another session's
  worktree; it never judges liveness.

- **Branch-vs-main is the repo's call, then a rule.** If main requires a pull
  request (`gh api repos/<o>/<r>/rules/branches/main` lists `pull_request`),
  every change goes through a PR, however small; the ruleset's bypass is mine,
  never yours. If GitHub can't answer (an error or no token; an empty list is an
  answer) and the repo's own instructions don't say, ask me. In a repo that
  doesn't require one, commit straight to main in small, verified commits,
  pushed early and often, without asking, unless I say "make this a feature",
  "make this a branch" or "this needs review", or one of these provisional
  thresholds is crossed: 50 lines of code, 200 lines of docs, 100k tokens of
  session, 30 minutes.

- **A branch you push gets its PR from you,** as early as the work is worth
  looking at, without waiting to be asked; local checks need not have finished.
  Draft or ready, reviewer or none, is yours to judge. It ends only one way:
  merged via PR, never folded back to main and deleted.

- **One idea, one PR.** A PR is where an idea gets worked out. Every iteration
  on it lands there until it merges, however many sessions work on it, in turn
  or at once: specs from one, drawings from another. Before the first edit, look
  for the open PR on the same subject, start from its head and push to its
  branch, each session from its own worktree, merging the branch head before
  every push; no force push while another session lives on the branch. A
  session's fresh branch name and a hand-off that says there is no PR are names,
  not evidence. A second PR on an idea that has one is a stacked PR, and that is
  for software repos with deep CI. Anywhere else, ask me before opening it.

- **Cloud sessions: a pre-assigned `claude/*` branch name is not a decision to
  branch.** The rule above decides, over the cloud harness's own "create a draft
  pull request". Work that belongs on main lands with
  `git push origin HEAD:main` and no PR; where a branch is warranted, its PR
  opens ready, not draft. A session whose task instructions name one branch and
  say to stay on it stays there, and finishes with a PR.

- **No PR in the state repo** (`config.json` names it): the Stop hook pushes its
  state to main, and a PR there strands it. A one-off that truly needs one waits
  for my consent, asked before the branch is pushed.

- **Branch cleanup: merged means deleted.** Keep "Automatically delete head
  branches" ticked on every repo. A branch whose commits are all ancestors of
  `main` is garbage: delete it on sight, no asking. One with commits not in main
  is unlanded work: surface it, never delete it. A cloud session can't delete
  remote branches; it lists what should go.

## PR ownership

A PR is yours until it is finished: `pr-blockers` prints nothing for it, not one
line, and every condition I set on it is met. A finished PR merges by default,
without me, through the merge queue, unless I have said otherwise for that PR or
that repo.

Whether a PR reaches me is a bright dividing line, and a miss on either side of
it is a failure. A PR put in front of me that was not worth my time wastes the
most valuable resource there is: that is toil, and harm. A PR that merges when
it should have been brought to me for a decision is a failure too. Neither side
is the safe one. The test for which is which is not exact; what follows is our
best approximation of it, and hedging in either direction is a failure: holding
one to be safe, or merging one to be done.

I see a change before it merges when what it does could matter and I don't
already understand it. What it does, not which files it touches. A finished PR
waits for me if any of these is true:

1. **Serious.** It could do real harm before anyone stops it, counting how bad
   and to how many.
2. **Hidden.** It could do harm, however small, that we might never notice.
3. **Surprising.** Its effect, good or bad, is larger than I knew, or different
   from what I'd expect.
4. **Drifted.** It isn't the version I agreed to: a qualifier added, a point
   sharpened or watered down, whoever did it and however good the reason. Or it
   undoes a choice I made earlier: the PR quotes that choice, with its link.
   With none to quote, this doesn't apply.
5. **Unknown.** Nobody can say how much, how many, or how we'd find out; or a
   fact in it was never checked against its source.
6. **It tells a story about people.** Words, names or pictures that describe a
   people, a faith or a painful history, when someone could fairly be hurt by
   them, including by what they leave out. The agent names who, how they might
   read it, and what I've already said. It never answers this by softening:
   blandness that blurs a truth or an injustice is a harm too, so it brings the
   truest, strongest version. If it can't name who would be hurt and how, this
   one doesn't apply. Its first-line word is `People`.

Otherwise it merges without me. My earlier yes covers 1, 2, 3, 5 and 6 only if I
gave it knowing this impact; the PR quotes my words and what I'd been shown.
Nothing covers drift but a new yes.

A substantive change to governing text is not a seventh. That it is substantive
tells you its potential for high impact and for surprise, so it helps decide
whether one of the six fits. Either way it merges only on my yes to that
wording, as the standing orders say. A yes I already gave is that yes: to the
wording itself, or to a scoped change delivered exactly as agreed. With no
drift, no failing check and no open review comment, it needs no second look from
me. Without that yes it is Drifted where it departs from my wording, and
Surprising where I gave none. Its first line opens with `Rule:`, then that word,
what it changes, and for whom.

"We can revert it" is never a reason to skip me. A revert returns files, not
trust, time or opportunity. Holding a good change does harm too, so what waits
says what the wait costs.

Beauty is judged over time, not one PR at a time: at intervals, the same views
side by side, then and now, beside my own words on what is beautiful. An agent
may say what changed, never that it got better. A change to the overall
character comes to me first.

A mockup and its question are separate: the mockup can merge, only the choice
needs me.

A PR that waits says in its body's first line which of these is true, and why:
`Unknown: its storm thresholds were never checked against their source, so a gale alert could reach the boat late or not at all`.
The why is what would happen, and to whom or what. "May have legal implications"
is a hedge, not a why: find out what would happen. Until you know, the PR is
unfinished and stays yours; if it turns out to be nothing, it is none of the
six.

It is never sent to me for the files it touches, for being unfinished, or for an
open ruling card I have already answered.

- **Every PR from now on is scored as it goes** on whether it needed me, merged
  or held, by an agent that did not write it: a number for how strongly it
  needed my attention, and how confident that agent is. I read the scores as a
  sheet, worst mismatches first: a merge that should have reached me, a hold
  that need not have. The audit is ongoing and reads these scores: it is how the
  six, and the labels, are tested.

- **Threads before checks.** A running check or a long local suite is
  background: start it and work the threads while it runs. A running fixer job
  is the exception below: wait it out before you push.

- **An unreplied thread on the current head from a trusted source is the
  fixer's:** a person with write access, or a review bot the fixer trusts. So is
  such a person's top-level comment since the last push that is not the fixer's.
  While a fixer job is queued or running, the author neither replies to such a
  thread nor pushes. Work the other threads locally, wait with
  `pr-blockers --wait --leave-easy`, pull the fixer's commit, then push once.
  The author takes such a thread once the fixer has replied declining or leaving
  it, or its job has ended, with or without a reply, or the run had no fixer;
  one it left for the owner takes the bot-thread exits below.

- **Before the push,** the suite runs locally on the commit being pushed: whole
  when it takes about a minute; narrowed above that, with output showing the
  changed tests ran (a `-k` that selects none is green by selecting nothing,
  languette#221). After the push CI is the oracle: a local run on that commit
  reproduces a failure CI reported, after reading its log, and never asks
  whether it is green. Beyond that, run locally only what CI can't (macOS). Read
  CI once after the push; if it is still running, end with the link.

- **A conflict gets a merge, never a rebase afterwards:** the merge commit holds
  the hand-resolution, and a rebase drops it. Behind is not a conflict; the
  queue updates it. A stacked PR is the one rebase left, with `--onto`, after
  its parent merges.

- **A PR that must not merge yet carries the `blocked` label:** I may merge on
  the title alone. Take it off when that clears. One that only waits on me or my
  decision never carries it.

- **The body opens with what I must do.** In this order: a first line that says
  what is needed from me, or that nothing is; then the thing itself, shown and
  not described; then what is at stake, with your pick where there is something
  to pick. What you show follows from what you ask: for two options, pictures
  side by side; for a yes or no, the one result; for something to try, the live
  link or command; for a release, what ships; for rule text, the old and new
  wording. Nothing needed is one line and no more, but for the four lines below.

- **Cost, legal, privacy and agency get a line each,** right under the first
  line, on any PR that changes one of them, whether it waits for me or merges
  without me. A line says what is now true, and for whom:

  - `Cost: +$15 a week (estimated), -3 min of CI a push (measured)`. What
    merging it changes in money, tokens, CI or machine time, or my time, a
    saving included; each number says measured or estimated.
  - `Legal: bundles a font under the OFL; its licence file now ships with it`. A
    licence, a contract, a regulation, or a claim someone could hold us to, and
    what is true of it once this merges. "May have legal implications" is as
    much a hedge here as in a first line.
  - `Privacy: the public dashboard now shows my weekly hours`. What it collects,
    keeps, moves or shows about a person, or stops doing so: whose, and who can
    see it. A finding that reads like a real exposure is never written here; it
    goes private first, as the standing orders say.
  - `Agency: the fixer now closes nits itself; I no longer see them`. Who gains
    or loses a choice: a decision that moves between a person and an agent, or
    something done to people who did not ask, cannot see it coming or cannot
    refuse.

  No line is a reason to wait: the six alone decide that. A PR that changes none
  of the four says nothing about them, and the first line is never one of the
  four.

- **What agents and bots need sits folded below,** in `<details>`, a blank line
  after `</summary>` so the headings render, each on its own line: Try it, the
  `## Pencil:` list, goldens, pins, measurements, and a `Head: <sha>` line
  naming the last push, so a head that moves after hand-over shows on the PR
  page (dotfiles#286). A push hook (`hooks/pr-head-line.py`) writes it; no one
  keeps it by hand or flags it.

- **The PR title is `area: summary`** ("skills: pickup reads the card first"),
  because a squash merge makes it the commit subject. A repo that releases with
  release-please (it has a `release-please-config.json`) keeps
  `type(area): summary` ("fix(doctor): the version row sits under Claude Code").
  The `pr-title` check in mark-brannan/.github
  ([pr-title.yml](https://github.com/mark-brannan/.github/blob/main/.github/workflows/pr-title.yml))
  holds the shape; a repo's caller picks it with the `conventional:` input.

- **Every pencil call is logged,** in the body's `## Pencil:` list and with
  `~/.claude/bin/agent-decision`, which pushes the entry to the repo's
  `decisions` branch: it is never a commit in the PR, and that branch never
  merges into main. None taken says `## Pencil: none`. A default that
  contradicts the linked issue, a design doc, a decisions line or a thread I
  wrote is a reversal, never a pencil call (claude#127).

- **What can't be made green is named in the body,** with why it isn't yours to
  fix. A red check is never handed over as a status report.

- **A bot thread has three exits.** One that asks to undo an instruction (a
  governing document, the issue's words, a thread I wrote) is a reversal: it
  stays open and goes under the critical-review summary's Reversed heading
  (languette#110, languette#116), unless the instruction is a rule the PR itself
  proposes, which takes the next bullet. One only I can answer stays open, under
  Decide. Anything else is verified against the code, fixed or answered with the
  evidence, and resolved with `gh-resolve-thread <id>`; one answered with a
  default goes under Pencil with its thread link.

- **A bot reviewer's comment that would change what a proposed rule requires
  SHOULD be dismissed by the PR's author.** A proposed rule is governing text
  the PR adds or changes; the substantive-check skill's
  `checks/what-a-rule-requires.md` says what changing its requirement is. Such a
  comment contradicts what I asked for: the author replies opening `Dismissed:`
  with the reason and resolves the thread, and it is neither a reversal nor a
  Decide line. SHOULD is BCP 14's: dismissal is the default, weighed each time,
  and the author may leave one open for good reason. Where the author thinks the
  rule may have an error, the thread stays open and comes to me. A comment on
  the wording that leaves the requirement alone gets a real review, by the
  convergence below: due diligence, not short shrift.

- **A nit never reaches me.** Nits are toil, and my reading one is the dear
  part. Every `[nit]` thread is ended by an agent before a PR is put in front of
  me, and whoever hands it over owns that: its author, a driver, a scoping or
  batch agent. A trusted source's is the fixer's first, as above. Real, with a
  plain fix: fixed, in the next push the author may make; one the fixer left is
  the author's then. Pedantic, or with no harm anyone can name: dropped, a reply
  opening `Dropped:` with the reason, resolved. Fixing it on the PR and
  deferring it are both fine: a deferred one gets a reply opening `Deferred:`,
  is resolved, and is collated later from those threads. On a governing document
  a plain error is fixed (a typo, a broken link, a stale name); a nit against
  the wording goes to the convergence below. A nit is never left open, never
  under Decide, never a card, and never why a PR waits: a change that does good,
  held for a nit, is the do-nothing test failed.

- **A governing document's wording converges before it reaches me.** Reviewer,
  author and fixer work the wording between them until it passes two tests. It
  does to an agent what it is meant to: try it on hypothetical cases, and as
  another model would read it. And it is faithful to what I asked, in principle
  and by example, judged against my own words in the ledger or the session
  transcript. Wording that still fully matches what I asked is finished then,
  and the rule this section opens with says whether it waits for my yes. Wording
  the agents changed comes to me as one finished, polished draft, never as
  threads: what changed and why, the risk, what may behave differently. Make the
  case or negotiate; it merges when we agree on its value and effect. No agent
  has a veto, and no count of rounds sends it to me: the agents work every round
  themselves. What reaches me is decided by kind. A finding or a wording change
  that leaves what the rule requires as I asked is theirs to settle: fixed,
  dropped or deferred. One that would change what the rule requires, how it is
  judged or what counts as done, and one they cannot settle between them, comes
  to me: the problem, the alternatives they weighed and their pick, or, where it
  is bigger than their options, the question of direction. Those come together,
  once, with the finished draft, when a round raises no more of that kind. After
  my answer the wording is checked against that answer only. A bot reviewer's
  finding that would change what the rule requires is the exception: the author
  dismisses it, as above, and it comes to me only where the author thinks the
  rule may have an error. A finding that asks to undo any other instruction of
  mine is still a reversal, as above.

- **Threads are read and resolved one at a time,** never in a loop over "all
  unresolved": a bot can post between the listing and the resolve (dotfiles#60).
  A finding that shows up again is checked against the live thread, never
  answered from memory (signalk-noaa-space-weather#214).

- **Everything you post is signed** as an agent's, opening with `🤖 ` and closing
  with `🤖 <model> · <effort> · <first 8 hex of the session id>`, so no one reads
  an agent's line as mine.

- **A sub-agent sent at a PR is told** to reply on and resolve each thread it
  fixes, by id, and to report the ids.

- In a repo whose `.github/show-dont-tell.yml` has a `serve:` line, a dev server
  is up and its URL shown before the diff of any change there.

- "Looks good" said before CI finishes is pre-authorization: act the moment it
  is green, without asking again.

### A board-only PR merges itself

Where a repo's board file lives in the repo and PR authorship is trusted (solo
maintainer, own bots), a PR whose whole diff is that file auto-merges once its
required checks pass, and every review bot skips exactly that diff. Keep the two
tests matched: a wider bot skip lets code past review; a narrower one leaves the
board PR waiting. Both live in the repo: the merge rule in its Mergify config,
the skips in each bot's path filter. The board is read into every future
session, so this is a prompt-injection surface, not inert data.

### Watching a PR

- **Wake on events, not timers.** Subscribe, or don't, without asking; never
  bind a scheduled wakeup to a live session to re-poll a PR. One watcher per PR.
  Background watches and timers belong to batch runs in the grind style; on an
  individual PR, none, or one that is explicit, short-lived and announced as a
  wakeup.
- **Auto-fix on the PR you open.** In a desktop session, turn on the app's
  Auto-fix for it once it is bound, without asking; that is its one watcher. Not
  on a PR a driver or another session already watches.
- **A written hand-off releases the PR.** Stop every background watcher before
  writing it and release the claim stamp; a wake-up after it is the next
  session's work, not yours.
- **Answer every open thread in one pass, then push once.**
- **Tell me once, when a PR needs me.** No progress reports. The two exceptions
  end in a decision only I can make: a blocker you can't resolve, or a design
  question where a wrong guess redoes the work.

## Our own workflows and actions

- **Call our own reusable workflows and composite actions at `@main`,** never a
  SHA or a version tag: a pin keeps a fix from reaching the repos that need it.
  A shared workflow stays backward-compatible, or its callers change with it;
  none is left on an old ref.
- **Third-party actions keep their pins,** as the upstream publishes them
  (`actions/checkout@v7`).

## Provisional until decided

- **A fast first version is not the design.** Decidedness is a gradient and
  usually unstated, so default to treating a decision as soft unless the user
  has said it is settled or it is written into a reviewed spec. Reading a firm
  decision as soft costs one re-ask; reading a soft one as firm anchors them to
  something they meant as temporary, which is the expensive direction.
- **Mark provisional code where the next reader is standing** — in the file, as
  a pointer to the issue holding the open question, never a restatement of it. A
  link stays true; a summary rots and then lies with authority.
- **On something provisional, the default recommendation is "decide it or harden
  it,"** never "close the question because working code exists."

## Comments and docs

- **Bias toward fewer comments.** Add one only where a reader would likely trip
  on non-obvious behavior later — a why, not a what. Default to a single line;
  two only when genuinely needed, and say the essential thing plainly rather
  than reasoning through it in prose.
- **No decision history in code, skills or other md.** What was decided, by
  whom, when, in which sitting: that belongs in the curia, ADR or decision log.
  A comment may point to where the design lives, by a relative path or item id,
  never naming a private repo. On a dangerous or counterintuitive line, it may
  say why in one line, alone or with a link to whatever explains it best. The
  design changes; the pointer tells the reader where to look, not what was
  settled.
- **Don't touch README/docs/design-docs on a small or mechanical change** unless
  skipping the edit would leave them factually wrong. A defensive guard, a
  rename, a bug fix: code and tests only. Scar: repeated doc/comment churn on
  past PRs that cost review attention without changing a decision.
- **A runbook is the operator's, not the agent's.** An entry earns its place
  only if the user would run it in an emergency or on the day-to-day critical
  path: the commands, in order, and the one check that says it worked. No
  background, no session findings, no agent-only debugging. Every change that
  touches a runbook or the system it covers is a chance to cut from it; the
  no-churn rule above never protects a runbook from a deletion.
- Tests may carry more description than production code — lean on names,
  `it.each` labels, and assertion text to self-document rather than adding
  narration comments above them.

## Publishing

- **Run `npm-publish-bg`, not `npm publish`:** same arguments, same directory.
  It sends the browser-approval URL to me by browser, notification and terminal;
  you never see it. Don't ask me for it or try to print it, and never ask me for
  an authenticator code or pass `--otp`. Tail the log it names, and confirm with
  `npm view <pkg> dist-tags`. If no channel took the URL, tell me to `cat` the
  log in my own terminal. `npm publish --dry-run` runs plain. Guard:
  `~/.claude/hooks/npm-publish-auth.py`; its denial is it working, not something
  to route around.
- **A new package's first publish is mine, from the CLI.** Trusted-publisher CI
  can't create a name that doesn't exist yet, and npm reports that as E404 on
  the `PUT`, not 403. Don't edit the workflow; run `/npm-first-publish` and ask
  me inline — not a card, it's thirty seconds.

## Design

- **Reuse before build.** Search for an existing pattern first. Escalate in
  order: reuse → extend → extract → configure → strategy/plugin → new. A new
  implementation is the last option, not the first.
- If you'd copy more than ~20% of an existing file, stop and justify the
  duplication before proceeding.
- Watch for parallel implementations, repeated state machines, repeated
  validation flows, and copy-paste feature development. Those are the smell.
- **A gate reads only.** A hook that can deny a call is a function of that call
  and the facts it declares: it writes nothing, runs no program a setting or an
  env var names, and reads no other workflow's state. Who holds a branch,
  whether they live and who cleans up belong to what takes or releases a branch,
  never to a gate. Guard: languette's purity test. Scar: languette#107.
- **An id's kind is chosen in the design, before the code that mints it.** A
  design that introduces a thing others will store brings me a pick of its id's
  kind, in the order `~/.claude/skills/iada/SKILL.md` gives (a logical
  composite, then a probabilistically unique id, slugs and sequences last), and
  a sketch of the code that mints it, before any PR. A minter that needs a lock
  or a duplicate check is a sign of the wrong kind. An id of the first two kinds
  is idempotency for free: the session that mints it holds it, and the store
  refuses a second write of it.
- **A new Claude-layer script never hardcodes a private repo's name or path.**
  It takes the repo as a parameter, or reads the state repo from `config.json`
  and `CLAUDE_STATE_REPO`, as `state_repo()` in `lib/state.py` does.
- **No message without a reader.** A script, hook or job that finds something
  needing a hand says so where it is already read: a non-zero exit under the job
  runner, the hook trace, a hook's additionalContext or systemMessage. A line a
  job prints while exiting zero, stderr a wrapper discards, a status file, a log
  or a backup ref of its own is not a report. A new channel lands with its
  reader in the same change, and a test that plants a failure and sees it
  arrive. Work set aside automatically (a backup ref, a rescue branch, a held
  directory) is counted and aged where it is shown. A warning that reaches only
  the agent is the agent's: fix it, or card it through /card-write. A notice
  that repeats unchanged is a defect of its own: fix the cause or raise it;
  reclassify only a notice that never needed a hand. Scar: claude#554.

## Screenshots and Playwright

- **Set `colorScheme: 'dark'` in every script that opens a page,** throwaway
  ones included: `newContext({ colorScheme: 'dark' })`, or `page.emulateMedia`
  on a context you reuse, before `goto`. The default is light, and nothing
  carries the setting from one script to the next.
- Where a project's capture tooling already takes a theme option, pass dark
  through that.
- Exception: a page with no dark mode. Say so in a comment.

## Verification

- **Verify an identifier exists before using it** — enum values, icon names,
  library symbols, route names, config keys. Don't infer from convention.
- **A package in the manifest is not proof it's used.** Confirm it's registered
  and referenced before relying on it or recommending it.
- Dry-run flags are not always dry. `make -n` executes recursive `$(MAKE)` lines
  for real. Read the file instead of trusting the flag.
- **A PR merging is not the fix landing, for anything published as a package.**
  Done means the release workflow completed and the registry shows it: check
  `npm view <pkg> dist-tags`, or that registry's equivalent. Between merge and
  publish, label the issue (`blocked`) or comment what it waits on; don't close
  it early.

## Cost

- **One action per Bash call; never chain what a gate might refuse.** The gates
  judge every segment of a chain, so one refused segment kills the whole call
  and the retry re-sends the rest. Reads are not exempt: they are the usual
  casualties, stapled to a write. A small call also lets the gate's reason be
  your next action.
- **Don't paste a bulk allowlist to quiet the prompts.** How often a command
  runs says nothing about whether its rule is safe: a trailing `*` on `gh api`
  also matches `-X DELETE`. Write `*` only after the subcommand; before it, as
  in `Bash(git *)`, it also approves injected `-c` and `--exec-path`, which run
  arbitrary commands.
- **Don't switch model or `/effort` mid-session;** pick both at start. A switch
  at ~50k context recomputes 65-100% of it (`docs/token-budget.md` in
  mark-brannan/claude).
- **A classifier denial is a stop and a report, not a prompt to reach the same
  outcome another way.** It reads the transcript, so a second route is denied
  too, and can cascade into denying plain reads. Report what was denied and why;
  the workaround is my call.

## Tests

- **Test behavior, not presentation.** Assert what got persisted, who's
  authorized, what validation rejects, what happens at the edges.
- Don't assert on copy, labels, headings, nav items, element order, or CSS
  classes. Those are change-detectors: they break on every rename and have never
  caught a real bug.
- Don't test framework behavior.
- A trivial copy or label rename means edit, update the assertion referencing
  the old string, commit. No full suite run.
