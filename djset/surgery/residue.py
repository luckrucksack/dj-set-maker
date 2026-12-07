"""Residue analysis: where the unwanted stem's energy sits inside the wanted one.

This is the *diagnosis* half of the second pass. Before anything is cut, we answer the
question the tutor will be asked — "why is it cutting here?" — with numbers rather than
a sentence: per band, how much wanted power, how much unwanted power, and how much of
the wanted stem's energy is dominated by the unwanted one.

The dominance measure
---------------------
For each bin ``(f, t)``::

    d = Pu / (Pu + Pw)

where ``Pw`` and ``Pu`` are *smoothed* powers (see :mod:`djset.surgery.gate`). ``d`` is
the fraction of the local energy that the unwanted stem explains. ``d = 1`` means the
bin is pure unwanted, ``d = 0`` pure wanted, ``d = 0.5`` an even split that no mask can
resolve without guessing.

``d`` is not a probability and this module never treats it as one. It is a ratio of two
model estimates, and both estimates carry the pass-1 separator's own error. The honest
reading is comparative: a band at ``d = 0.8`` has four times the unwanted power of
wanted, and cutting it will remove four units of unwanted for every one of wanted.

Why report at all
-----------------
Chris's complaint is "we still hear the instruments we minimised". The reason that
happens is not that the gate is too weak — it is that the residue is *concentrated*:
vocal bleed in a bed lives mostly in 1–4 kHz while the bed's own content sits below and
above it. A single broadband gain either misses the bleed or guts the bed. So the
report exists to show the shape of the problem before a curve is fitted to it.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .spectral import StftConfig, band_matrix, erb_bands, stft

__all__ = ["BandStat", "ResidueReport", "analyse"]

_EPS = 1e-12


def _db(x: float | np.floating, ref: float = 1.0) -> float:
    v = float(np.asarray(x, dtype=np.float64)) / ref
    return 10.0 * np.log10(max(v, _EPS))


@dataclass(frozen=True)
class BandStat:
    """One band's worth of the answer, in the units the mixer thinks in."""

    lo_hz: float
    hi_hz: float
    wanted_db: float
    unwanted_db: float
    dominance: float
    """Energy-weighted unwanted fraction in this band, 0..1."""
    share: float
    """Fraction of the *unwanted* stem's total energy that lands in this band."""

    def as_row(self) -> str:
        return (
            f"{self.lo_hz:7.0f}-{self.hi_hz:<7.0f} "
            f"{self.wanted_db:8.1f} {self.unwanted_db:8.1f} "
            f"{self.dominance:9.3f} {100.0 * self.share:6.1f}%"
        )


@dataclass(frozen=True)
class ResidueReport:
    """Where unwanted energy lives, and how much of it a dominance gate can reach."""

    bands: tuple[BandStat, ...]
    wanted_total_db: float
    unwanted_total_db: float
    dominance: float
    """Broadband energy-weighted unwanted fraction."""
    reachable: float
    """Share of unwanted energy in bins that are unwanted-dominant (``d > 0.5``).

    This is the ceiling on any mask that refuses to cut wanted-dominant bins: the rest
    of the unwanted energy is hidden under wanted content and a mask cannot get it
    without taking wanted signal with it. If this number is low, no amount of gating
    depth will help and the fix is a better pass-1 separator, not a stronger gate.
    """
    worst_band: BandStat

    def table(self) -> str:
        head = (
            "   band (Hz)    wanted    unwanted    dom     share\n"
            "                 (dB)       (dB)\n"
            "---------------------------------------------------"
        )
        return "\n".join([head, *(b.as_row() for b in self.bands)])

    def as_dict(self) -> dict[str, object]:
        return {
            "wanted_total_db": round(self.wanted_total_db, 2),
            "unwanted_total_db": round(self.unwanted_total_db, 2),
            "dominance": round(self.dominance, 4),
            "reachable": round(self.reachable, 4),
            "worst_band_hz": [round(self.worst_band.lo_hz, 1), round(self.worst_band.hi_hz, 1)],
            "bands": [
                {
                    "lo_hz": round(b.lo_hz, 1),
                    "hi_hz": round(b.hi_hz, 1),
                    "wanted_db": round(b.wanted_db, 2),
                    "unwanted_db": round(b.unwanted_db, 2),
                    "dominance": round(b.dominance, 4),
                    "share": round(b.share, 4),
                }
                for b in self.bands
            ],
        }

    def summary(self) -> str:
        return (
            f"unwanted/wanted {self.unwanted_total_db - self.wanted_total_db:+.1f} dB, "
            f"dominance {self.dominance:.3f}, reachable {100.0 * self.reachable:.0f}% "
            f"(worst band {self.worst_band.lo_hz:.0f}-{self.worst_band.hi_hz:.0f} Hz "
            f"at d={self.worst_band.dominance:.2f})"
        )


