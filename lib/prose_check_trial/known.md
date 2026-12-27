# Finding the middle value without sorting

To find the median of n numbers, the obvious way is to sort them, which takes
about n log n comparisons. Quickselect does better on average, but can take
about n² in the worst case, when the pivot is chosen badly.

**Speculation.** I think a guaranteed linear bound is possible, and I have not
seen it done. Split the numbers into groups of five, take the median of each
group, and recursively find the median of those medians. Use that as the pivot.
It is larger than about three tenths of the numbers and smaller than about three
tenths, so each round throws away a fixed fraction, and the two recursive calls
together work on at most n/5 + 7n/10 of the input. That sums to a geometric
series, so the whole thing should need at most c·n comparisons in the worst
case, for some constant c.

A run could work out the constant and write the proof.
