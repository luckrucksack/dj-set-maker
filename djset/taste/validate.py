"""Does a feature actually predict his taste, or does it just sound like it should?

The method is deliberately the most conservative one available, because the thing being
tested is our own intuition and the sample is tiny:

* **Rank separation, not means.** The statistic is AUC — the probability that a randomly
  chosen keeper scores higher on a feature than a randomly chosen reject. It needs no
  distributional assumption, is immune to outliers, and answers the question directly.
* **Exact permutation test, not a t-test.** Labels are shuffled over every possible
  assignment and the observed statistic is compared against the full null distribution. With
  a handful of pairs this is the exact answer; a t-test at n=8 is fiction.
* **Holm-Bonferroni across features.** Testing seven features at alpha=0.05 finds a
  "significant" one by chance more often than not. The adjusted column is the one to read.
* **A power floor, stated up front.** No permutation test can return a p below
  ``2 / C(N, n1)``. When that floor is above alpha, the answer is *not* "no effect" — it is
  "this sample cannot detect one", and the report says so instead of printing p-values that
  cannot mean anything.
"""

from __future__ import annotations

import itertools
import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, field

__all__ = [
    "auc",
    "permutation_p",
    "power_floor",
    "min_n_for_significance",
    "FeatureResult",
    "validate",
    "holm",
]

_EXACT_LIMIT = 400_000
_MC_DRAWS = 40_000


def auc(keepers: Sequence[float], rejects: Sequence[float]) -> float:
    """P(a random keeper > a random reject), ties counted half. Range 0.5 = no signal."""
    if not keepers or not rejects:
        raise ValueError("auc needs at least one keeper and one reject")
    wins = 0.0
    for k in keepers:
        for r in rejects:
            if k > r:
                wins += 1.0
            elif k == r:
                wins += 0.5
    return wins / (len(keepers) * len(rejects))


def _auc_fast(keep_idx: frozenset[int], values: list[float], n1: int, n2: int) -> float:
    wins = 0.0
    for i, vi in enumerate(values):
        if i not in keep_idx:
            continue
        for j, vj in enumerate(values):
            if j in keep_idx:
                continue
            if vi > vj:
                wins += 1.0
            elif vi == vj:
                wins += 0.5
    return wins / (n1 * n2)


def power_floor(n_keep: int, n_reject: int) -> float:
    """The smallest p-value this sample size can ever produce, two-sided.

    ``2 / C(N, n1)`` — the most extreme possible split and its mirror image, out of all
    possible splits. If this is above your alpha, no feature can be called significant here.
    """
    if n_keep < 1 or n_reject < 1:
        raise ValueError("need at least one of each")
    return min(1.0, 2.0 / math.comb(n_keep + n_reject, n_keep))


def min_n_for_significance(alpha: float = 0.05) -> int:
    """Smallest balanced group size where an exact test can reach ``alpha``.

    With k keepers and k rejects the floor is ``2 / C(2k, k)``. Solve for k. At alpha=0.05
    this returns 4 — the number worth telling him, because it converts a vague "collect more
    keepers" into a finish line.
    """
    for k in range(1, 40):
        if power_floor(k, k) < alpha:
            return k
    raise ValueError(f"no balanced group size under 40 reaches alpha={alpha}")


def permutation_p(
    keepers: Sequence[float],
    rejects: Sequence[float],
    *,
    seed: int = 0,
) -> tuple[float, int, bool]:
    """Two-sided exact permutation p for the AUC statistic.

    Returns ``(p, permutations_used, was_exact)``. Falls back to Monte Carlo with a fixed
    seed only when the full enumeration is too large to run; the seed is fixed so the same
    data always yields the same answer, and ``was_exact`` says which method produced it.
    """
    values = list(keepers) + list(rejects)
    n1, n2 = len(keepers), len(rejects)
    n = n1 + n2
    observed = abs(auc(keepers, rejects) - 0.5)
    tol = 1e-12

    total = math.comb(n, n1)
    hits = 0
    if total <= _EXACT_LIMIT:
        for combo in itertools.combinations(range(n), n1):
            stat = abs(_auc_fast(frozenset(combo), values, n1, n2) - 0.5)
            if stat >= observed - tol:
                hits += 1
        return hits / total, total, True

    rng = random.Random(seed)
    idx = list(range(n))
    for _ in range(_MC_DRAWS):
        rng.shuffle(idx)
        stat = abs(_auc_fast(frozenset(idx[:n1]), values, n1, n2) - 0.5)
        if stat >= observed - tol:
            hits += 1
    return (hits + 1) / (_MC_DRAWS + 1), _MC_DRAWS, False


