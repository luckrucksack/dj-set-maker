"""Turn an AutoEq filter set into a real filter at the rate the render is actually running.

Three decisions worth stating, because each one is a place where a correction can be silently
wrong:

**Coefficients are re-derived at the render's sample rate, never reused across rates.** A biquad
is defined by (fc, Q, gain) *and* the rate its coefficients were computed at. A set designed at
48 kHz and applied at 44.1 kHz is a different filter: measured on the shipped Beats Studio Pro
profile, the blind application is 2.19 dB off at 5.3 kHz and 0.50 dB off on average, which is
audible as a slightly wrong peak in the presence region. Re-deriving is exact and costs nothing.

**The usable band is a limit of the measurement, not of the codec.** AutoEq's parametric optimizer
treats everything above 10 kHz as an average rather than a fit, because the response up there is
dominated by pinna and ear-canal geometry that differs per person — a precise per-individual
correction there is not meaningful. The band is therefore the same on every link. It was once
written as a transport cap, on the assumption that Bluetooth AAC truncates around 16 kHz; measured
with Apple's own encoder (`bench/aac_bandwidth.py`), 256 kbps is flat to 20 kHz and only 128 kbps
truncates, between 16 and 18 kHz. That measurement was right and the conclusion drawn from it was
wrong: the codec was never the constraint, and 16 kHz was a number invented to fit a story rather
than taken from anyone's practice. A profile carries a band, and any filter centred above it is
dropped — and named in the report, never dropped quietly. Dropping rather than allowing matters
because a filter is not a switch: a shelf at 12 kHz leaks its skirt down into the range where the
correction is still a fit.

**The preamp is honoured but not trusted.** AutoEq's preamp is sized for the cumulative boost of
its own filter set. It is applied here, and then the level is measured and re-pinned downstream
anyway, because "the preset said -3.8 dB" is not evidence about this particular material.

Filter shapes come from :class:`djset.mix.dsp.Biquad`, the same RBJ code the `eq` module in the
effects rack uses. One implementation, so a correction written in a flavour and a correction
loaded from AutoEq are the same arithmetic.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np

from djset.mix.dsp import Biquad

from .autoeq import AutoEqError, FilterSpec, GraphicCurve, ParametricSet
from .catalogue import FIT_LIMIT_HZ

__all__ = [
    "Correction",
    "FIRCorrection",
    "cascade_db",
    "design_correction",
    "fir_correction",
    "octave_grid",
]

#: A filter closer to Nyquist than this is unstable after the bilinear transform, not merely
#: inaccurate. The rack's `eq` module uses the same limit and says so the same way.
NYQUIST_FRACTION = 0.45


def octave_grid(lo: float = 20.0, hi: float = 20000.0, per_octave: int = 3) -> np.ndarray:
    """A 1/N-octave frequency grid — the resolution a gain curve is reported at."""
    n = int(math.floor(math.log2(hi / lo) * per_octave)) + 1
    return lo * 2.0 ** (np.arange(n) / per_octave)


def _clamp_fc(fc: float, sr: int, notes: list[str], label: str) -> float | None:
    limit = NYQUIST_FRACTION * sr
    if fc >= limit:
        notes.append(
            f"{label}: {fc:g} Hz is above {limit:g} Hz (the usable limit at {sr} Hz); dropped"
        )
        return None
    return fc


@dataclass(frozen=True)
class Correction:
    """A designed correction: the filters that survived, and what they do, measured.

    ``curve_db`` is the cascade's own magnitude response on a 1/3-octave grid up to the band
    limit — the "applied gain curve" the render report prints. ``max_boost_db`` is the largest
    value on a dense grid (1/24 octave, 20 Hz..band), so a sharp Q=6 peak cannot hide between
    two reported points. ``above_band_db`` is the largest deviation, signed, that the cascade still
    applies above the band limit: the skirt of a filter centred inside the band reaches up there,
    and that is exactly the energy the limit exists to keep out of the fit.
    """

    sos: np.ndarray | None            # (sections, 6) float64, or None for a true pass-through
    preamp_db: float
    applied: tuple[FilterSpec, ...]
    dropped: tuple[tuple[FilterSpec, str], ...]
    band_hz: float
    notes: tuple[str, ...]
    curve_hz: tuple[float, ...]
    curve_db: tuple[float, ...]
    max_boost_db: float
    max_boost_hz: float
    above_band_db: float
    source: str = ""

    @property
    def is_identity(self) -> bool:
        """True when nothing is applied: the engine then skips the filter entirely."""
        return self.sos is None or len(self.applied) == 0

    def as_dict(self) -> dict:
        return {
            "preamp_db": round(self.preamp_db, 2),
            "band_hz": round(self.band_hz, 1),
            "filters_applied": len(self.applied),
            "filters_dropped": [f"{f.kind}@{f.fc:g}Hz" for f, _ in self.dropped],
            "max_boost_db": round(self.max_boost_db, 2),
            "max_boost_hz": round(self.max_boost_hz, 1),
            "above_band_db": round(self.above_band_db, 2),
            "curve": [
                {"hz": round(h, 1), "db": round(g, 2)} for h, g in zip(self.curve_hz, self.curve_db)
            ],
            "notes": list(self.notes),
            "source": self.source,
        }


def _biquad_for(spec: FilterSpec, sr: int) -> Biquad:
    if spec.kind == "PK":
        return Biquad.peaking(sr, spec.fc, spec.gain_db, spec.q)
    if spec.kind == "LS":
        return Biquad.low_shelf(sr, spec.fc, spec.gain_db, spec.q)
    if spec.kind == "HS":
        return Biquad.high_shelf(sr, spec.fc, spec.gain_db, spec.q)
    if spec.kind == "LP":
        return Biquad.lowpass(sr, spec.fc, spec.q)
    if spec.kind == "HP":
        return Biquad.highpass(sr, spec.fc, spec.q)
    if spec.kind == "NO":
        # A notch is a peaking filter with an infinitely deep cut; -60 dB is deep enough that
        # the difference from infinity is unmeasurable on 24-bit material and stays finite.
        return Biquad.peaking(sr, spec.fc, -60.0, spec.q)
    raise AutoEqError(f"no biquad for filter kind {spec.kind!r}")


def cascade_db(sos: np.ndarray | None, freqs, sr: int) -> np.ndarray:
    """Magnitude response of an SOS cascade in dB, evaluated at ``freqs``."""
    f = np.asarray(freqs, dtype=float)
    z = np.exp(-1j * 2.0 * np.pi * f / float(sr))
    h = np.ones(f.shape, dtype=complex)
    if sos is not None:
        for b0, b1, b2, _a0, a1, a2 in np.asarray(sos, dtype=float):
            h *= (b0 + b1 * z + b2 * z * z) / (1.0 + a1 * z + a2 * z * z)
    return 20.0 * np.log10(np.maximum(np.abs(h), 1e-12))


def design_correction(
    filters: ParametricSet,
    sr: int,
    *,
    band_hz: float = FIT_LIMIT_HZ,
    preamp_db: float | None = None,
    label: str = "",
) -> Correction:
    """Build the cascade at ``sr``, dropping filters the band or the rate cannot carry."""
    if sr < 8000:
        raise AutoEqError(f"a {sr} Hz render cannot carry a headphone correction")
    notes: list[str] = []
    applied: list[FilterSpec] = []
    dropped: list[tuple[FilterSpec, str]] = []

    for spec in filters.filters:
        where = f"{label}{spec.kind}@{spec.fc:g}Hz"
        if not spec.enabled:
            dropped.append((spec, "disabled in the source file"))
            continue
        if spec.kind in ("PK", "LS", "HS") and abs(spec.gain_db) < 1e-9:
            # A zero-gain band is not a filter. Dropping it keeps a flat profile an exact
            # pass-through instead of a biquad round-trip that is merely close.
            dropped.append((spec, "0 dB — no effect"))
            continue
        if spec.fc > band_hz:
            dropped.append(
                (spec, f"{spec.fc:g} Hz is above the {band_hz:g} Hz usable band")
            )
            continue
        fc = _clamp_fc(spec.fc, sr, notes, where)
        if fc is None:
            dropped.append((spec, f"above the Nyquist limit at {sr} Hz"))
            continue
        applied.append(spec)

    sos = None
    if applied:
        rows = []
        for spec in applied:
            b = _biquad_for(spec, sr)
            rows.append([b.b0, b.b1, b.b2, 1.0, b.a1, b.a2])
        sos = np.asarray(rows, dtype=np.float64)
        if not np.all(np.isfinite(sos)):
            raise AutoEqError(
                f"{label}: the filter set is numerically unstable at {sr} Hz "
                f"(non-finite coefficients). Check the Fc and Q of each band."
            )

    pre = float(filters.preamp_db if preamp_db is None else preamp_db)

    # Reported curve: 1/3 octave to the band, so the report shows what was actually asked for.
    grid = octave_grid(20.0, min(band_hz, 0.45 * sr), 3)
    curve = cascade_db(sos, grid, sr)

    # Peak search on a denser grid than the report uses: a Q=6.0 band is 1/6 octave wide and
    # would fall between two 1/3-octave points.
    dense = octave_grid(20.0, min(band_hz, 0.45 * sr), 24)
    dense_db = cascade_db(sos, dense, sr)
    if dense_db.size:
        i = int(np.argmax(dense_db))
        max_boost, max_hz = float(dense_db[i]), float(dense[i])
    else:  # pragma: no cover - only when the band is degenerate
        max_boost, max_hz = 0.0, 0.0

    top = min(NYQUIST_FRACTION * sr, 20000.0)
    if sos is not None and top > band_hz:
        # Signed, not absolute: a 3.5 dB cut above the limit and a 3.5 dB boost above it are
        # different claims about the correction, and reporting |gain| would merge them.
        above_db = cascade_db(sos, octave_grid(band_hz, top, 24), sr)
        above = float(above_db[int(np.argmax(np.abs(above_db)))])
    else:
        above = 0.0

    return Correction(
        sos=sos,
        preamp_db=pre,
        applied=tuple(applied),
        dropped=tuple(dropped),
        band_hz=float(band_hz),
        notes=tuple(notes),
        curve_hz=tuple(float(x) for x in grid),
        curve_db=tuple(float(x) for x in curve),
        max_boost_db=max_boost,
        max_boost_hz=max_hz,
        above_band_db=above,
        source=filters.source,
    )


# --------------------------------------------------------------------------- FIR
@dataclass(frozen=True)
class FIRCorrection:
    """An impulse response from AutoEq, resampled to the render rate if it has to be."""

    ir: np.ndarray            # float64, mono, at ``sr``
    sr: int
    native_sr: int
    taps: int
    resampled: bool
    source: str = ""

    def as_dict(self) -> dict:
        return {
            "taps": int(self.taps),
            "native_sr": int(self.native_sr),
            "render_sr": int(self.sr),
            "resampled": bool(self.resampled),
            "latency_ms": round(1000.0 * (self.taps - 1) / (2.0 * self.sr), 2),
            "source": self.source,
        }

    def tail_frames(self) -> int:
        return int(self.taps) - 1


def fir_correction(ir, native_sr: int, sr: int, *, source: str = "") -> FIRCorrection:
    """Bring an AutoEq FIR to ``sr``. A rational polyphase resample, not a naive interp.

    ``resample_poly`` with the exact integer ratio (160/147 for 48k→44.1k) is deterministic and
    keeps the impulse's phase; linear interpolation would smear the top octave, which is exactly
    the part a correction FIR is there to fix.
    """
    from scipy.signal import resample_poly

    taps_in = np.asarray(ir, dtype=np.float64)
    if not np.all(np.isfinite(taps_in)):
        raise AutoEqError(f"{source}: impulse response contains NaN or inf")
    if int(native_sr) == int(sr):
        return FIRCorrection(taps_in, int(sr), int(native_sr), taps_in.size, False, source)
    ratio = Fraction(int(sr), int(native_sr))
    if ratio.numerator > 2000 or ratio.denominator > 2000:
        raise AutoEqError(
            f"{source}: {native_sr} Hz to {sr} Hz is a ratio of {ratio.numerator}/"
            f"{ratio.denominator}; too far apart for a polyphase resample. Fetch the FIR for "
            f"this rate instead."
        )
    out = resample_poly(taps_in, ratio.numerator, ratio.denominator)
    return FIRCorrection(np.asarray(out, dtype=np.float64), int(sr), int(native_sr),
                         int(out.size), True, source)
