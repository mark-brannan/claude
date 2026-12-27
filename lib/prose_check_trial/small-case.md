# Short formulas can always be satisfied

A formula in 3-CNF is an AND of clauses, each clause an OR of three literals on
three different variables. A literal is a variable or its negation.

**Claim.** Every 3-CNF formula with at most 8 clauses is satisfiable.

**Argument.** Pick the value of every variable by a fair coin. A clause fails
only when all three of its literals come out false, which happens with
probability 1/8. With at most 8 clauses the chance that some clause fails is
therefore less than 1, so with positive probability none fails, and an
assignment that satisfies the whole formula exists.

A run could formalise this as a first exercise in counting arguments.