def holm(pvalues: dict[str, float]) -> dict[str, float]:
    """Holm-Bonferroni adjusted p-values. Uniformly more powerful than plain Bonferroni."""
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    m = len(items)
    adjusted: dict[str, float] = {}
    running = 0.0
    for rank, (name, p) in enumerate(items):
        value = min(1.0, (m - rank) * p)
        running = max(running, value)
        adjusted[name] = running
    return adjusted


@dataclass(frozen=True, slots=True)
class FeatureResult:
    name: str
    auc: float
    p_raw: float
    p_adjusted: float
    direction: str          # "higher in keepers" | "lower in keepers" | "none"
    n_keep: int
    n_reject: int
    exact: bool
    keep_values: tuple[float, ...] = ()
    reject_values: tuple[float, ...] = ()

    @property
    def significant(self) -> bool:
        return self.p_adjusted < 0.05

    def describe(self) -> str:
        return (
            f"{self.name:22s} AUC {self.auc:.2f}  p {self.p_raw:.4f}  "
            f"adj {self.p_adjusted:.4f}  {self.direction}"
        )


@dataclass(slots=True)
class ValidationReport:
    n_keep: int
    n_reject: int
    floor: float
    results: list[FeatureResult] = field(default_factory=list)
    note: str = ""

    @property
    def underpowered(self) -> bool:
        return self.floor >= 0.05

    @property
    def conclusive(self) -> list[FeatureResult]:
        return [r for r in self.results if r.significant]


def validate(
    keep_rows: Sequence[dict[str, float]],
    reject_rows: Sequence[dict[str, float]],
    *,
    names: Sequence[str] | None = None,
) -> ValidationReport:
    """Test every feature against the keeper/reject split.

    A feature missing from some rows is skipped rather than imputed: a feature we cannot
    measure everywhere cannot be validated, and filling the hole with a mean would manufacture
    exactly the separation we are trying to detect.
    """
    if not keep_rows or not reject_rows:
        raise ValueError("need at least one keeper and one reject to test anything")

    feature_names = list(names or sorted(set(keep_rows[0]) & set(reject_rows[0])))
    floor = power_floor(len(keep_rows), len(reject_rows))

    raw: dict[str, float] = {}
    collected: dict[str, FeatureResult] = {}
    for name in feature_names:
        keepers = [r[name] for r in keep_rows if name in r]
        rejects = [r[name] for r in reject_rows if name in r]
        if len(keepers) < len(keep_rows) or len(rejects) < len(reject_rows):
            continue
        if len(set(keepers) | set(rejects)) < 2:
            continue  # constant feature: no information, and AUC is undefined

        a = auc(keepers, rejects)
        p, _used, exact = permutation_p(keepers, rejects)
        raw[name] = p
        direction = (
            "none" if abs(a - 0.5) < 1e-9
            else ("higher in keepers" if a > 0.5 else "lower in keepers")
        )
        collected[name] = FeatureResult(
            name=name, auc=a, p_raw=p, p_adjusted=1.0, direction=direction,
            n_keep=len(keepers), n_reject=len(rejects), exact=exact,
            keep_values=tuple(keepers), reject_values=tuple(rejects),
        )

    adjusted = holm(raw)
    results = [
        FeatureResult(
            name=r.name, auc=r.auc, p_raw=r.p_raw, p_adjusted=adjusted.get(r.name, 1.0),
            direction=r.direction, n_keep=r.n_keep, n_reject=r.n_reject, exact=r.exact,
            keep_values=r.keep_values, reject_values=r.reject_values,
        )
        for r in collected.values()
    ]
    results.sort(key=lambda r: r.p_adjusted)

    need = min_n_for_significance()
    if floor >= 0.05:
        note = (
            f"Underpowered: with {len(keep_rows)} keepers and {len(reject_rows)} rejects the "
            f"smallest possible p-value is {floor:.3f}. Nothing here can reach 0.05, so every "
            f"row below is uninformative by construction — not evidence of no effect. "
            f"Reach {need} keepers and {need} rejects before reading this table."
        )
    else:
        note = (
            f"Sample is large enough to detect a perfect separation (floor {floor:.4f}). "
            f"Read the adjusted column; raw p-values across {len(results)} features would "
            f"produce a false positive most runs."
        )
    return ValidationReport(
        n_keep=len(keep_rows), n_reject=len(reject_rows), floor=floor,
        results=results, note=note,
    )
