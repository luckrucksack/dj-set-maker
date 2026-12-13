# Mutation testing

The suite has a thousand tests and runs green. That is a count, not a guarantee:
it says the tests agree with the code, not that they would disagree if the code
were wrong. Mutation testing asks the second question — change the code on
purpose, run the tests, and see whether anything fails.

This repository has no usable mutation score, and this document is about why.
`scripts/mutation_test.py` is kept as a manual tool and is not wired into CI,
because a number that moves this much cannot be read as a fact about the code.

## The finding: the score is a property of the harness, not of the tests

The same file, at the same commit, with the same mutants and the same tests,
scored different numbers depending only on how the test runs were isolated.

| file | isolation | jobs | killed |
| --- | --- | --- | --- |
| `analyze/base.py` | one shared worktree | 5 | 14/30 |
| `analyze/base.py` | one shared worktree | 5 | 10/30 (cap 40 sample) |
| `analyze/base.py` | one worktree per file | 5 | 1/30 |
| `analyze/base.py` | one worktree per file | 1 | 1/30 |
| `analyze/probe.py` | one shared worktree | 5 | 1/5 |
| `analyze/probe.py` | one shared worktree | 5 | 1/5 |
| `analyze/probe.py` | one worktree per file | 5 | 1/5 |
| `store/db.py` | one worktree per file | 2 | 29/30 |
| `store/db.py` | one worktree per file | 4 | 0/30 |

`base.py` moves by a factor of fourteen between two isolation strategies, and
`store/db.py` goes from 29 of 30 killed to none of 30 at the same commit with the
same tests and the same per-file worktrees, differing only in how many sessions
ran at once. Inside
each strategy the number repeats — the per-file configuration gave 1/30 twice,
under five concurrent jobs and under one — so this is not run-to-run noise that
more runs would average away. It is a stable difference caused by where the test
process finds its code, and nothing in the score says which of those numbers
describes the tests.

That distinction is the point of the exercise. A mutation score is meaningful
only when the isolation strategy is pinned and stated beside it, because two
harnesses can both be internally consistent and disagree by an order of magnitude
about the same file. A CI gate built on either number would have gone red or
green for reasons that have nothing to do with the change under review.

## What can be recorded

One file, because it is the only score that agreed across configurations:

`djset/analyze/probe.py` — 1 of 5 mutants killed, in every configuration tried.
That agreement is what makes it quotable, and it says something real: the tests
for that module check that the probe returns something, not what it returns.

Nothing else is recorded. The per-file configuration reproduces `base.py` at 1/30
twice, but the same file scores 10/30 and 14/30 in the shared-worktree
configuration, so publishing either number alone would be a claim about the tests
the data does not support.

## Running it, when you want a specific question answered

    python scripts/mutation_test.py --files djset/mashup/naming.py --cap 30 --jobs 1
    python scripts/mutation_test.py --all --record          # slow; not a CI job

It needs `cosmic-ray` (`pip install -e '.[mutation]'`). Each file is measured in
its own throwaway git worktree, removed when the run ends, including when it
fails.

Read the output as a comparison between two runs of the same configuration, never
as a percentage to quote. If you want a number you can act on, the useful question
is narrower than "what is the score" — it is "would a specific test catch this
specific change", and the answer is a test, not a percentage.

## Sampling

`build.py` alone carries 3,881 mutants, and cosmic-ray runs them one at a time, so
a file is capped at 30 by default — every k-th mutant in source order. Two caps
draw different samples, which is a second reason numbers from different runs are
not directly comparable.

## Four ways this measured nothing, all of them silent

Each of these produced a confident number that was wrong, and each is fixed in the
script.

- **Running the tests in-process.** mutmut imports the package under test before
  it builds its mutants tree, so `sys.modules` holds the source copy and every
  test runs against unmutated code. Same file, tests and config: 53 kills in one
  worktree and 0 in another; `forkserver_warmup = "none"` and
  `process_isolation = "spawn"` changed nothing. cosmic-ray runs each mutant's
  tests as a subprocess.
- **Mutating against a test that does not reach the file.** `chords.py` scored 0%
  against `test_key.py` and 13/30 against the analyze package. The first number
  was a fact about the selection. Running each test file alone under
  `coverage json` answers that before it becomes a number.
- **Two sessions sharing a worktree.** cosmic-ray applies a mutant to the file in
  place, so a session's tests can import a module another session has just
  broken. `store/db.py` scored 29/30 on a quiet machine and 1/30 with four other
  sessions running.
- **A stale bytecode cache.** Two mutants of one statement can leave the file the
  same size in the same second, and CPython then reuses the previous `.pyc`: the
  tests run unmutated code and the mutant "survives". The test command runs with
  `PYTHONDONTWRITEBYTECODE=1` and the worktree's `__pycache__` is cleared first.

The script also refuses to present a run in which nothing was killed anywhere: it
says the tests did not run against mutated code, because that is the far more
likely explanation than a suite that catches nothing.
