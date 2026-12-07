"""The loop Chris asked for: after the first pass, look again and quote it down.

    "maybe add a loop that looks for those unwanted artifacts after the first pass and
    further quotes them down without affecting the sounds we do want too much"

and then, on how to judge it:

    "If something is left over we don't want, it's better to try a different method or
    whatever to knock it down more rather than ditching it out of hand. But we start
    fucking up the part we want to keep, sometimes we may have to abandon an idea."

So this is not "a gate, iterated". It is a **ladder**: an ordered set of methods, each
applied to the current estimate, each measured, each rung logged whether it was kept or
not. Three rules, all of them his:

1. **Leftover unwanted → escalate.** A rung that leaves bleed behind does not fail; it
   hands the residue to the next method. Stopping because one mask ran out of ideas is
   the "cheap pattern matching" he warned about.
2. **Harm to wanted → sweep before abandoning.** A method that trips the harm budget at
   its aggressive setting is retried gentler before it is judged. A method is abandoned
   only when every setting it offers is harmful or useless — and the abandonment is
   recorded with the numbers that justified it.
3. **Every threshold is a dial with a recorded default.** ``HarmBudget``, ``min_gain_db``
   and ``target_db`` are parameters, they appear in every report, and none is phrased as
   "always" or "never".

The rungs, strongest first
==========================
``wiener``
    Reference-channel adaptive subtraction (see :mod:`djset.surgery.wiener`). The leftover
    voice is a *filtered copy* of a stem we already hold, so this is linear prediction, not
    modelling. Measured −19.3 dB median on the corpus. This rung exists because the
    dominance masks below only reach −5 dB; putting the strong method first means the
    later rungs work on what it leaves, not on the raw pass-1 stem.
``bin``
    Per-bin dominance mask. Selective, protects loud bins, blind to band-wide problems.
    Measured 2.6–12 dB per mid band and ~0 dB in the bass, because bass bins dominate
    themselves.
``band``
    Band-level dominance. Blunter and it *does* reach the bass — which is why it is also
    the rung most likely to trip the harm budget, and why it is swept before it is judged.
``iter``
    ``bin`` again on its own output: gating lowers wanted power in a bin, which raises
    dominance there, which lets the next pass go deeper.
``mid_side``
    ``bin`` in mid/side. For ping-pong-era records — Chris's core repertoire — hard-panned
    instruments live almost entirely in the side channel.
``model_swap``
    Documented, not implemented: re-separate with a different model (BS/Mel-RoFormer) and
    re-run. It belongs on the ladder because it is the only rung that changes the *ceiling*,
    and it carries a warning — every bleed number measured before it is invalidated,
    because they are all model-specific.

Determinism
===========
No RNG, fixed order, float32 throughout, closed-form measurement. The same two stems in
give the same bytes out; ``tests/unit/test_surgery_loop.py`` pins it with a hash.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable

import numpy as np

from .bleed import MIN_REFERENCE_DB, bleed_margin, reference_level_db
from .gate import GateConfig, SuppressionResult, build_gain, suppress
from .measure import HarmBudget, StemNumbers, evaluate
from .wiener import WienerConfig, subtract

__all__ = ["LadderResult", "Method", "Rung", "methods", "run"]

REPORT_BANDS = 24
"""Band resolution of every reported profile — a decision, not an accident.

