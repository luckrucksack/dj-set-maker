"""Turning measurements into a ranking, and being honest about the arithmetic.

The composite score is a weighted mean of five 0..1 sub-scores. **The weights and the thresholds
below are hand-set, not fitted.** That is deliberate and it is temporary: W8's standing rule is no
weight-fitting until there are ~20 ledger verdicts, because the last time a metric was tuned on
eight examples it learned to prefer the safe pairs and missed six of eight keepers. A fitted
scorer would be a confident scorer built on nothing.

So the config is a dataclass with named fields, it is printed with every result, and changing it is
a one-line edit rather than a hidden constant. When the verdicts exist, this is the thing that
changes — not the metrics, which are measurements either way.

Gates run before scoring and are reported, never silent. A window that fails a gate is not "a bad
loop"; it is not a loop at all, and the difference matters when you are debugging a ranking.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

import numpy as np

from .grid import LoopWindow
from .metrics import LoopMetrics

_EPS = 1e-12


@dataclass(frozen=True, slots=True)
class Scoring:
    """Thresholds derived from the library, weights not fitted to any verdict.

    **What "not fitted" means here.** The thresholds below are set at percentiles of the measured
    distribution of every accepted window in `candidates_v5.db` (194 recordings, 9 150 candidates,
    568 accepted, run 2026-12-07). That is scale calibration: it decides where a metric's 0 and 1
    sit so the sub-scores actually spread, and it is reproducible by re-running the tool. It is not
    fitting a preference: no verdict from Chris's ears is involved, and the weights were not
    touched to make a ranking look better. The W8 rule — no weight-fitting until ~20 ledger
    verdicts — is intact.

    The one weight that moved is `splice`, and it moved because of a measurement, not a taste:
    `edge_residue` is 0.000 at the median and below 0.03 at the 95th percentile, so 95 % of
    accepted windows score exactly 1.0 on splice. A 0.30 weight on a term that is 1.0 for 95 % of
    candidates is 0.30 of constant added to every score. It now carries 0.20, and the difference
    went to `pulse`, which spreads from 0.00 to 1.00 and is the axis that actually separates a
    groove from a wash.

    Every number is printed with every result via `as_dict()`, and `calibration` records the run
    it came from so a later re-derivation is checkable rather than mysterious.
    """

    # Seam residue at which splice scores zero. 0.03 = the 95th percentile of accepted windows.
    splice_tolerance: float = 0.03
    # A residue above this is not a loop, it is a cut. Gated, not merely penalised.
    splice_gate: float = 0.50
    # Onset contrast (on-beat / between-beat): knee where scoring starts, target where it maxes.
    # 1.2 and 2.2 are the 25th and 75th percentiles of accepted windows.
    pulse_knee: float = 1.2
    pulse_target: float = 2.2
    # Energy drift in dB per bar at which steadiness scores zero. 4.8 = the 95th percentile of
    # |slope| over accepted windows.
    stability_span_db: float = 4.8
    # Coefficient of variation of beat energy at which the steadiness sub-score hits zero.
    stability_cv_span: float = 0.33
    # The same for spectral flatness, which legitimately varies more: 1.1 = its 95th percentile.
    flatness_cv_span: float = 1.1
    # Bar-to-bar onset-pattern cosine below which repetition scores zero. 0.80 = the 5th
    # percentile; the median loop repeats at 0.957, so this is the floor for "not repeating".
    repeat_floor: float = 0.80
    # Coolness proxy ranges, each from its own 5th and 95th percentile.
    onset_variety_range: tuple[float, float] = (0.906, 0.996)
    spectral_surprise_range: tuple[float, float] = (0.021, 0.370)
    # A peak crest of 1.0 means no partial stands out at all; 20 is a stab that owns the spectrum.
    peak_crest_range: tuple[float, float] = (1.0, 20.0)
    # Loop level below which nothing else is worth measuring.
    silence_dbfs: float = -50.0
    # Overlap fraction against an already-accepted loop above which a candidate is suppressed.
    max_overlap: float = 0.50
    # Weight of each sub-score. Must sum to 1.
    weights: tuple[tuple[str, float], ...] = (
        ("splice", 0.20),
        ("pulse", 0.25),
        ("stability", 0.20),
        ("repeat", 0.15),
        ("cool", 0.20),
    )
    calibration: str = (
        "percentiles of 568 accepted windows over 194 recordings, candidates_v5.db, 2026-12-07; "
        "weights unfitted to any listening verdict"
    )

    def __post_init__(self) -> None:
        total = sum(w for _, w in self.weights)
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"scoring weights must sum to 1.0, got {total!r}")

    @property
    def weight_map(self) -> dict[str, float]:
        return dict(self.weights)

    def as_dict(self) -> dict[str, object]:
        return {
            "splice_tolerance": self.splice_tolerance,
            "splice_gate": self.splice_gate,
            "pulse_knee": self.pulse_knee,
            "pulse_target": self.pulse_target,
            "stability_span_db": self.stability_span_db,
            "stability_cv_span": self.stability_cv_span,
            "flatness_cv_span": self.flatness_cv_span,
            "repeat_floor": self.repeat_floor,
            "onset_variety_range": list(self.onset_variety_range),
            "spectral_surprise_range": list(self.spectral_surprise_range),
            "peak_crest_range": list(self.peak_crest_range),
            "silence_dbfs": self.silence_dbfs,
            "max_overlap": self.max_overlap,
            "weights": dict(self.weights),
            "fitted": False,
            "calibration": self.calibration,
        }


def _clip01(x: float) -> float:
    return float(min(1.0, max(0.0, x)))


@dataclass(frozen=True, slots=True)
class Scored:
    """Sub-scores plus the composite. Kept separate so a ranking can be argued with."""

    splice: float
    pulse: float
    stability: float
    repeat: float
    cool: float
    total: float

    def as_dict(self) -> dict[str, float]:
        return {
            "splice": self.splice,
            "pulse": self.pulse,
            "stability": self.stability,
            "repeat": self.repeat,
            "cool": self.cool,
            "total": self.total,
        }


def _ramp(value: float, lo: float, hi: float) -> float:
    """0 below `lo`, 1 above `hi`, linear between. The one place a range becomes a score."""
    if hi <= lo:
        return 1.0 if value >= hi else 0.0
    return _clip01((value - lo) / (hi - lo))


def sub_scores(m: LoopMetrics, cfg: Scoring) -> Scored:
    splice = 1.0 - _clip01(m.edge_residue / cfg.splice_tolerance)
    pulse = _clip01((m.pulse_alignment - cfg.pulse_knee) / max(cfg.pulse_target - cfg.pulse_knee, _EPS))

    slope_term = 1.0 - _clip01(abs(m.energy_slope_db_per_bar) / cfg.stability_span_db)
    cv_term = 1.0 - _clip01(m.energy_cv / cfg.stability_cv_span)
    flat_term = 1.0 - _clip01(m.flatness_cv / cfg.flatness_cv_span)
    stability = (slope_term + cv_term + flat_term) / 3.0

    repeat = _ramp(m.self_similarity, cfg.repeat_floor, 1.0)

    # Three proxies, each on its own measured range, averaged. None of them is "coolness"; they
    # are three things that correlate with a loop being worth hearing twice.
    variety = _ramp(m.onset_variety, *cfg.onset_variety_range)
    surprise = _ramp(m.spectral_surprise, *cfg.spectral_surprise_range)
    crest = _ramp(m.peak_crest, *cfg.peak_crest_range)
    cool = (variety + surprise + crest) / 3.0

    w = cfg.weight_map
    total = (
        w["splice"] * splice
        + w["pulse"] * pulse
        + w["stability"] * stability
        + w["repeat"] * repeat
        + w["cool"] * cool
    )
    return Scored(
        splice=splice, pulse=pulse, stability=stability, repeat=repeat, cool=cool, total=total
    )


def gate(window: LoopWindow, m: LoopMetrics, cfg: Scoring) -> str | None:
    """Return the reason this window is not a loop, or None if it passes."""
    if m.rms_dbfs < cfg.silence_dbfs:
        return "silent"
    if window.off_beat:
        return "off-beat"
    if m.edge_residue > cfg.splice_gate:
        return "splice"
    return None


def _overlap_fraction(a: LoopWindow, b: LoopWindow) -> float:
    overlap = min(a.end_s, b.end_s) - max(a.start_s, b.start_s)
    if overlap <= 0:
        return 0.0
    return float(overlap / max(min(a.duration_s, b.duration_s), _EPS))


@dataclass(slots=True)
class Ranking:
    accepted: list[tuple[LoopWindow, LoopMetrics, Scored]] = field(default_factory=list)
    gated: list[tuple[LoopWindow, str]] = field(default_factory=list)
    suppressed: int = 0

    @property
    def n_candidates(self) -> int:
        return len(self.accepted) + len(self.gated) + self.suppressed


def rank(
    items: Iterable[tuple[LoopWindow, LoopMetrics, Scored]],
    cfg: Scoring,
    *,
    top: int | None = None,
) -> Ranking:
    """Sort by score, then take distinct loops by suppressing heavy overlap.

    Sorting is on `(-total, start_s, n_bars)` — the last two are there so that a tie is broken by
    position rather than by whatever order the candidates happened to be enumerated in. Two runs
    over the same track therefore return the same list, which is the determinism rule this project
    holds everywhere else.
    """
    ordered = sorted(items, key=lambda it: (-it[2].total, it[0].start_s, it[0].n_bars))
    out = Ranking()
    for window, metrics, scored in ordered:
        reason = gate(window, metrics, cfg)
        if reason is not None:
            out.gated.append((window, reason))
            continue
        if any(_overlap_fraction(window, kept[0]) > cfg.max_overlap for kept in out.accepted):
            out.suppressed += 1
            continue
        out.accepted.append((window, metrics, scored))
        if top is not None and len(out.accepted) >= top:
            break
    return out
