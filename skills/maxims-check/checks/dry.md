# DRY — one home per fact

Each fact, rule or piece of logic lives in one place. A break is a second home:
two copies that must change together and will drift.

## Detectors

- **Duplicated logic** — new code that matches existing code in the repo closely
  enough that a fix to one would be wanted in the other. `grep` for the
  distinctive names and literals, `count` the matching lines.
- **A restated fact** — a constant, path, threshold or rule written out where it
  already has a home, in code or in prose. `grep` for the value.
- **A parallel mechanism** — a second state machine, validation flow or loader
  beside one that already does the job. `read`, both sites cited.

## Declared looks like

The author naming the copy and why it stands apart (a hook kept free of imports,
a test fixture, a frozen snapshot) in the PR body, the commit or a comment at
the site.

## At three homes

When a PR's copy is the third home or later (the fact already lives in two or
more places), the author either adds no copy (folding the older copies in can be
a later PR) or declares it in the PR body: where each existing copy lives, and
why this copy is kept separate. Declared anywhere else, it rows as
`no`, with where, so the author meets it in the summary. A PR that adds no copy
owes nothing. The check blocks nothing.

## `mu` when

The target adds nothing: a deletion, a move with no copy left behind.

## Competes with

WET and AHA. A copy that DRY rows as a second home keeps WET while it is under
three and AHA while no abstraction is earned; a shared home WET or AHA rows as
hasty keeps DRY. The `Tensions:` line names the pair at the site.