def analyse(
    wanted: np.ndarray,
    unwanted: np.ndarray,
    *,
    cfg: StftConfig | None = None,
    n_bands: int = 24,
    dominance: np.ndarray | None = None,
) -> ResidueReport:
    """Report where ``unwanted``'s energy sits relative to ``wanted``.

    ``dominance`` lets the caller pass the already-smoothed per-bin ratio so the report
    and the gate are guaranteed to be talking about the same numbers. Omit it and the
    raw (unsmoothed) ratio is used — fine for a read-only diagnosis, wrong for judging a
    gate that smooths.
    """
    cfg = cfg or StftConfig(sample_rate=44100)
    w = stft(wanted, cfg)
    u = stft(unwanted, cfg)
    if w.shape != u.shape:
        raise ValueError(f"stems must be the same length: {w.shape} vs {u.shape}")

    pw = np.abs(w).astype(np.float32) ** 2
    pu = np.abs(u).astype(np.float32) ** 2
    # Sum over channels: the report is about content, not stereo placement.
    pw = pw.sum(axis=2)
    pu = pu.sum(axis=2)

    if dominance is None:
        dominance = pu / (pu + pw + _EPS)
    dominance = np.asarray(dominance, dtype=np.float32)
    if dominance.ndim == 3:
        dominance = dominance.mean(axis=2)

    bands = erb_bands(cfg, n_bands)
    # Indicator, not average: these numbers have to add up to the stem's total energy.
    bm = band_matrix(cfg, bands, normalise=False)
    # ``bm`` maps bins → bands, so it multiplies on the left of a (frames, bins) view.
    wanted_band = pw.T @ bm
    unwanted_band = pu.T @ bm

    total_w = float(wanted_band.sum()) + _EPS
    total_u = float(unwanted_band.sum()) + _EPS
    # Energy-weighted dominance per band: weight each bin by the unwanted power it
    # carries, because a band's mean ratio over empty bins is meaningless.
    dom_band = ((dominance * pu).T @ bm).sum(axis=0) / (
        unwanted_band.sum(axis=0) + _EPS
    )

    stats = tuple(
        BandStat(
            lo_hz=float(bands[b, 0]),
            hi_hz=float(bands[b, 1]),
            wanted_db=_db(wanted_band[:, b].sum(), total_w),
            unwanted_db=_db(unwanted_band[:, b].sum(), total_u),
            dominance=float(dom_band[b]),
            share=float(unwanted_band[:, b].sum() / total_u),
        )
        for b in range(bands.shape[0])
    )
    worst = max(stats, key=lambda s: s.share * s.dominance)
    reachable = float(((dominance > 0.5) * pu).sum() / total_u)

    return ResidueReport(
        bands=stats,
        wanted_total_db=0.0,
        unwanted_total_db=_db(total_u, total_w),
        dominance=float((dominance * pu).sum() / total_u),
        reachable=reachable,
        worst_band=worst,
    )
