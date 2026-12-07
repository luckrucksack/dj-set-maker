"""Measurement: how much unwanted content is in a stem, and how much wanted we broke.

Two questions, two rulers, and three false starts worth recording because they are the
kind of thing that ships silently as a plausible number.

False start 1 — broadband projection
====================================
``a = <target, ref> / <ref, ref>``. Reads −37 dB on ``rap-rebirth`` where the residue
table showed 95 % unwanted dominance in the midrange. Cause: pass-1 bleed is not a scaled
copy of the unwanted stem, it is that content through the separator's own mask, so its
phase differs and a broadband fit cancels.

False start 2 — per-band envelope correlation
=============================================
Fit the same coefficient on *band power envelopes* instead. Better, but it measures
macro-dynamics: the control experiment (``barracuda``'s bed against ``rap-rebirth``'s
vocal, two unrelated songs) scored −10.8 dB in the 125–238 Hz band, *higher* than the real
pairing's −14.8 dB. Music envelopes correlate with other music envelopes at r ≈ 0.3
regardless of content. Time-shifting the reference by a quarter, half and three quarters
of the track did not create a null either (−27, −25, −16 dB against a real −24 dB): the
correlation is global shape, not time alignment, so nothing that relies on envelope
correlation can tell bleed from two songs that merely breathe alike.

What works — complex two-reference least squares
================================================
The mixture is linear in its sources, so model the target as ``T = α·W + β·U + e`` in the
*complex* STFT domain, per band, with both references present in the fit. Then
``β`` is the bleed coefficient with the wanted component partialled out, which is the
confound the single-reference fit could not remove. Validated on known contamination
(``target = vocals + g·bed``): measured against true over 26 dB of range —

    g=0.01  −26.32 dB (true −26.44)      g=0.20  −3.28 dB (true −3.27)
    g=0.05  −12.73 dB (true −12.71)      g=0.50  −0.74 dB (true −0.74)

Worst error 0.15 dB, floor −41 dB. That is the ship number, and it requires the true
sources — so it comes from :mod:`bench.surgery_eval`, which builds mixtures from known
stems, not from a real track where no ground truth exists.

Harm — exact, not estimated
===========================
The gate is multiplicative, ``after = before · g``, and ``g`` is returned with the audio,
so the removed wanted energy is ``Σ|W|²(1−g)² / Σ|W|²`` with no projection and no error
bar. Reported three ways: level (audible), removed energy (surgical), per-band (a gate
that hollows 2 kHz is a specific failure a broadband number hides).

Reachable residual — the loop's proxy
=====================================
On a real track there is no ground truth, so the loop cannot use :func:`bleed_db`. What it
*can* measure is how much energy is left in the bins its own analysis called
unwanted-dominant: :func:`reachable_residual_db`. That is not a bleed number and is never
reported as one. It answers the one question the loop needs — "is there anything left that
this method could still reach?" — and it is exact, because the dominance map is right
there.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .spectral import StftConfig, band_matrix, erb_bands, stft

__all__ = [
    "HarmBudget",
    "StemNumbers",
    "band_bleed_db",
    "bleed_db",
    "evaluate",
    "level_delta_db",
    "reachable_residual_db",
    "removed_db",
    "spectral_delta_db",
]

_EPS = 1e-20
_FLOOR_DB = -41.0
"""Numerical floor of the complex LS fit, measured on a known-clean case."""


def _as2d(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    return x[:, None] if x.ndim == 1 else x


def _db(num: float, den: float) -> float:
    return 10.0 * np.log10(max(float(num), _EPS) / max(float(den), _EPS))


def _spec(x: np.ndarray, cfg: StftConfig) -> np.ndarray:
    """``(bins, frames, channels)`` complex spectrum."""
    x = _as2d(x)
    return np.stack([stft(x[:, ch], cfg)[:, :, 0] for ch in range(x.shape[1])], axis=2)


def _bands(cfg: StftConfig, n_bands: int) -> tuple[np.ndarray, np.ndarray]:
    edges = erb_bands(cfg, n_bands)
    return edges, band_matrix(cfg, edges, normalise=False)


def _two_ref_energy(
    target: np.ndarray, wanted: np.ndarray, unwanted: np.ndarray, cfg: StftConfig, bm: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Per-band ``(bleed energy, target energy)`` from the complex two-reference fit."""
    t, w, u = _spec(target, cfg), _spec(wanted, cfg), _spec(unwanted, cfg)
    n = min(t.shape[0], w.shape[0], u.shape[0])
    t, w, u = t[:n], w[:n], u[:n]
    nb = bm.shape[1]
    bleed = np.zeros(nb)
    total = np.zeros(nb)
    for k in range(nb):
        sel = bm[:, k] > 0
        if not sel.any():
            continue
        tv = t[sel].ravel()
        wv = w[sel].ravel()
        uv = u[sel].ravel()
        ww = np.vdot(wv, wv).real
        uu = np.vdot(uv, uv).real
        wu = np.vdot(uv, wv)
        rhs = np.array([np.vdot(wv, tv), np.vdot(uv, tv)])
        mat = np.array([[ww, np.conj(wu)], [wu, uu]])
        # Tikhonov scaled to the matrix trace: a band where a reference is silent must
        # yield coefficient 0, not a wild number.
        reg = 1e-12 * max(np.trace(mat).real, _EPS)
        try:
            coef = np.linalg.solve(mat + reg * np.eye(2), rhs)
        except np.linalg.LinAlgError:  # pragma: no cover - reg makes this unreachable
            coef = np.zeros(2, dtype=np.complex128)
        bleed[k] = (abs(coef[1]) ** 2) * uu
        total[k] = np.vdot(tv, tv).real
    return bleed, total


