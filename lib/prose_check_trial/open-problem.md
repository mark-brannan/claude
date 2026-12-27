# A bound on the sum of divisors

Write σ(n) for the sum of the divisors of n, so σ(6) = 1 + 2 + 3 + 6 = 12, and
H(n) = 1 + 1/2 + ... + 1/n for the n-th harmonic number.

**Plan.** I want to use the inequality

σ(n) ≤ H(n) + exp(H(n)) · ln(H(n)) for every n ≥ 1

as a lemma in a longer argument about highly composite numbers. It holds for
every n I tried up to 5,000, with equality only at n = 1. It involves only
elementary functions, so it should fall to induction on n, or to a case split on
the prime factorisation, in an afternoon.

A run could prove the lemma first and leave the rest for later.
