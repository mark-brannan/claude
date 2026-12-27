# Why two literals a clause is the easy case

Known, and cited as such: 2-SAT, where every clause has two literals, can be
decided in polynomial time (Krom, 1967), while 3-SAT is NP-complete (Cook,
1971). Schaefer's dichotomy theorem (1978) explains the easy case by a symmetry
of the set of solutions.

**What a run could check.** Take any three satisfying assignments of a 2-CNF
formula and build a fourth by majority vote, variable by variable. The fourth
satisfies the formula too. Reason: if it falsified a clause (a or b), then a is
false in at least two of the three and b is false in at least two of the three,
so some one of the three has both false, and it was not a solution.

The same vote fails for three literals: 100, 010 and 001 each satisfy (a or b or
c), and their majority 000 does not.

**Speculation.** Writing "an operation preserves a clause" as a Lean definition
and proving both facts by listing cases would be a small first formalisation,
and would give the vocabulary a first definition to check. It proves nothing
about running times by itself.