def bleed_db(
    target: np.ndarray,
    wanted: np.ndarray,
    unwanted: np.ndarray,
    *,
    cfg: StftConfig | None = None,
    n_bands: int = 24,
) -> float:
    """Unwanted content in ``target``, dB relative to ``target``'s energy.

    Requires the *true* wanted and unwanted sources, so it is a bench measurement, not
    something that can be computed on a real track. Clamped at :data:`_FLOOR_DB`.
    """
    cfg = cfg or StftConfig()
    _, bm = _bands(cfg, n_bands)
    bleed, total = _two_ref_energy(target, wanted, unwanted, cfg, bm)
    return max(_db(bleed.sum(), total.sum()), _FLOOR_DB)


def band_bleed_db(
    target: np.ndarray,
    wanted: np.ndarray,
    unwanted: np.ndarray,
    *,
    cfg: StftConfig | None = None,
    n_bands: int = 24,
) -> tuple[float, ...]:
    """Per-band unwanted content, dB relative to that band's own target energy."""
    cfg = cfg or StftConfig()
    _, bm = _bands(cfg, n_bands)
    bleed, total = _two_ref_energy(target, wanted, unwanted, cfg, bm)
    return tuple(max(_db(b, t), _FLOOR_DB) for b, t in zip(bleed, total))


def level_delta_db(after: np.ndarray, before: np.ndarray) -> float:
    """Change in total energy. 0.00 dB = same level; −0.5 dB = inaudible; −3 dB = a hole."""
    a = _as2d(after).astype(np.float64)
    b = _as2d(before).astype(np.float64)
    n = min(a.shape[0], b.shape[0])
    return _db(float((a[:n] ** 2).mean()), float((b[:n] ** 2).mean()))


def removed_db(after: np.ndarray, before: np.ndarray) -> float:
    """Energy of ``before − after`` relative to ``before``. Exact: the subtraction is."""
    a = _as2d(after).astype(np.float64)
    b = _as2d(before).astype(np.float64)
    n = min(a.shape[0], b.shape[0])
    d = b[:n] - a[:n]
    return _db(float((d**2).mean()), float((b[:n] ** 2).mean()))


def spectral_delta_db(
    after: np.ndarray, before: np.ndarray, *, cfg: StftConfig | None = None, n_bands: int = 24
) -> tuple[float, ...]:
    """Per-band change in level, dB. Negative = that band got quieter."""
    cfg = cfg or StftConfig()
    edges, bm = _bands(cfg, n_bands)
    a = _as2d(after)
    b = _as2d(before)
    nb = edges.shape[0]
    acc = np.zeros(nb)
    for ch in range(min(a.shape[1], b.shape[1])):
        pa = (np.abs(stft(a[:, ch], cfg)[:, :, 0]).astype(np.float64) ** 2).T @ bm
        pb = (np.abs(stft(b[:, ch], cfg)[:, :, 0]).astype(np.float64) ** 2).T @ bm
        # Per band. Summing the whole array first (as this did) collapsed the profile to one
        # number repeated nb times -- every band reported the same delta, so the function could
        # not tell a selective removal from a broadband one, which is the only thing it is for.
        acc += 10.0 * np.log10((pa.sum(axis=0) + 1e-30) / (pb.sum(axis=0) + 1e-30))
    return tuple(float(x / max(1, min(a.shape[1], b.shape[1]))) for x in acc)


