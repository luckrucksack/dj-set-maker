"""One meter. Every level and loudness number a render reports about itself.

Before this module there were three meters:

* ``djset/mix/render.py`` — inline ``max(abs())``, inline RMS, its own ``_lufs``, its own
  ``_silence_gaps``;
* ``djset/mashup/build.py`` — a ``measure()`` dict with its own copies of all four;
* ``djset/mix/dsp.py`` — ``true_peak_db``, which only one of the two used.

They disagreed in the ways duplicated code always does. The mix path shipped a render that
read **-1.00 dBFS and +0.66 dBTP at once**, because it limited on sample peak while the
meter that caught it looked at the oversampled signal. The mashup path separately found a
**2.08 dB loudness shortfall** in its own private mastering loop. Same class of bug, three
sites, one contract.

So the numbers live here, once:

===================  ===========================================================
``sample_peak_db``   max |x|. What the samples are, not what the converter sees.
``true_peak_db``     max of the 4x-oversampled signal — BS.1770-4 true peak.
``rms_db``           mean square over the whole file. Not loudness; a sanity number.
``lufs``             BS.1770-4 integrated, gated, K-weighted.
``lra``              EBU Tech 3342 loudness range, in LU.
``clipped_samples``  samples at or above ``clip_level`` (0.999, i.e. -0.009 dBFS).
``silence_gaps``     runs quieter than ``silence_threshold_db`` for ``silence_min_ms``.
===================  ===========================================================

Costs, measured rather than assumed
-----------------------------------
``true_peak_db`` oversamples 4x in blocks and is the expensive one. A renderer that has
just run the limiter already knows this number — the limiter *is* a true-peak meter — so
:func:`measure` accepts it as ``true_peak=`` and skips the second pass. Passing it is
not a shortcut around measurement; it is the same measurement, already taken, handed over.

Two caveats about the delegated ``dsp.true_peak_db``, both measured, neither fixed here
because it is not this module's file:

* It is BS.1770-4 *style* (4x polyphase oversampling, ``resample_poly``), not the literal
  Annex 2 coefficient table. The two agree to hundredths of a dB on real material, and
  ffmpeg's ``ebur128`` agrees with both to the 0.1 dB it prints.
* It collapses channels to ``max(|L|,|R|)`` *before* oversampling. True peak is per
  channel and then the maximum. On synthetic stereo with different content per channel
  the collapse over-reports by **+0.14 dB** (0.9-amplitude 1 kHz vs 3.17 kHz: -0.7077
  dBTP collapsed, -0.8454 per channel). Over-reporting is the safe direction, and the
  limiter uses the same function, so meter and limiter still agree. Fixing it means
  changing both in one commit — step 2b.

``lufs`` and ``lra`` go through ``pyloudnorm``, which is the reference implementation of
both. It is not reimplemented here on purpose: a hand-rolled K-weighting filter that is
0.1 LU wrong looks exactly like a correct one until someone compares. ``pyloudnorm``'s
block loop is pure Python and costs seconds on a long mix — that is a known cost, not a
hidden one, and it is the price of using the reference implementation instead of trusting
my own arithmetic.

``silence_gaps`` was a sample-by-sample Python loop in both copies — 158 million
iterations on a 60-minute mix. It is now a vectorised run-finder with identical output,
which is the kind of fix that only ever happens once a thing lives in one place.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from djset.core.units import db_to_gain

__all__ = [
    "Measurement",
    "measure",
    "sample_peak_db",
    "rms_db",
    "true_peak_db",
    "lufs",
    "loudness_range",
    "silence_gaps",
    "clipped_samples",
]

#: A sample at or above this is counted as clipped. 0.999 is -0.009 dBFS: the last
#: quantisation step before full scale, which is where an encoder starts to care.
CLIP_LEVEL = 0.999

#: Below this a run is silence. -60 dBFS is quiet enough that nothing musical is in it.
SILENCE_THRESHOLD_DB = -60.0

#: And it has to last this long to be a gap rather than an edit point.
SILENCE_MIN_MS = 120.0

#: Samples per block for the streaming passes. 1 Mi samples is 8 MB of stereo float32 —
#: small enough to be cache-friendly, large enough that the per-block overhead is noise.
_BLOCK = 1 << 20

#: Reported when there is nothing to measure. -180 dB is what ``max(x, 1e-9)`` gives for
#: silence, which is the number both old meters produced; keeping it means this refactor
#: changes no reported value.
_FLOOR_DB = -180.0


@dataclass(frozen=True, slots=True)
class Measurement:
    """Every number the meter produces, in one immutable object."""

    duration_s: float
    sample_peak_db: float
    true_peak_db: float
    rms_db: float
    lufs: float | None
    lra: float | None
    clipped_samples: int
    silence_gaps: tuple[dict, ...]

    def as_dict(self) -> dict:
        """JSON-ready, rounded once so two products cannot round differently."""
        return {
            "duration_s": round(self.duration_s, 3),
            "sample_peak_db": round(self.sample_peak_db, 2),
            "true_peak_db": round(self.true_peak_db, 2),
            "rms_db": round(self.rms_db, 2),
            "lufs": None if self.lufs is None else round(self.lufs, 2),
            "lra": None if self.lra is None else round(self.lra, 2),
            "clipped_samples": self.clipped_samples,
            "silence_gaps": [dict(g) for g in self.silence_gaps],
        }


def _db(value: float) -> float:
    return 20.0 * math.log10(max(float(value), 1e-9))


def sample_peak_db(audio: np.ndarray) -> float:
    """Largest absolute sample. What the file contains, not what a converter reconstructs."""
    if audio.size == 0:
        return _FLOOR_DB
    return _db(np.max(np.abs(audio)))


def rms_db(audio: np.ndarray) -> float:
    """Root mean square over the whole signal, in dBFS. A sanity number, not loudness."""
    if audio.size == 0:
        return _FLOOR_DB
    return _db(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))


def true_peak_db(audio: np.ndarray, sr: int) -> float:
    """BS.1770-4 true peak via 4x oversampling.

    Delegates to ``djset/mix/dsp.py`` rather than reimplementing it: the limiter and the
    meter must agree on what a peak is, and the only way to guarantee that is one function.
    (Step 4 of the architecture plan moves that function to ``djset/dsp/limiter.py``; this
    import follows it then.)
    """
    from djset.mix.dsp import true_peak_db as _true_peak_db

    if audio.size == 0:
        return _FLOOR_DB
    return float(_true_peak_db(audio, sr))


def clipped_samples(audio: np.ndarray, clip_level: float = CLIP_LEVEL) -> int:
    """Count samples at or above ``clip_level``. A clipped sample is already destroyed."""
    if audio.size == 0:
        return 0
    return int(np.count_nonzero(np.abs(audio) >= clip_level))


def lufs(audio: np.ndarray, sr: int) -> float | None:
    """BS.1770-4 integrated loudness. ``None`` when the signal is too short to measure.

    ``None`` rather than a fabricated number: a 0.1 s clip has no integrated loudness, and
    reporting -23.0 LUFS for it would be a guess dressed as a measurement.
    """
    if audio.size == 0:
        return None
    try:
        import pyloudnorm as pyln

        value = float(pyln.Meter(sr).integrated_loudness(audio))
    except Exception:
        return None
    return value if math.isfinite(value) else None


def loudness_range(audio: np.ndarray, sr: int) -> float | None:
    """EBU Tech 3342 loudness range in LU. ``None`` when it cannot be measured.

    Short-term (3 s) loudness, gated at -70 LUFS absolute and -20 LU relative, then the
    10th-to-95th percentile spread. A mix that sits at one level scores near 0; one that
    alternates a quiet intro with a loud peak scores high. This is the number that says
    whether the set breathes, and nothing in the codebase measured it before.
    """
    if audio.size == 0:
        return None
    try:
        import pyloudnorm as pyln

        # A fresh Meter: loudness_range() mutates block_size/overlap on the instance.
        value = float(pyln.Meter(sr).loudness_range(audio))
    except Exception:
        return None
    return value if math.isfinite(value) else None


def _peak_across_channels(block: np.ndarray) -> np.ndarray:
    """Per-sample peak. 1-D input is already mono and must not be indexed as stereo."""
    if block.ndim == 1:
        return np.abs(block)
    return np.max(np.abs(block), axis=1)


def silence_gaps(
    audio: np.ndarray,
    sr: int,
    threshold_db: float = SILENCE_THRESHOLD_DB,
    min_ms: float = SILENCE_MIN_MS,
) -> tuple[dict, ...]:
    """Runs quieter than ``threshold_db`` lasting at least ``min_ms``.

    A finished mix should have none inside its body; a gap in a "continuous" set is a
    failure the listener hears as the music stopping.

    Two properties this implementation has that both of its predecessors lacked:

    * **Constant memory.** It works through the signal in blocks of ``_BLOCK`` samples.
      The old versions did ``np.max(np.abs(audio), axis=1)`` over the whole file, which
      allocates a second copy of the mix — 1.27 GB for a 60-minute stereo float32 render,
      on top of the mix itself. Measured on this machine, that allocation is what kills a
      full-length render, not the arithmetic.
    * **Speed.** The old inner loop was sample-by-sample in Python: 1.40 s for five
      minutes, so ~17 s for a 60-minute mix, spent almost entirely in the interpreter.
      Runs are found with ``diff`` over the quiet mask instead, and carried across block
      boundaries so a gap straddling a boundary is still one gap.

    Output is unchanged: a maximal run of samples below the threshold, reported as
    ``{"start_s", "duration_ms"}`` in start order.
    """
    n = int(len(audio))
    if n == 0:
        return ()

    quiet_level = db_to_gain(threshold_db)
    min_run = int(sr * min_ms / 1000.0)
    gaps: list[dict] = []

    # Start of a run that was still open at the end of the previous block.
    carry: int | None = None

    for off in range(0, n, _BLOCK):
        block = audio[off : off + _BLOCK]
        quiet = _peak_across_channels(block) < quiet_level

        # Pad so a run touching either edge of the block still gets both edges.
        edges = np.diff(np.concatenate(([0], quiet.view(np.int8), [0])))
        runs = [
            (int(s), int(e))
            for s, e in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1))
        ]

        if carry is not None:
            if runs and runs[0][0] == 0:
                runs[0] = (carry - off, runs[0][1])
            else:
                # The run ended exactly on the block boundary.
                runs.insert(0, (carry - off, 0))
            carry = None

        if runs and runs[-1][1] == len(block):
            carry = off + runs[-1][0]
            runs = runs[:-1]

        for start, end in runs:
            if end - start >= min_run:
                gaps.append(
                    {
                        "start_s": round((off + start) / sr, 3),
                        "duration_ms": round((end - start) * 1000.0 / sr, 1),
                    }
                )

    if carry is not None and n - carry >= min_run:
        gaps.append({"start_s": round(carry / sr, 3), "duration_ms": round((n - carry) * 1000.0 / sr, 1)})

    return tuple(gaps)


def measure(
    audio: np.ndarray,
    sr: int,
    *,
    true_peak: float | None = None,
    want_lufs: bool = True,
    want_lra: bool = True,
    silence_threshold_db: float = SILENCE_THRESHOLD_DB,
    silence_min_ms: float = SILENCE_MIN_MS,
    clip_level: float = CLIP_LEVEL,
) -> Measurement:
    """Measure a finished render. The only entry point either product should use.

    ``true_peak`` is the value the limiter already computed; when supplied, the 4x
    oversampling pass is skipped. It is the same measurement, not an estimate.

    ``want_lufs`` / ``want_lra`` exist because ``pyloudnorm`` costs seconds on a long mix
    and a quick render (``djset mix render --no-measure``) may not want them. They gate
    *only* those two; peaks, clipping and gaps always run, because they are cheap and they
    are the numbers that catch a broken render.
    """
    return Measurement(
        duration_s=len(audio) / sr if sr else 0.0,
        sample_peak_db=sample_peak_db(audio),
        true_peak_db=true_peak_db(audio, sr) if true_peak is None else float(true_peak),
        rms_db=rms_db(audio),
        lufs=lufs(audio, sr) if want_lufs else None,
        lra=loudness_range(audio, sr) if want_lra else None,
        clipped_samples=clipped_samples(audio, clip_level),
        silence_gaps=silence_gaps(
            audio, sr, threshold_db=silence_threshold_db, min_ms=silence_min_ms
        ),
    )
