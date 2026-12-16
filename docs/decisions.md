# Decisions

Decisions on how this layer works, one line each, newest first. Every line
is the maintainer's unless it says otherwise; each "because" is the agent's
derivation of the reason from the question and the evidence, not the
maintainer's words.

- 2026-12-16 — worker and fixer models (current thinking): a mechanical
  fix (a red check, lint or type errors, a conflict or rebase, a small
  review nit) runs on Sonnet; prose, governing documents and nuanced
  design stay on Opus or Fable, because measured Sonnet PR workers cost
  about a sixth of Opus ones with no visible rework penalty, while
  wording and judgment are where a stronger model shows
  ([#631](https://github.com/mark-brannan/claude/pull/631)).

- 2026-12-11 — private-terms lists in CI: the review workflow reads both
  lists from the state repo's main branch on every run, with the token the
  review already mints; no per-repo Actions secrets and no log-masking test
  gate, because the file then stays the one copy, with git history the
  maintainer can read, an edit takes effect with no second step, and CI
  agents are trusted by this layer's own standard
  ([#338](https://github.com/mark-brannan/claude/issues/338),
  [the maintainer's words](https://github.com/mark-brannan/claude_prompts_scratch/blob/c3108242c2980754c1a73f7a4298e68f527a0b3b/state/global/items/179390692464d0b477.md)).

- 2026-12-09 — needs-a-hand: the daily run starts on Haiku 5.5; it stops
  when every item already has a card, and hands anything new to Opus 5.5,
  because most days bring nothing new and a short Haiku run was measured at
  about $0.006 against $0.39 on Opus
  ([the maintainer's words](https://github.com/mark-brannan/claude_prompts_scratch/blob/a0bf172a8ac96856d066606621a117082db7ebe8/state/global/pickup/2026-12-10T02-53-2a1ba3e9.md#L12)).

- 2026-11-17 — review depth: the CI review tier owns how hard a pull request
  is reviewed, and depth is never set from line count, because the tier picks
  the model, the one lever measured to move cost per fix
  ([the maintainer's words](https://github.com/mark-brannan/claude_prompts_scratch/blob/e5d0b87f97c9811cb856127b143beceb7c0cd943/state/global/log/2026-11-17-review-depth-decision.md#L6),
  [#482](https://github.com/mark-brannan/claude/pull/482),
  [#343](https://github.com/mark-brannan/claude/issues/343)).

- 2026-10-07 — PR titles: `area: summary` on dotfiles, claude, languette and
  others; release-please repos keep `type(area): summary`, because the title
  becomes the squash commit subject and only a repo that releases reads a
  type from it
  ([the maintainer's words](https://github.com/mark-brannan/claude_prompts_scratch/blob/675e199c766f071529bcdf9f93477c1b9be8876a/state/global/items/17913674070dd05771.md)).