def reachable_residual_db(after: np.ndarray, dominance: np.ndarray, cfg: StftConfig) -> float:
    """Energy left in bins the dominance map calls unwanted-dominant, relative to the
    stem's total energy *before* the cut.

    This is the loop's proxy, not a bleed measurement. ``dominance`` is the smoothed
    ``(bins, frames, channels)`` map from :func:`djset.surgery.gate.build_gain`; bins above
    0.5 are the ones a mask may legitimately touch.
    """
    a = _as2d(after)
    dom = np.asarray(dominance, dtype=np.float64)
    if dom.ndim == 2:
        dom = dom[:, :, None]
    power = np.zeros(dom.shape, dtype=np.float64)
    for ch in range(min(a.shape[1], dom.shape[2])):
        p = np.abs(stft(a[:, ch], cfg)[:, :, 0]).astype(np.float64) ** 2
        power[:, :, ch] = p[:, : dom.shape[1]]
    mask = dom > 0.5
    return _db(float((power * mask).sum()), float(power.sum()))


@dataclass(frozen=True)
class HarmBudget:
    """What "without affecting the sounds we do want too much" means, numerically.

    The subtlety that a naive budget gets wrong: a suppressor *is supposed to* change the
    band the unwanted content occupies. If the budget scores total level change, the one
    method that works gets rejected for doing its job — measured on ``rap-shook``, the
    Wiener rung was thrown out for −1.14 dB of total level, all of it in the band it was
    asked to clean.

    And a *fixed* protected band is just as wrong, in the other direction. Protecting
    300–5000 Hz is right when cleaning a bed; applied to a vocal stem it protects the very
    bass bleed the rung should remove, and the ladder rejected a near-perfect subtraction
    on every loud contamination case in the mechanism bench because of it.

    So the scope is **derived from the material, not declared**. Per band, ask how much of
    that band's energy is unwanted. Where the unwanted is weak (``dominance`` below
    ``protect_below``) any change is almost certainly damage, and the band is protected.
    Where the unwanted is strong, removing energy there *is* the job, and the only cap is
    a sanity limit. That rule reads the same for a bed or a vocal, and it cannot drift out
    of step with what the mask is actually doing.

    Three dials, defaults recorded with reasons:

    ``max_protected_loss_db`` (0.5)
        In bands the unwanted barely occupies, the wanted material should be untouched.
        0.5 dB is where a drum or bass level change becomes audible against a full mix.
    ``max_removed_db`` (−12)
        Even where the unwanted dominates, removing more than 94 % of the energy means the
        method deleted the region rather than a bleed copy.
    ``max_band_loss_db`` (3)
        No single protected band may lose more than 3 dB. A gate that hollows one region
        is a specific failure a broadband number hides.

    These are dials, not laws. A method that trips one at its aggressive setting is swept
    gentler before it is judged — that is Chris's rule, and it is why ``methods()`` offers
    a sweep per rung.
    """

    protect_below: float = 0.25
    """Bands whose unwanted share is under this are protected outright."""
    max_protected_loss_db: float = 0.5
    max_removed_db: float = -12.0
    max_band_loss_db: float = 3.0
    max_total_loss_db: float = 3.0
    """Whole-stem sanity cap, whatever the bands say.

    Measured need: with a loud contaminant (``blondie-tide``'s bed at g=0.05 against a
    quiet vocal) almost every band is unwanted-dominant, so the per-band rule called the
    whole spectrum fair game and accepted a rung that cut the stem by **−14.35 dB** for
    +3.1 dB of bleed. The per-band rule was right about each band and wrong about the
    stem. 3 dB is the point where a listener hears the part disappear rather than
    improve, and it is deliberately blunter than the band rules: it exists to catch the
    case they cannot.
    """

    def violations(
        self,
        after: np.ndarray,
        before: np.ndarray,
        unwanted: np.ndarray,
        *,
        cfg: StftConfig | None = None,
        n_bands: int = 24,
        previous: np.ndarray | None = None,
    ) -> tuple[str, ...]:
        """Which limits this step breaks.

        Two clocks, deliberately, because the two questions have different answers:

        * **Harm to wanted material is cumulative.** ``before`` is the *original* stem, so
          total level loss, protected-band loss and per-band loss all answer "how much of
          the record is gone", not "how much this step took". A per-step reading of these
          lets sub-cap damage compound without limit: on a real pass-1 vocal, four rungs at
          −0.05, −1.79, −3.14 and −4.52 dB each passed a 3 dB cap and the stem finished
          4.52 dB down.
        * **Removal depth is per-operation.** ``max_removed_db`` exists to keep spectral
          subtraction's musical noise out of the result, and that risk belongs to the cut
          being made now, against the state it is being made on (``previous``). Read
          cumulatively it forbids the thing the ladder is for — a multi-rung path removing
          18 dB of bleed was rejected as "removed −18.3 dB < −12.0 dB" even though it cost
          0.07 dB of level. Caught by re-measuring the mechanism bench: six cases lost up to
          7.5 dB of suppression for 0.01 dB of damage relief.

        ``previous`` defaults to ``before``, which is the single-step case.
        """
        cfg = cfg or StftConfig()
        edges = erb_bands(cfg, n_bands)
        bm = band_matrix(cfg, edges, normalise=False)
        a, b, u = _as2d(after), _as2d(before), _as2d(unwanted)
        prev = _as2d(previous) if previous is not None else b

        def band_power(x: np.ndarray) -> np.ndarray:
            acc = np.zeros(bm.shape[1])
            for ch in range(x.shape[1]):
                spec = np.abs(stft(x[:, ch], cfg)[:, :, 0]).astype(np.float64) ** 2
                acc += (spec.T @ bm).sum(0)
            return acc

        pa, pb, pu = band_power(a), band_power(b), band_power(u)
        dominance = pu / (pu + pb + _EPS)
        protected = dominance < self.protect_below

        problems: list[str] = []
        total_loss = _db(pa.sum(), pb.sum())
        if total_loss < -self.max_total_loss_db:
            problems.append(
                f"total level {total_loss:+.2f} dB < -{self.max_total_loss_db} dB"
            )
        if protected.any() and pb[protected].sum() > 0:
            loss = _db(pa[protected].sum(), pb[protected].sum())
            if loss < -self.max_protected_loss_db:
                problems.append(
                    f"protected-band level {loss:+.2f} dB "
                    f"< -{self.max_protected_loss_db} dB"
                )
            worst = min(_db(x, y) for x, y in zip(pa[protected], pb[protected]) if y > 0)
            if worst < -self.max_band_loss_db:
                problems.append(f"band loss {worst:+.1f} dB < -{self.max_band_loss_db} dB")
        touched = ~protected
        if touched.any():
            p_prev = band_power(prev)
            if p_prev[touched].sum() > 0:
                removed = _db(pa[touched].sum(), p_prev[touched].sum())
                if removed < self.max_removed_db:
                    problems.append(
                        f"removed {removed:+.1f} dB < {self.max_removed_db} dB"
                    )
        return tuple(problems)

    def ok(
        self,
        after: np.ndarray,
        before: np.ndarray,
        unwanted: np.ndarray,
        *,
        cfg: StftConfig | None = None,
        previous: np.ndarray | None = None,
    ) -> bool:
        return not self.violations(after, before, unwanted, cfg=cfg, previous=previous)