``evaluate`` defaults to 24 bands and was never passed ``config.n_bands``, so ``--bands``
changed what the ladder *selected* while every reported profile stayed 24. That was harmless
but unstated, and stating it is what stops the next reader from "fixing" the inconsistency and
silently shifting every published table. Selection resolution and reporting resolution are
deliberately different: the gate wants coarse bands, the numbers read better fine.
"""


@dataclass(frozen=True)
class Method:
    """One rung: its name, why it exists, and the settings it offers, aggressive first."""

    name: str
    why: str
    settings: tuple[tuple[str, object], ...]
    kind: str = "gate"
    """``gate`` (dominance mask) or ``wiener`` (adaptive subtraction)."""


@dataclass(frozen=True)
class Rung:
    """One attempt: what was tried, what it measured, and whether it was kept."""

    rung: int
    method: str
    setting: str
    score_db: float
    """Improvement over the stem this rung was applied to."""
    level_delta_db: float
    removed_db: float
    bleed_db: float | None
    """Ground-truth bleed, only when the bench supplied the true sources."""
    margin_db: float | None
    """Reference-free bleed, always available on real stems."""
    harm_violations: tuple[str, ...]
    accepted: bool
    reason: str

    def as_row(self) -> str:
        g = f"{self.bleed_db:+7.1f}" if self.bleed_db is not None else "      —"
        m = f"{self.margin_db:+7.1f}" if self.margin_db is not None else "      —"
        return (
            f"  {self.rung:>2}  {self.method:<9} {self.setting:<13} "
            f"{self.score_db:+6.2f} {g} {m} {self.level_delta_db:+7.2f} "
            f"{self.removed_db:+7.1f}  {'keep' if self.accepted else self.reason}"
        )


@dataclass(frozen=True)
class LadderResult:
    audio: np.ndarray
    rungs: tuple[Rung, ...]
    kept: tuple[int, ...]
    """Indices of the rungs that were kept, in order — the path actually taken."""
    converged: bool
    reason: str
    numbers: StemNumbers
    """Final measurement against the original pass-1 stem."""
    result: SuppressionResult | None
    """The last dominance-mask result, for its gain map. ``None`` if only Wiener rungs ran."""

    def table(self) -> str:
        head = (
            " rung method    setting        score   bleed  margin   level removed  verdict\n"
            "                                 (dB)    (dB)    (dB)    (dB)    (dB)\n"
            "---------------------------------------------------------------------------"
        )
        return "\n".join([head, *(r.as_row() for r in self.rungs)])

    def path(self) -> str:
        return (
            " → ".join(f"{self.rungs[i].method}({self.rungs[i].setting})" for i in self.kept)
            or "none"
        )


def methods(config: GateConfig, *, n_methods: int = 6) -> tuple[Method, ...]:
    """The ladder, built from a base config so every rung inherits the same STFT."""

    def g(**kw: object) -> GateConfig:
        return replace(config, **kw)

    def w(**kw: object) -> WienerConfig:
        return WienerConfig(stft=config.stft, **kw)  # type: ignore[arg-type]

    ladder = [
        Method(
            "wiener",
            "adaptive subtraction: the leftover voice is a filtered copy of a stem we have",
            (
                ("strong", w(strength=1.0)),
                ("gentle", w(strength=0.6)),
                ("ungated", w(strength=1.0, gate=False)),
            ),
            kind="wiener",
        ),
        Method(
            "bin",
            "per-bin dominance: selective, protects loud bins, blind to band-wide problems",
            (
                ("depth=0.90", g(depth=0.90)),
                ("depth=0.60", g(depth=0.60)),
                ("depth=0.35", g(depth=0.35)),
            ),
        ),
        Method(
            "band",
            "band-level dominance: reaches what per-bin cannot, at the cost of bluntness",
            (
                ("band=1.00", g(band_consistency=1.0)),
                ("band=0.70", g(band_consistency=0.7)),
                ("band=0.40", g(band_consistency=0.4)),
            ),
        ),
        Method(
            "iter",
            "the bin rung on its own output: gating raises dominance, which allows depth",
            (("depth=0.90", g(depth=0.90)), ("depth=0.60", g(depth=0.60))),
        ),
        Method(
            "mid_side",
            "mid/side: ping-pong records put hard-panned instruments in the side channel",
            (
                ("mid+0.5", g(channel_mode="mid_side", mid_bias=0.5)),
                ("mid+0.2", g(channel_mode="mid_side", mid_bias=0.2)),
            ),
        ),
        Method(
            "model_swap",
            "re-separate with a stronger model; invalidates every prior bleed number",
            (),
            kind="manual",
        ),
    ]
    return tuple(ladder[:n_methods])


def _apply(
    kind: str, cfg: object, current: np.ndarray, unwanted: np.ndarray
) -> tuple[np.ndarray, SuppressionResult | None]:
    if kind == "wiener":
        assert isinstance(cfg, WienerConfig)
        return subtract(current, unwanted, cfg).audio, None
    assert isinstance(cfg, GateConfig)
    res = suppress(current, unwanted, cfg)
    return res.audio, res


def run(
    wanted: np.ndarray,
    unwanted: np.ndarray,
    *,
    config: GateConfig | None = None,
    budget: HarmBudget | None = None,
    ladder: tuple[Method, ...] | None = None,
    target_db: float | None = 6.0,
    min_gain_db: float = 0.3,
    true_wanted: np.ndarray | None = None,
    true_unwanted: np.ndarray | None = None,
    on_rung: Callable[[Rung], None] | None = None,
) -> LadderResult:
    """Walk the ladder, keeping every rung that helps and does not cost too much.

    ``target_db`` is the improvement that counts as done — a dial, not a law. ``None``
    walks the whole ladder and takes the best, which is what the bench does so the report
    shows every rung.

    ``true_wanted`` / ``true_unwanted`` are the ground-truth sources when they exist. With
    them the score is true bleed reduction; without them it is the reference-free
    band-limited margin from :mod:`djset.surgery.bleed`, and every report says which.
    """
    config = config or GateConfig()
    budget = budget or HarmBudget()
    ladder = ladder if ladder is not None else methods(config)

    source = np.asarray(wanted, dtype=np.float32)
    if source.ndim == 1:
        source = source[:, None]
    unwanted = np.asarray(unwanted, dtype=np.float32)
    if unwanted.ndim == 1:
        unwanted = unwanted[:, None]
    ground_truth = true_wanted is not None and true_unwanted is not None

    ref_db = reference_level_db(source, unwanted, cfg=config.stft)
    if not ground_truth and ref_db < MIN_REFERENCE_DB:
        # Measured need: rap-shook's vocal stem is −77.8 dBFS, and against it the fit
        # reported −8.3 dB of bleed with a 20 dB margin over chance, then subtracted noise
        # from a clean bed. Nothing here is measurable, so nothing here is attempted.
        return LadderResult(
            audio=source,
            rungs=(
                Rung(
                    rung=1,
                    method="guard",
                    setting=f"ref {ref_db:.1f} dB < floor {MIN_REFERENCE_DB:.0f} dB",
                    score_db=0.0,
                    level_delta_db=0.0,
                    removed_db=0.0,
                    bleed_db=None,
                    margin_db=None,
                    harm_violations=(),
                    accepted=False,
                    reason="not-measurable",
                ),
            ),
            kept=(),
            converged=False,
            reason="degenerate_reference",
            numbers=evaluate(source, source, cfg=config.stft, with_bands=False),
            result=None,
        )

    def bleed_of(x: np.ndarray) -> float:
        if ground_truth:
            assert true_wanted is not None and true_unwanted is not None
            return evaluate(
                x, x, cfg=config.stft, true_wanted=true_wanted,
                true_unwanted=true_unwanted, with_bands=False,
            ).bleed_db or 0.0
        return bleed_margin(x, unwanted, cfg=config.stft)

    current = source
    rungs: list[Rung] = []
    kept: list[int] = []
    reason = "ladder_end"
    converged = False
    total = 0.0
    last_res: SuppressionResult | None = None
    base_bleed = bleed_of(current)

    for method in ladder:
        if method.kind == "manual":
            # Recorded so the path shows where a model swap belongs, but it cannot be
            # executed here: it needs a separator, and it invalidates every number above.
            rungs.append(
                Rung(
                    rung=len(rungs) + 1,
                    method=method.name,
                    setting="—",
                    score_db=0.0,
                    level_delta_db=0.0,
                    removed_db=0.0,
                    bleed_db=None,
                    margin_db=None,
                    harm_violations=(),
                    accepted=False,
                    reason="manual",
                )
            )
            continue
        for setting_name, cfg in method.settings:
            before_bleed = bleed_of(current)
            audio, res = _apply(method.kind, cfg, current, unwanted)
            after_bleed = bleed_of(audio)
            score = before_bleed - after_bleed
            numbers = evaluate(
                audio, source, cfg=config.stft, with_bands=False, n_bands=REPORT_BANDS,
                true_wanted=true_wanted, true_unwanted=true_unwanted,
            )
            # Two clocks. Wanted-material harm is cumulative, against `source`: measuring
            # each step against the previous one lets sub-cap damage compound without
            # limit — measured end-to-end on `voc←barracuda`, where four rungs at -0.05,
            # -1.79, -3.14 and -4.52 dB each passed a 3 dB cap individually and left the
            # stem 4.52 dB down. The per-band scope is read from the original too, so the
            # protection boundary cannot drift as the ladder gates. Removal depth is
            # per-operation, against `current`, because that rule guards musical noise in
            # the cut being made now — reading it cumulatively rejected a path that took
            # 18 dB of bleed for 0.07 dB of level.
            violations = budget.violations(
                audio, source, unwanted, cfg=config.stft, previous=current
            )
            accepted = score >= min_gain_db and not violations
            why = "keep" if accepted else ("harm" if violations else "no-gain")

            rungs.append(
                Rung(
                    rung=len(rungs) + 1,
                    method=method.name,
                    setting=setting_name,
                    score_db=score,
                    level_delta_db=numbers.level_delta_db,
                    removed_db=numbers.removed_db,
                    bleed_db=numbers.bleed_db,
                    margin_db=None if ground_truth else after_bleed,
                    harm_violations=violations,
                    accepted=accepted,
                    reason=why,
                )
            )
            if on_rung is not None:
                on_rung(rungs[-1])

            if accepted:
                kept.append(len(rungs) - 1)
                current = audio
                if res is not None:
                    last_res = res
                total += score
                if target_db is not None and total >= target_db:
                    reason = "target"
                    converged = True
                break
            # Not accepted: next setting (the sweep), then the next method.
        if converged:
            break

    return LadderResult(
        audio=current,
        rungs=tuple(rungs),
        kept=tuple(kept),
        converged=converged,
        reason=reason,
        numbers=evaluate(
            current, source, cfg=config.stft, with_bands=ground_truth, n_bands=REPORT_BANDS,
            true_wanted=true_wanted, true_unwanted=true_unwanted,
        ),
        result=last_res,
    )
