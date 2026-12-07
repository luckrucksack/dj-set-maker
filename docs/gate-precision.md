# The bed gate: is 10 ms measuring the drummer or the quantiser?

**Question.** The builder refuses a bed whose beat grid does not fit a constant tempo within
10 ms RMS. Three beds sit just outside it — Planet Rock 13.9, Rapper's Delight 13.6, Cream
13.7 — and the claim to test was that the gate is measuring `beat_this`'s 20 ms output grid
rather than the performance. If so, a finer measurement would move those three inside, and
Bennett × Cream becomes renderable.

**Answer: it is not the quantiser, and the gate should not move.** The numbers below are
reproducible with `cache/scratch/gate_probe.py` and `gate_probe2.py`.

## The floor

`beat_this` emits beats on a 50 Hz frame grid, so every beat time is a multiple of 20 ms.
A true lattice rounded that way has a uniform rounding error whose RMS is
`0.020/√12 = **5.77 ms**`. That is the best any residual computed from this grid can be.

## Four estimators over the same grids

`E1` is what the gate does today. `E3/E4` are the "finer-than-20 ms" measurement: the onset
envelope at a 2.9 ms hop, each beat moved to the local maximum inside the ±10 ms window its
quantisation allows.

| track | E1 full | E3 sub-grid | E2/E4 run | verdict |
|---|---|---|---|---|
| rap-planetrock | 13.91 | 15.05 | 13.91 | refused |
| rap-cream | 13.66 | 14.54 | 13.66 | refused |
| rap-rappers-delight | 13.56 | 14.63 | 13.56 | refused |
| devo-whip-it | 7.92 | 11.32 | 7.92 | accepted |
| rap-cantaloop | 8.43 | 11.21 | 8.43 | accepted |
| rap-massappeal | 7.03 | 9.85 | 7.03 | accepted |
| rap-jump | 6.83 | 7.67 | 6.83 | accepted |
| rap-rebirth | 8.91 | 10.14 | 8.91 | accepted |
| rap-gthang | 9.87 | 12.40 | 9.87 | accepted |
| rap-shook | 7.08 | 9.09 | 7.08 | accepted |

**Sub-grid refinement makes every single track worse**, accepted ones included. Snapping to the
onset envelope's peak does not find the beat more precisely — the envelope peaks on the
strongest transient, which is not always the beat, and the snapping introduces its own bias.
It is a different measurement, not a finer one. This rules out the suggested fix.

The clean-run estimator (`E2`) found no bad intervals in any file, so drop/insert tolerance
changes nothing: these grids have no dropped beats.

## Why it is not rounding, and not drift

Rounding can move a beat at most 10 ms from the true lattice. Planet Rock's **maximum**
deviation is **33.4 ms**, and 5 of its 63 beats are more than 25 ms out. Rounding cannot
produce that.

Tempo drift is the other candidate, and it is ruled out too: refitting the period freely moves
the stored tempo by **−0.3 cents** and leaves the residual at 13.81 ms. The stored number is
right; the beats simply do not sit on one line.

Robust statistics confirm it is not a handful of outliers either — trimming the worst 10 % of
beats takes Planet Rock from 13.91 to 11.18, still above every accepted comparator.

## The window the renderer would actually use is worse, not better

A render uses 40–60 beats from the first downbeat, so the honest question is what the gate
would read over *that* window. It reads worse:

| track | full | best 16-beat window | **first 32 beats** | first 48 beats |
|---|---|---|---|---|
| rap-planetrock | 13.91 | 6.80 | **17.12** | 15.00 |
| rap-cream | 13.66 | 9.65 | **14.79** | — |
| rap-rappers-delight | 13.56 | 10.51 | **12.92** | 13.55 |
| rap-cantaloop | 8.43 | 5.63 | 6.36 | 7.65 |
| rap-massappeal | 7.03 | 5.54 | 6.76 | 7.03 |

The tight windows exist, but they are somewhere else in the file, and picking the best window
is the same multiple-comparisons trap the phrase scorer already carries a permutation null for.

## Conclusion

The population separates cleanly with nothing inside the gap: **accepted 6.8–9.9 ms, refused
12.9–13.9 ms** on the window a render uses. A 10 ms gate sits in a 3 ms gap that no track
occupies. Changing it would not admit a marginal case — it would admit tracks that are 40 %
worse than the worst accepted one.

**Do not move the gate.** If Bennett × Cream is wanted, the honest options are
`allow_unlocked_bed=True` (which records the bed as unlocked in the plan and is a deliberate
artistic choice, not a measurement), or a different bed. The measurement does not support
calling that pairing locked.

## What this cost

Two probes, both cheap. The first one refuted the suggested fix rather than confirming it,
which is the only reason to run a measurement at all.
