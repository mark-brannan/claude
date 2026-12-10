# Decisions

Decisions on how this layer works, one line each, newest first. Every line
is the maintainer's unless it says otherwise; each "because" is the agent's
derivation of the reason from the question and the evidence, not the
maintainer's words.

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
