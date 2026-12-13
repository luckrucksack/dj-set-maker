# Mutation testing

The suite has a thousand tests and runs green. That is a count, not a guarantee:
it says the tests agree with the code, not that they would disagree if the code
were wrong. Mutation testing asks the second question. It changes the code on
purpose — `<` becomes `<=`, `and` becomes `or`, a `not` is dropped — and runs the
tests. If they still pass, that line of behaviour is not asserted by anything.

A surviving mutant is the finding. It is not a build failure and not a reason to
tune the suite until the number looks better.

## What it found

There is no published baseline yet, and that is deliberate. The harness works
and produces per-file scores, but the same file has scored 1/30, 10/30 and 13/30
across runs that differed only in how the test runs were isolated, and that swing
is not yet explained. A score that moves by 40 points when nothing about the code
or the tests changed is not a measurement of the tests.

What is settled is why the earlier numbers were wrong, and each of those is fixed
in the script. The next step is the one experiment that decides the rest: run the
suite in a clean checkout and compare it, mutant for mutant, with a run in the
developer's tree. Until the two agree, `mutation-score.json` stays out of the
repository and the CI gate reports "no baseline recorded yet" rather than a score.

One thing the numbers already agree on, across every configuration tried:
`mashup/naming.py` has 100% line coverage from its own test file and kills a
minority of its mutants. Every line runs; most changes to those lines go
unnoticed. Coverage and assertion strength are different questions, and only one
of them has a number here.

## Running it

    python scripts/mutation_test.py --all --record     # baseline, ~30 minutes
    python scripts/mutation_test.py --check            # CI: changed files only
    python scripts/mutation_test.py --files djset/mashup/naming.py

It needs `cosmic-ray` (`pip install -e '.[mutation]'`). Each file is measured in
its own throwaway git worktree, and the worktree is removed when its run ends,
including when it fails.

Scope is `djset/mashup`, `djset/store`, `djset/analyze`. A file is mutated
against the tests that reach it: its own test file where the coverage matrix says
that file covers it, otherwise its whole package. The selection is recorded per
file in `mutation-score.json` under `test_selection`, because a score is a
statement about the tests that ran.

## Sampling

`build.py` alone carries 3,881 mutants, and cosmic-ray runs them one at a time.
A file is capped at 30 mutants by default — every k-th mutant in source order,
with k recorded per file as `sampled_1_in`. A sampled number is a different claim
from an exhaustive one, so the file says which it is.

Sampling also makes small files noisy: a five-mutant file has moved between 20%
and 100% across runs on this machine. That is why the gate watches the total, and
why a single file's number is a finding to read rather than a target to hit.

## The gate

CI fails on **regression**, not on an absolute bar. The first run sets the
baseline; a later run fails when the comparable total drops by more than
`tolerance_points` (4.0) against the recorded value. Per-file drops over 10 points
are printed as notes even when the total holds, because a deleted test can hide
behind a gain elsewhere.

A pull-request run measures only the files it changed, so the gate recomputes
both sides over the files in that run — comparing a subset's total against the
whole repository's total would be meaningless.

## Four ways this measured nothing, all of them silent

Each of these produced a confident number that was wrong. They are recorded here
because the next person will hit them.

- **Running the tests in-process.** mutmut 3.10 imports the package under test
  when it starts, before it has created its mutants tree. The import resolves to
  the source tree, `sys.modules` caches it, and every test then runs against
  unmutated code. Measured: the same file, tests and config gave 53 kills in one
  worktree and 0 in another; `forkserver_warmup = "none"` and
  `process_isolation = "spawn"` changed nothing. cosmic-ray runs each mutant's
  tests as a subprocess with the project as its working directory.
- **Mutating against a test that does not reach the file.** `chords.py` scored 0%
  against `test_key.py` and 43% against the analyze package. The first number was
  a fact about the selection. Coverage per test file answers this before it
  becomes a number: run each test file alone under `coverage json` and look.
- **Two sessions sharing a worktree.** cosmic-ray applies a mutant to the file in
  place, so a session's tests can import a module another session has just
  broken. Measured: `store/db.py` scored 96.7% on a quiet machine and 3.3% with
  four other sessions running — same tests, same mutants. Each file now gets its
  own worktree.
- **A stale bytecode cache.** Two mutants of one statement can leave the file the
  same size in the same second, and CPython then reuses the `.pyc` from the
  previous mutant: the tests run unmutated code and the mutant "survives". The
  test command runs with `PYTHONDONTWRITEBYTECODE=1` and the worktree's
  `__pycache__` is cleared before a run.

The script also refuses to record a run in which nothing was killed anywhere:
that is not a suite that catches nothing, it is a harness that ran the tests
against the wrong code, and a number from it would be a lie.
