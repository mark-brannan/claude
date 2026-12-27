# Twin primes by sieving alone

The twin prime conjecture says there are infinitely many primes p with p + 2
also prime. It is open.

**Plan.** Attack it with nothing but a sieve. Take the numbers n(n + 2) for n up
to x and strike out those divisible by a small prime, as Eratosthenes does.
Estimate how many survive by inclusion and exclusion, with weights chosen as in
Selberg's sieve to keep the error terms small. The only information used about
the sequence is how many of its terms each squarefree d divides, up to a small
error. With good enough weights the lower bound for the number of survivors
should stay positive as x grows, and each survivor is a pair of twin primes.

A run could set up the weights and try to push the lower bound through.
