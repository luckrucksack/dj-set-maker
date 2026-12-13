#!/usr/bin/env python3
"""Mutation testing: a manual tool, not a gate.

READ THIS FIRST. The scores this produces are not reproducible across isolation
strategies: `djset/analyze/base.py` scored 14/30, 10/30 and 1/30 at the same
commit with the same tests, changing only where the test process found its code.
Each configuration is internally repeatable, so this is not noise — it means the
number measures the harness as much as the tests. That is why this script is not
wired into CI and why `docs/mutation-testing.md` publishes the variance instead of
a score. Use it to ask a specific question about a specific file, in one
configuration, compared against another run of the same configuration.

A passing test run says the tests agree with the code. It says nothing about
whether they would disagree if the code were wrong, and a test count says less
than that. Mutation testing asks the real question: change the code on purpose,
in ways that break behaviour, and see which changes the tests notice. A mutant
that survives is a line of behaviour nothing asserts.

Scope: `djset/mashup`, `djset/store`, `djset/analyze` — the packages that carry
the logic this project keeps breaking. Each file is mutated against the tests
that cover its package, one session per file, so a file's cost is its own tests.

Usage
    python scripts/mutation_test.py --all --record          # baseline, slow
    python scripts/mutation_test.py --check                 # CI: changed files
    python scripts/mutation_test.py --files djset/mashup/naming.py

The gate is a regression gate against `mutation-score.json`, not an absolute
bar. The first run sets the baseline; later runs fail when a file's score drops
by more than the recorded tolerance. Surviving mutants are the finding, not a
build failure.

Why cosmic-ray and not mutmut: mutmut 3.10 runs pytest inside its own process,
and it imports the package under test at startup — before it has built the
mutants tree. The import resolves to the source tree, sys.modules caches it, and
from then on the tests exercise unmutated code. Measured here: the same file,
same tests, same config produced 53 kills in one worktree and 0 in another, and
every isolation setting (`forkserver_warmup`, `process_isolation`) failed to
change that. cosmic-ray runs each mutant's tests as a subprocess with the
project as cwd, so the import path is the one the tests would really use.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PACKAGES = ("djset/mashup", "djset/store", "djset/analyze")
SCORE_FILE = REPO / "mutation-score.json"
SCRATCH = Path(
    os.environ.get("HERMES_SCRATCH", Path.home() / ".hermes" / "cache" / "scratch")
)

# Which tests cover which package. A file's own tests are the only ones that can
# map to its mutants, and running the whole `tests/unit` directory both costs more
# and drags in tests that need fixtures a worktree does not carry.
TEST_SETS = {
    "djset/mashup": [
        "tests/unit/test_mashup_bedclean.py",
        "tests/unit/test_mashup_build.py",
        "tests/unit/test_mashup_debox.py",
        "tests/unit/test_mashup_loopbed.py",
        "tests/unit/test_mashup_naming.py",
        "tests/unit/test_mashup_phrase.py",
        "tests/unit/test_mashup_pipeline.py",
        "tests/unit/test_mashup_placement.py",
        "tests/unit/test_mashup_ratio.py",
        "tests/unit/test_mashup_stereo.py",
    ],
    "djset/store": [
        "tests/unit/test_store.py",
        "tests/unit/test_registry.py",
        "tests/unit/test_schema_v2.py",
    ],
    "djset/analyze": [
        "tests/unit/test_key.py",
        "tests/unit/test_tempo.py",
        "tests/unit/test_tempo_grid.py",
        "tests/unit/test_energy.py",
        "tests/unit/test_cues.py",
    ],
}

# A file's own test file is a cheaper selection than its whole package, but only
# when that test actually reaches the file. That is a question with an answer —
# run each test file alone under `coverage`, and look — not a naming convention:
# `test_key.py` does not cover `chords.py`, and mutating against it reported a
# score of 0% that said nothing about chords.
FILE_TESTS = {
    # Only where the file's own test reaches it: the coverage matrix (each test
    # file run alone, `coverage json`) puts these at 92-100% of the module. Files
    # whose own test does not reach them — every analyze module, build, pipeline —
    # are mutated against their whole package, because a narrow selection there
    # measures the selection, not the code. Measured: `chords.py` scored 0% against
    # `test_key.py` and 9% against the package, and the difference was coverage,
    # not test quality.
    "djset/mashup/bedclean.py": ["tests/unit/test_mashup_bedclean.py"],
    "djset/mashup/debox.py": ["tests/unit/test_mashup_debox.py"],
    "djset/mashup/loopbed.py": ["tests/unit/test_mashup_loopbed.py"],
    "djset/mashup/naming.py": ["tests/unit/test_mashup_naming.py"],
    "djset/mashup/phrase.py": ["tests/unit/test_mashup_phrase.py"],
    "djset/mashup/ratio_plan.py": ["tests/unit/test_mashup_ratio.py"],
    "djset/store/db.py": [
        "tests/unit/test_loops.py",
        "tests/unit/test_store.py",
        "tests/unit/test_bench_report.py",
    ],
    "djset/store/queries.py": [
        "tests/unit/test_bench_report.py",
        "tests/unit/test_energy.py",
        "tests/unit/test_loops.py",
    ],
}

# How far the total score may move before the gate calls it a regression. It is
# measured, not guessed: the same file measured twice on this machine moved by
# more than sixty points (a five-mutant file, once alone and once under load), and
# a sampled file's score carries about two points of noise on its own. Gating per
# file on a two-point bar would have failed on that noise; the total over ~1,200
# mutants is stable to a few points, so the total is what the gate watches.
TOLERANCE_POINTS = 4.0
# A per-file drop this large is reported even when the total holds: it usually
# means a test was deleted, and the total can hide it behind a gain elsewhere.
FILE_ALERT_POINTS = 10.0

# Anything that is not a kill counts against the score: a mutant whose tests
# timed out or crashed the worker was not caught by an assertion.
UNCAUGHT = ("SURVIVED", "TIMED_OUT", "WORKER_DIED")


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kwargs)


def git(*args: str) -> str:
    result = run(["git", *args], cwd=REPO)
    if result.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed:\n{result.stderr}")
    return result.stdout.strip()


def cosmic_ray() -> str:
    found = shutil.which("cosmic-ray")
    if found:
        return found
    sibling = Path(sys.executable).parent / "cosmic-ray"
    if sibling.exists():
        return str(sibling)
    raise SystemExit(
        "cosmic-ray is not installed. `pip install -e '.[mutation]'` or "
        "`pip install cosmic-ray`."
    )


def changed_files(base: str) -> list[str]:
    out = git("diff", "--name-only", f"{base}...HEAD", "--", *PACKAGES)
    files = [line for line in out.splitlines() if line.endswith(".py")]
    if not files:
        out = git("diff", "--name-only", "HEAD", "--", *PACKAGES)
        files = [line for line in out.splitlines() if line.endswith(".py")]
    return files


def tests_for(path: str) -> list[str]:
    hint = [t for t in FILE_TESTS.get(path, []) if (REPO / t).exists()]
    if hint:
        return hint
    for package, tests in TEST_SETS.items():
        if path.startswith(package + "/"):
            return [t for t in tests if (REPO / t).exists()]
    return []


def write_config(path: Path, rel: str, tests: list[str], python: str, timeout: float) -> None:
    # One thread per mutant run: these tests pull in numpy/scipy/ffmpeg, and left
    # to themselves they open a thread per core for every mutant — a dozen
    # concurrent sessions then put the machine's load average past 100 and every
    # run gets slower. Serial is faster here, and it leaves the machine usable.
    test_command = " ".join(
        [
            # No bytecode cache: a mutant is written over the file, and CPython
            # will happily reuse a .pyc whose mtime and size match the previous
            # one — which they can, when two mutants of the same statement land in
            # the same second. The tests then run unmutated code and the mutant
            # "survives". That failure is silent and inflates exactly the number
            # this harness exists to report.
            "env", "PYTHONDONTWRITEBYTECODE=1", "OMP_NUM_THREADS=1",
            "OPENBLAS_NUM_THREADS=1", "MKL_NUM_THREADS=1",
            python, "-m", "pytest", *tests, "-x", "-q", "--tb=no", "-p", "no:cacheprovider",
        ]
    )
    path.write_text(
        "\n".join(
            [
                "[cosmic-ray]",
                f'module-path = "{rel}"',
                f"timeout = {timeout}",
                "excluded-modules = []",
                f'test-command = "{test_command}"',
                "",
                "[cosmic-ray.distributor]",
                'name = "local"',
                "",
            ]
        )
    )


def count_mutants(session: Path) -> int:
    if not session.exists():
        return 0
    con = sqlite3.connect(session)
    try:
        return con.execute("select count(*) from work_items").fetchone()[0]
    finally:
        con.close()


def cap_mutants(session: Path, cap: int) -> tuple[int, int]:
    """Trim a session to at most `cap` mutants, taking every k-th one.

    A big module can carry thousands of mutants, and cosmic-ray runs them one at
    a time: `build.py` alone is 3,881. Sampling is the only way to keep a whole
    baseline inside a coffee break, so it is done deterministically — every k-th
    mutant in source order — and k is recorded next to the score, because a
    sampled number is not the same claim as an exhaustive one.
    """
    con = sqlite3.connect(session)
    try:
        ids = [row[0] for row in con.execute("select job_id from work_items")]
        if len(ids) <= cap:
            return len(ids), 1
        stride = -(-len(ids) // cap)
        keep = set(ids[::stride])
        con.executemany(
            "delete from work_items where job_id = ?",
            [(job_id,) for job_id in ids if job_id not in keep],
        )
        con.commit()
        return len(keep), stride
    finally:
        con.close()


def outcomes(session: Path) -> dict[str, int]:
    con = sqlite3.connect(session)
    try:
        rows = con.execute("select test_outcome, count(*) from work_results group by test_outcome")
        return {str(name): int(n) for name, n in rows}
    finally:
        con.close()


def score_of(counts: dict[str, int]) -> float | None:
    killed = counts.get("killed", 0)
    uncaught = sum(counts.get(s, 0) for s in ("survived", "timed_out", "worker_died"))
    if killed + uncaught == 0:
        return None
    return round(100.0 * killed / (killed + uncaught), 2)


OUTCOME_KEYS = ("killed", "survived", "timed_out", "worker_died")


def normalise(raw: dict[str, int]) -> dict[str, int]:
    """cosmic-ray's outcome names, in the vocabulary the score file uses.

    Every counter is written even when it is zero: a missing key would read as
    "this run had no opinion" when what it means is "none of these".
    """
    counts: dict[str, int] = {key: 0 for key in OUTCOME_KEYS}
    for name, n in raw.items():
        counts[name.lower()] = counts.get(name.lower(), 0) + n
    return counts


def measure(base: Path, rel: str, cr: str, python: str, timeout: float, cap: int) -> dict:
    tests = tests_for(rel)
    if not tests:
        return {"error": "no test set covers this file"}
    # One worktree per file. cosmic-ray applies each mutant to the file in place,
    # so two sessions sharing a tree mutate each other's code: a test run in
    # session A imports the module session B has just broken. Measured before this
    # was split: `store/db.py` scored 96.7% against a quiet machine and 3.3% with
    # four other sessions running, same tests, same mutants. The number was
    # measuring the neighbours.
    worktree = base / ("w-" + rel.replace("/", "_").replace(".py", ""))
    shutil.rmtree(worktree, ignore_errors=True)
    added = run(["git", "worktree", "add", "--detach", str(worktree), "HEAD"], cwd=REPO)
    if added.returncode != 0:
        return {"error": f"worktree failed: {added.stderr.strip()[:300]}"}
    try:
        return _measure_in(worktree, rel, cr, python, timeout, cap)
    finally:
        run(["git", "worktree", "remove", "--force", str(worktree)], cwd=REPO)
        shutil.rmtree(worktree, ignore_errors=True)


def _measure_in(worktree: Path, rel: str, cr: str, python: str, timeout: float, cap: int) -> dict:
    tests = tests_for(rel)
    stem = rel.replace("/", "_").replace(".py", "")
    config = worktree / f".cr-{stem}.toml"
    session = worktree / f".cr-{stem}.sqlite"
    for stale in (config, session):
        stale.unlink(missing_ok=True)
    write_config(config, rel, tests, python, timeout)

    for cache in worktree.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)

    init = run([cr, "init", str(config), str(session)], cwd=worktree)
    if init.returncode != 0:
        return {"error": f"init failed: {init.stderr.strip()[:400]}"}
    total = count_mutants(session)
    if total == 0:
        return {"mutants": 0}
    total, stride = cap_mutants(session, cap)

    exec_result = run([cr, "exec", str(config), str(session)], cwd=worktree)
    counts = normalise(outcomes(session))
    if not counts:
        return {"error": f"exec failed: {exec_result.stderr.strip()[:400]}"}
    config.unlink(missing_ok=True)
    session.unlink(missing_ok=True)
    return {"mutants": total, "sampled_1_in": stride, **counts, "score": score_of(counts)}


def summarise(files: dict[str, dict]) -> dict:
    total: dict[str, int] = {}
    for bucket in files.values():
        for status, n in bucket.items():
            if status in ("score", "mutants", "error", "sampled_1_in"):
                continue
            total[status] = total.get(status, 0) + n
    return {**total, "score": score_of(total)}


def merge_with_recorded(report: dict) -> dict:
    """Fold this run's per-file numbers into the recorded ones.

    Packages are measured separately, and a changed-files run only touches a few
    files. The recorded file is the union: a file this run did not measure keeps
    the numbers it already had.
    """
    if not SCORE_FILE.exists():
        return report
    old = json.loads(SCORE_FILE.read_text())
    files = {**old.get("files", {}), **report["files"]}
    return {**report, "files": dict(sorted(files.items())), "total": summarise(files)}


def check_regression(current: dict, baseline: dict) -> tuple[list[str], list[str]]:
    """Failures from the total, notes from any file that moved a long way."""
    problems: list[str] = []
    notes: list[str] = []
    # A pull-request run measures only the files it changed, so its total is not
    # comparable with the baseline's total. Both sides are recomputed over the
    # files this run actually measured.
    compared = [path for path in current["files"] if path in baseline.get("files", {})]
    if compared:
        def totals(source: dict) -> dict[str, int]:
            counts = {key: 0 for key in OUTCOME_KEYS}
            for path in compared:
                entry = source["files"][path]
                for key in OUTCOME_KEYS:
                    counts[key] += entry.get(key, 0)
            return counts

        before_total = score_of(totals(baseline))
        now_total = score_of(current)
        if before_total is not None and now_total is not None:
            drop = before_total - now_total
            label = f"over {len(compared)} comparable file(s)"
            if drop > TOLERANCE_POINTS:
                problems.append(f"total {label}: {before_total:.2f}% -> {now_total:.2f}% ({drop:.2f} points worse)")
    for path, now in current["files"].items():
        before = baseline.get("files", {}).get(path)
        if not before or before.get("score") is None or now.get("score") is None:
            continue
        drop = before["score"] - now["score"]
        if drop > FILE_ALERT_POINTS:
            notes.append(f"{path}: {before['score']:.2f}% -> {now['score']:.2f}% ({drop:.2f} points worse)")
    return problems, notes


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--all", action="store_true", help="every file in the hot packages")
    parser.add_argument("--files", help="comma-separated paths to mutate")
    parser.add_argument("--base", default="origin/main", help="changed-since ref for CI")
    parser.add_argument("--check", action="store_true", help="fail when a score regresses")
    parser.add_argument("--record", action="store_true", help="write mutation-score.json")
    parser.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 4))
    parser.add_argument("--timeout", type=float, default=30.0, help="per-mutant timeout (s)")
    parser.add_argument(
        "--cap",
        type=int,
        default=250,
        help="at most this many mutants per file, sampled every k-th (default 250)",
    )
    parser.add_argument("--keep-worktree", action="store_true")
    args = parser.parse_args()

    if args.files:
        files = [f.strip() for f in args.files.split(",") if f.strip()]
        scope = "explicit"
    elif args.all:
        files = sorted(
            str(p.relative_to(REPO))
            for package in PACKAGES
            for p in (REPO / package).glob("*.py")
        )
        scope = "all"
    else:
        files = changed_files(args.base)
        scope = f"changed since {args.base}"
    if not files:
        print(f"mutation: nothing changed under {', '.join(PACKAGES)} — nothing to measure")
        return 0

    cr = cosmic_ray()
    python = str(REPO / ".venv" / "bin" / "python")
    if not Path(python).exists():
        python = sys.executable

    worktree = SCRATCH / f"mutation-{os.getpid()}"
    SCRATCH.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(worktree, ignore_errors=True)
    worktree.mkdir(parents=True)
    started = datetime.now(timezone.utc)
    try:
        print(f"mutation: {len(files)} file(s), scope {scope}, {args.jobs} job(s)")
        results: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            futures = {
                pool.submit(measure, worktree, rel, cr, python, args.timeout, args.cap): rel
                for rel in files
            }
            for future in futures:
                rel = futures[future]
                outcome = future.result()
                results[rel] = outcome
                if "error" in outcome:
                    print(f"  {rel}: {outcome['error']}")
                else:
                    print(
                        f"  {rel}: {outcome.get('mutants', 0)} mutants, "
                        f"{outcome.get('killed', 0)} killed, {outcome.get('survived', 0)} survived"
                    )

        measured = {p: r for p, r in results.items() if "error" not in r and r.get("mutants")}
        if not measured:
            print("mutation: nothing was measured — every file errored", file=sys.stderr)
            return 2
        killed_total = sum(r.get("killed", 0) for r in measured.values())
        if killed_total == 0:
            # A run that kills nothing is not a suite that catches nothing; it is a
            # harness that ran the tests against unmutated code. Say so, and do not
            # record a number that would be a lie.
            print(
                "mutation: no mutant was killed anywhere — the tests did not run "
                "against mutated code, so this is not a score",
                file=sys.stderr,
            )
            return 2

        report = {
            "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "commit": git("rev-parse", "HEAD"),
            "tool": "cosmic-ray " + run([cr, "--version"]).stdout.strip().split()[-1],
            "scope": scope,
            "score_definition": (
                "killed / (killed + survived + timed_out + worker_died), percent. "
                "A surviving mutant is a line of behaviour no test asserts."
            ),
            "tolerance_points": TOLERANCE_POINTS,
            "wall_clock_seconds": round((datetime.now(timezone.utc) - started).total_seconds(), 1),
            "total": summarise(measured),
            # Which tests each score was measured against. A score is only ever
            # a statement about the tests that ran: `naming.py` scores 31% against
            # its own test file and much higher against the whole package, and
            # without this map the two numbers would look like a disagreement
            # about the code.
            "test_selection": {path: tests_for(path) for path in measured},
            "files": dict(sorted(measured.items())),
        }

        print()
        print(f"mutation score: {report['total']['score']}% over {len(measured)} file(s)")
        for status in ("killed", "survived", "timed_out", "worker_died"):
            if status in report["total"]:
                print(f"  {status}: {report['total'][status]}")
        print(f"wall clock: {report['wall_clock_seconds']}s")

        # The baseline is read before anything is written: comparing a run
        # against the file it just overwrote would find no regression, ever.
        baseline = json.loads(SCORE_FILE.read_text()) if SCORE_FILE.exists() else None

        if args.record:
            report = merge_with_recorded(report)
            SCORE_FILE.write_text(json.dumps(report, indent=2) + "\n")
            print(f"recorded: {SCORE_FILE.relative_to(REPO)}")

        if args.check:
            if baseline is None:
                print("no baseline recorded yet: this run sets it, nothing to compare")
            else:
                problems, notes = check_regression(report, baseline)
                for note in notes:
                    print(f"note, not a failure: {note}")
                if problems:
                    print("\nMUTATION REGRESSION:")
                    for problem in problems:
                        print(f"  {problem}")
                    return 1
                print("no regression against the recorded score")
        return 0
    finally:
        if not args.keep_worktree:
            shutil.rmtree(worktree, ignore_errors=True)
        run(["git", "worktree", "prune"], cwd=REPO)


if __name__ == "__main__":
    raise SystemExit(main())
