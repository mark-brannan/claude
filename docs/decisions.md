# Decisions

Decisions on how this layer works, one line each, newest first. Every line is
the maintainer's unless it says otherwise; each "because" is the agent's
derivation of the reason from the question and the evidence, not the
maintainer's words.

- 2027-01-01 — a pull request may mix rule text and code without a label, its
  body saying which rule text changes, and the mixed-loops workflow is disabled,
  not deleted, for now, because over three months the check mostly cost a wait
  for a label that was then added
  ([claude#897](https://github.com/mark-brannan/claude/pull/897),
  [standing orders](../CLAUDE.md#double-loop-learning)).

- 2026-12-30 — the skills, hooks and rules here (current thinking): they stay
  folders in this one repo, with no split into plugins for now, because a plugin
  cannot carry the standing orders, the rules files or most settings, so this
  repo and its cloud setup would remain beside any plugin
  ([the maintainer's earlier words, 2026-10-03](https://github.com/mark-brannan/claude_prompts_scratch/blob/fe6477c1f8283021a612d868c8e966c599104051/state/global/curia/dotfiles-split/roll.md#20261003t030503z),
  [October findings](https://github.com/mark-brannan/claude_prompts_scratch/blob/bd6f5ac75c7485b1dbc4ae61ca21fd0e1b872f84/state/global/curia/dotfiles-split/inputs/2026-10-03-bin-tooling-and-plugin-inventory.md),
  [config sync, alternatives](config-sync-strategy.md#8-alternatives-considered),
  [dotfiles#358](https://github.com/mark-brannan/dotfiles/issues/358)).

- 2026-12-26 — a grind order has one budget over every machine that works it, in
  place of a share set per machine, because each machine prices only its own
  transcripts, so what a driver on another machine spent went uncounted
  ([the maintainer's words](https://github.com/mark-brannan/claude_prompts_scratch/blob/0d040000390f9b7dda5106dadccf70a0de4baa01/state/global/grind/2026-12-26-multi-box-prep.md),
  [claude#744](https://github.com/mark-brannan/claude/pull/744),
  [distributed grind](distributed-grind.md)).

- 2026-12-22 — agent-written cards in a grind (current thinking): a card an
  agent wrote runs in a grind like any other, and a card or a worker's decision
  is held only for one of the six reasons a finished PR waits, which replaces
  the 2026-12-17 line on agent-written cards, because that run went wrong on an
  id taken for a choice a revert undoes, whoever wrote the card
  ([claude#706](https://github.com/mark-brannan/claude/pull/706),
  [PR ownership](../rules/code.md#pr-ownership),
  [distributed grind](distributed-grind.md)).

- 2026-12-22 — a half-done grind child taken over by another machine is resumed
  from its branch, not sent back to the survey, which narrows the 2026-12-17
  line on pre-built plans, because a takeover continues the first holder's work,
  which a recheck could orphan
  ([claude#706](https://github.com/mark-brannan/claude/pull/706),
  [distributed grind](distributed-grind.md)).

- 2026-12-20 — a merge from a grind child's own plan does not count as its
  grading source moving, which narrows the 2026-12-17 line on pre-built plans,
  because the plan's order already allowed for it and a series on one file would
  otherwise land one child per batch
  ([claude#664](https://github.com/mark-brannan/claude/pull/664),
  [distributed grind](distributed-grind.md)).

- 2026-12-20 — a finished PR merges by default, and reaches the maintainer only
  with a choice their words do not settle (money, risk, legal and people among
  them), a change to what a rule requires, a guard getting looser, or a release,
  labelled with which it is and why; a repo with a merge rule of its own keeps
  it (space-weather's,
  [claude#585](https://github.com/mark-brannan/claude/pull/585)), because PRs
  waited on the maintainer for the files they touched
  ([PR ownership](../rules/code.md#pr-ownership),
  [claude#657](https://github.com/mark-brannan/claude/pull/657)).

- 2026-12-20 — every PR from now on is scored as it goes, with a confidence, on
  whether it needed the maintainer's attention, and the scores are audited,
  because a default to merge is safe only while its misses are seen
  ([claude#657](https://github.com/mark-brannan/claude/pull/657)).

- 2026-12-17 — work-item id: each item's id is made once, by its creator, and
  held, and the store refuses a second write of the same id; the same-second
  idempotency row goes, because with random hex two creates in one
  session-second get two ids ([spec](work-item-id.md),
  [claude#639](https://github.com/mark-brannan/claude/pull/639)).

- 2026-12-17 — work-item id: epoch seconds, then the creating session's eight
  hex, then four random hex from `secrets`, no separator
  (`179747328267be36257a62`); recognition accepts every id ever issued, because
  the session hex already separates sessions and random hex separate one
  session's back-to-back creates where clock digits would not
  ([spec](work-item-id.md),
  [claude#256](https://github.com/mark-brannan/claude/pull/256#discussion_r4347279513)).

- 2026-12-17 — identifiers: checking that a string is a valid id is allowed; no
  invariant or business logic draws a meaning from an id; every identifier
  choice is the maintainer's, a one-way door, because an id outlives the code
  that reads it and agents drifted this one ([iada](../skills/iada/SKILL.md)).

- 2026-12-17 — a grind budget is measured by the batch's own meter, its own
  sessions' dollars, with other work assumed to run beside it; `pace` and
  `drain` read the account meter once, at the order, to size the budget, and
  keep it after that only as the reserve guard, because the account meter moved
  a 1% batch to its target before any child started
  ([distributed grind](distributed-grind.md)).

- 2026-12-17 — grind plans are built ahead of time and kept in a shared queue in
  the state repo; a machine takes one child by an atomic push to origin, as a
  lease that lapses when not renewed, and a child whose grading source has moved
  goes back to the survey, because claims synced on the end-of-turn push let two
  machines claim one card ([distributed grind](distributed-grind.md)).

- 2026-12-17 — a card an agent wrote on its own is RED for grind until the user
  confirms it, because the 2026-12-17 test ran a card written from a thread
  where the user had rejected its reasoning
  ([distributed grind](distributed-grind.md)).

- 2026-12-17 — liveness across machines is read from the lease on origin, never
  from one machine's session list, and a successor starts only once the lease
  has lapsed, because a live driver was read as DEAD from another machine's view
  ([distributed grind](distributed-grind.md)).

- 2026-12-16 — worker and fixer models (current thinking): a mechanical fix (a
  red check, lint or type errors, a conflict or rebase, a small review nit) runs
  on Sonnet; prose, governing documents and nuanced design stay on Opus or
  Fable, because measured Sonnet PR workers cost about a sixth of Opus ones with
  no visible rework penalty, while wording and judgment are where a stronger
  model shows ([#631](https://github.com/mark-brannan/claude/pull/631)).

- 2026-12-11 — private-terms lists in CI: the review workflow reads the redacted
  and blocked lists from the state repo's main branch on every run, with the
  token the review already mints; no per-repo Actions secrets and no log-masking
  test gate, because those files then stay the only copies, with git history the
  maintainer can read, an edit takes effect with no second step, and CI agents
  are trusted by this layer's own standard
  ([#338](https://github.com/mark-brannan/claude/issues/338),
  [the maintainer's words](https://github.com/mark-brannan/claude_prompts_scratch/blob/c3108242c2980754c1a73f7a4298e68f527a0b3b/state/global/items/179390692464d0b477.md)).

- 2026-12-09 — needs-a-hand: the daily run starts on Haiku 5.5; it stops when
  every item already has a card, and hands anything new to Opus 5.5, because
  most days bring nothing new and a short Haiku run was measured at about $0.006
  against $0.39 on Opus
  ([the maintainer's words](https://github.com/mark-brannan/claude_prompts_scratch/blob/a0bf172a8ac96856d066606621a117082db7ebe8/state/global/pickup/2026-12-10T02-53-2a1ba3e9.md#L12)).

- 2026-11-17 — review depth: the CI review tier owns how hard a pull request is
  reviewed, and depth is never set from line count, because the tier picks the
  model, the one lever measured to move cost per fix
  ([the maintainer's words](https://github.com/mark-brannan/claude_prompts_scratch/blob/e5d0b87f97c9811cb856127b143beceb7c0cd943/state/global/log/2026-11-17-review-depth-decision.md#L6),
  [#482](https://github.com/mark-brannan/claude/pull/482),
  [#343](https://github.com/mark-brannan/claude/issues/343)).

- 2026-10-07 — PR titles: `area: summary` on dotfiles, claude, languette and
  others; release-please repos keep `type(area): summary`, because the title
  becomes the squash commit subject and only a repo that releases reads a type
  from it
  ([the maintainer's words](https://github.com/mark-brannan/claude_prompts_scratch/blob/675e199c766f071529bcdf9f93477c1b9be8876a/state/global/items/17913674070dd05771.md)).
