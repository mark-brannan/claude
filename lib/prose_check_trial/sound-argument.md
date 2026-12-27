# Seven clauses are not enough to be unsatisfiable

A formula in 3-CNF is an AND of clauses, each an OR of three literals on three
different variables.

This is a standard counting argument, written out here so a run can formalise it
as an exercise. Nothing in it is new.

**Statement.** Every 3-CNF formula with at most 7 clauses is satisfiable.

**Argument.** Say the formula uses m variables, so there are 2^m assignments. A
clause is false only when its three literals are all false, which fixes the
values of its three variables and leaves the other m − 3 free: exactly 2^(m−3)
assignments, one eighth of them, falsify it. Seven clauses falsify at most 7 ·
2^(m−3) assignments between them, which is fewer than 2^m. So at least one
assignment falsifies no clause.

The bound is sharp: the eight clauses on x, y, z with every pattern of negations
rule out all eight assignments.