@dataclass(frozen=True)
class StemNumbers:
    """One measurement of one stem, against the pass-1 input."""

    level_delta_db: float
    removed_db: float
    spectral_delta_db: tuple[float, ...]
    bleed_db: float | None = None
    """Only present when the true sources were supplied (bench runs)."""
    band_bleed_db: tuple[float, ...] = ()
    reachable_db: float | None = None
    """Loop proxy: energy left in unwanted-dominant bins."""

    def as_dict(self) -> dict[str, object]:
        out: dict[str, object] = {
            "level_delta_db": round(self.level_delta_db, 3),
            "removed_db": round(self.removed_db, 2),
            "spectral_delta_db": [round(x, 2) for x in self.spectral_delta_db],
        }
        if self.bleed_db is not None:
            out["bleed_db"] = round(self.bleed_db, 2)
        if self.band_bleed_db:
            out["band_bleed_db"] = [round(x, 2) for x in self.band_bleed_db]
        if self.reachable_db is not None:
            out["reachable_db"] = round(self.reachable_db, 2)
        return out

    def summary(self) -> str:
        parts = [f"level {self.level_delta_db:+.2f} dB", f"removed {self.removed_db:+.1f} dB"]
        if self.bleed_db is not None:
            parts.insert(0, f"bleed {self.bleed_db:+.1f} dB")
        return ", ".join(parts)


def evaluate(
    after: np.ndarray,
    before: np.ndarray,
    *,
    cfg: StftConfig | None = None,
    n_bands: int = 24,
    true_wanted: np.ndarray | None = None,
    true_unwanted: np.ndarray | None = None,
    with_bands: bool = True,
) -> StemNumbers:
    """Measure a cut. Pass the true sources when you have them and get a bleed number."""
    cfg = cfg or StftConfig()
    bleed = band = None
    if true_wanted is not None and true_unwanted is not None:
        bleed = bleed_db(after, true_wanted, true_unwanted, cfg=cfg, n_bands=n_bands)
        if with_bands:
            band = band_bleed_db(after, true_wanted, true_unwanted, cfg=cfg, n_bands=n_bands)
    return StemNumbers(
        level_delta_db=level_delta_db(after, before),
        removed_db=removed_db(after, before),
        spectral_delta_db=spectral_delta_db(after, before, cfg=cfg, n_bands=n_bands),
        bleed_db=bleed,
        band_bleed_db=band or (),
    )
