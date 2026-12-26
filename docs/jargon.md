# Local terms

Terms that carry a meaning only in this repo and the work it runs. The rule for
when to use one is in the standing orders, "A word is precise, ordinary or
signposted".

- **An entry says** what the term means, what it does not cover, and where it
  applies.
- **A new term** is two words or more, hyphenated, and enters by PR.
- **A field's own term does not belong here.** It keeps the field's meaning.
- curia, agora and grind are single words because they came before this rule.

| Term | Means | Does not cover | Applies in |
| -- | -- | -- | -- |
| curia | the hard decision session on one question, held over as many sittings as it takes, with its own folder | a one-off discussion, or quick decisions in a batch | `skills/curia/` |
| agora | the sitting where the user answers quick decisions in a batch, one at a time | a question that needs discussion, or work an agent can finish alone | `skills/agora/` |
| grind | a large batch of unattended agent work taken from every backlog, run on one yes | one repo's issues worked from a session, or the open PRs alone | `skills/grind/` |
| driver-session | the session that runs one plan of a grind: it starts the workers and sees their PRs merged | a worker, which does one item | `skills/grind/driver.md` |
| unattended-merge-review | the verdict an agent that did not write a PR gives on whether it may merge without the user | the user's own approving review on GitHub, or the CI review of the diff | `bin/pr-judge`, `bin/prt` |
