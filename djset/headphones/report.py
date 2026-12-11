"""The numbers a headphone render reports about itself. Measured, never assumed.

Every field here is read off the audio after the fact. The rule the rest of the repository
follows applies: a render that cannot say what it did is a render nobody can check, and
"corrected" is not a measurement. So the report carries the gain curve that was applied, the
largest boost and where it sits, the true peak and integrated loudness on both sides of the
processing, and how much of the peak headroom the correction ate.

Two meters, on purpose. Loudness comes from ``djset.render.measure`` (pyloudnorm, the reference
implementation); true peak from ``djset.mix.dsp.true_peak_db`` (4x oversampled, the same function
the limiter uses). When they disagree about loudness the report says so rather than picking one —
that is how the mix path once shipped a file reading -1.00 dBFS and +0.66 dBTP at the same time.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

__all__ = [
    "LevelReport",
    "StageReport",
    "HeadphoneReport",
    "levels",
    "clipped_samples",
    "audio_digest",
]


def clipped_samples(audio: np.ndarray, level: float = 0.999) -> int:
    """Samples at or above ``level`` — what a converter would flatten."""
    a = np.asarray(audio)
    if a.size == 0:
        return 0
    return int(np.count_nonzero(np.abs(a) >= level))


def audio_digest(audio: np.ndarray) -> str:
    """sha256 of the float32 samples. The determinism claim, made checkable.

    Hashed as float32 because that is what the pipeline carries; hashing an encoded file would
    fold the encoder's version into the answer, and the question is whether the *DSP* is
    deterministic.
    """
    a = np.ascontiguousarray(np.asarray(audio, dtype=np.float32))
    return hashlib.sha256(a.tobytes()).hexdigest()


@dataclass(frozen=True)
class LevelReport:
    """Peak and loudness on both sides, plus what it cost to get there."""

    lufs_in: float | None
    lufs_out: float | None
    lufs_target: float | None
    true_peak_in: float
    true_peak_out: float
    sample_peak_out: float
    gain_db: float            # the static gain the re-pin applied
    limiter_gr_db: float
    limiter: bool
    ceiling_db: float
    headroom_in_db: float     # ceiling - true_peak_in: what was available
    headroom_used_db: float   # true_peak_after_processing - true_peak_in: what it cost
    pre_limit_clip: int       # samples at or above full scale before the re-pin
    clipped_out: int

    @property
    def over_boost(self) -> bool:
        """True when the correction wanted more peak headroom than the material had."""
        return self.headroom_used_db > self.headroom_in_db + 0.05

    def as_dict(self) -> dict:
        def r(v: float | None) -> float | None:
            return None if v is None else round(v, 2)

        return {
            "lufs_in": r(self.lufs_in),
            "lufs_out": r(self.lufs_out),
            "lufs_target": r(self.lufs_target),
            "true_peak_in": r(self.true_peak_in),
            "true_peak_out": r(self.true_peak_out),
            "sample_peak_out": r(self.sample_peak_out),
            "gain_db": r(self.gain_db),
            "limiter": self.limiter,
            "limiter_gr_db": r(self.limiter_gr_db),
            "ceiling_db": r(self.ceiling_db),
            "headroom_in_db": r(self.headroom_in_db),
            "headroom_used_db": r(self.headroom_used_db),
            "over_boost": self.over_boost,
            "pre_limit_clip": self.pre_limit_clip,
            "clipped_out": self.clipped_out,
        }


@dataclass(frozen=True)
class StageReport:
    name: str
    peak_db: float
    rms_db: float
    change_db: float

    def as_dict(self) -> dict:
        return {
            "stage": self.name,
            "peak_db": round(self.peak_db, 2),
            "rms_db": round(self.rms_db, 2),
            "change_db": round(self.change_db, 2),
        }


def _rms_db(x: np.ndarray) -> float:
    if x.size == 0:
        return -180.0
    return 10.0 * math.log10(max(float(np.mean(np.square(x, dtype=np.float64))), 1e-18))


def _peak_db(x: np.ndarray) -> float:
    if x.size == 0:
        return -180.0
    return 20.0 * math.log10(max(float(np.max(np.abs(x))), 1e-9))


def levels(audio: np.ndarray, sr: int, *, true_peak: float | None = None) -> dict:
    """Integrated loudness and true peak, from the repository's two meters."""
    from djset.mix.dsp import true_peak_db as dsp_true_peak
    from djset.render.measure import measure

    a = np.asarray(audio, dtype=np.float32)
    if a.ndim == 1:
        a = a[:, None]
    tp = float(true_peak) if true_peak is not None else float(dsp_true_peak(a, sr))
    m = measure(a, sr, true_peak=tp, want_lra=False)
    return {
        "lufs": None if m.lufs is None else float(m.lufs),
        "true_peak_db": tp,
        "sample_peak_db": float(m.sample_peak_db),
        "clipped": int(m.clipped_samples),
    }


@dataclass(frozen=True)
class HeadphoneReport:
    """Everything one headphone render can say about itself."""

    profile: dict
    correction: dict | None
    crossfeed: dict | None
    externalize: dict | None
    levels: LevelReport
    stages: tuple[StageReport, ...] = ()
    warnings: tuple[str, ...] = ()
    bypass: bool = False
    bypass_bit_identical: bool | None = None
    sr: int = 44100
    frames: int = 0
    duration_s: float = 0.0
    digest_in: str = ""
    digest_out: str = ""
    source: str | None = None
    output: str | None = None

    @property
    def deterministic_claim(self) -> bool:
        return self.digest_in == self.digest_out

    def as_dict(self) -> dict:
        out: dict[str, Any] = {
            "profile": self.profile,
            "bypass": self.bypass,
            "correction": self.correction,
            "crossfeed": self.crossfeed,
            "externalize": self.externalize,
            "levels": self.levels.as_dict(),
            "stages": [s.as_dict() for s in self.stages],
            "warnings": list(self.warnings),
            "sr": self.sr,
            "frames": self.frames,
            "duration_s": round(self.duration_s, 3),
            "digest_in": self.digest_in,
            "digest_out": self.digest_out,
            "bit_identical": self.deterministic_claim,
        }
        if self.bypass_bit_identical is not None:
            out["bypass_bit_identical"] = self.bypass_bit_identical
        if self.source is not None:
            out["source"] = self.source
        if self.output is not None:
            out["output"] = self.output
        return out
