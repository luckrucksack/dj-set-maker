from __future__ import annotations

import contextlib
import logging

import librosa
import numpy as np

from djset.analyze.base import Analyzer, Availability, measured
from djset.config import Config
from djset.errors import DecodeError
from djset.types import AnalysisContext, Attribute

logger = logging.getLogger(__name__)

_LIBROSA_SR = 22050
_LIBROSA_HOP_LENGTH = 512

# beat_this emits beats on a 50 Hz frame grid, so every beat time is a multiple of 20 ms and
# so is every inter-beat interval. The median interval therefore inherits that quantisation:
# 60/(0.02*n) can land 20+ cents from the true tempo, and it presents as an exact measurement.
GRID_QUANTISATION_S = 0.020


def _refine_period(
    beats: np.ndarray,
    median_ibi: float,
    min_intervals: int = 8,
    short_ratio: float = 0.6,
    long_ratio: float = 1.5,
) -> tuple[float, float, int]:
    """Period in seconds, refined off the 20 ms grid over the longest clean run of beats.

    One interval cannot beat a grid step, but a *span* divided by the number of intervals in it
    can: quantisation error does not accumulate, so the error shrinks by roughly the number of
    intervals. The beat list is not clean, though — beat_this emits spurious subdivisions and
    drops beats at section changes — so the span must come from a stretch with neither. A run
    breaks on a long gap (a dropped beat would double the period) *and* on a short one (a
    spurious beat would shorten it).

    Measured against the fixtures, this is what the alternatives cost:

        estimator    worst error over 5 known-BPM fixtures
        median       1.9%  (the 20 ms lattice, 20-30 cents)
        gapless run  8.7%  (spurious beats averaged in)
        lattice fit  2.4%  (index collapse on clean click tracks)
        clean run    0.10%

    Returns (period_s, span_s, n_intervals). Too short a run falls back to the median.
    """
    if beats.size < 2:
        return float(median_ibi), 0.0, 0
    ibis = np.diff(beats)
    bad = (ibis > long_ratio * median_ibi) | (ibis < short_ratio * median_ibi)

    best_len, best_start, run_start = 0, 0, 0
    for i in range(ibis.size + 1):
        if i == ibis.size or bad[i]:
            if i - run_start > best_len:
                best_len, best_start = i - run_start, run_start
            run_start = i + 1

    if best_len < min_intervals:
        return float(median_ibi), 0.0, best_len

    span = float(beats[best_start + best_len] - beats[best_start])
    return span / best_len, span, best_len


def _fold(bpm: float, min_bpm: float, max_bpm: float) -> float:
    """Fold a tempo into the working window by octaves — the meter is unchanged, the count is."""
    while bpm < min_bpm:
        bpm *= 2.0
    while bpm >= max_bpm:
        bpm /= 2.0
    return bpm


class TempoAnalyzer(Analyzer):
    """Detect beats, downbeats, and folded BPM using beat_this or librosa."""

    name = "tempo"
    version = "1.0.0"
    requires = ()
    prefers = ()
    attrs = ("bpm", "bpm_raw", "bpm_confidence", "beat_grid")
    params = {"min_bpm": 70, "max_bpm": 190, "beats_per_bar": 4}

    def availability(self, cfg: Config) -> Availability:
        return Availability(True)

    def _beat_this_readable(self, ctx: AnalysisContext) -> tuple[str, str | None]:
        """A path beat_this can actually open, plus a temp file to clean up (or None)."""
        from djset.decode import readable_path

        return readable_path(ctx.audio_path, _LIBROSA_SR, 1)

    def _detect_beat_this(
        self,
        ctx: AnalysisContext,
        beats_per_bar: int,
    ) -> tuple[np.ndarray, np.ndarray] | None:
        try:
            from beat_this.inference import File2Beats
        except ImportError:
            return None

        import os

        path, temp = self._beat_this_readable(ctx)
        try:
            tracker = File2Beats(checkpoint_path="final0", dbn=False)
            raw_beats, raw_downbeats = tracker(path)
            beats = np.sort(np.asarray(raw_beats, dtype=np.float64).ravel())
            downbeats = np.sort(np.asarray(raw_downbeats, dtype=np.float64).ravel())
            if beats.size >= 4 and downbeats.size == 0:
                downbeats = beats[::beats_per_bar]
            return beats, downbeats
        except Exception as exc:
            # Deliberately not a fallback. The librosa tier gives a *different* answer on the
            # same audio (measured: 1B/129.2 vs the model's 10A/130.4), and a wrong key is
            # worse than no key — it silently drives sequencing and transition choice. A
            # model that is installed but cannot read the input is an error for this
            # attribute, not an invitation to guess with another one.
            raise DecodeError(
                f"beat_this is installed but could not analyse this file ({exc}); "
                f"refusing to substitute librosa's beat grid and key for the model's answer. "
                f"Convert the file to WAV, or uninstall beat_this to use the librosa tier.",
                track_id=ctx.track.track_id,
                analyzer=self.name,
            ) from exc
        finally:
            if temp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(temp)

    def _detect_librosa(
        self,
        ctx: AnalysisContext,
        beats_per_bar: int,
    ) -> tuple[np.ndarray, np.ndarray]:
        try:
            y, sr = ctx.load(sr=_LIBROSA_SR, mono=True)
        except DecodeError as exc:
            raise DecodeError(
                exc.message,
                track_id=ctx.track.track_id,
                analyzer=self.name,
            ) from exc

        if y.size == 0:
            empty = np.empty(0, dtype=np.float64)
            return empty, empty

        tempo_est, beat_frames = librosa.beat.beat_track(
            y=y,
            sr=sr,
            hop_length=_LIBROSA_HOP_LENGTH,
        )
        # Normalise librosa 1.x array/scalar tempo to a plain Python float.
        _ = float(np.atleast_1d(tempo_est)[0])
        beats = np.asarray(
            librosa.frames_to_time(beat_frames, sr=sr, hop_length=_LIBROSA_HOP_LENGTH),
            dtype=np.float64,
        )
        downbeats = beats[::beats_per_bar]
        return beats, downbeats

    def run(self, ctx: AnalysisContext) -> dict[str, Attribute]:
        min_bpm = float(self.params["min_bpm"])
        max_bpm = float(self.params["max_bpm"])
        beats_per_bar = int(self.params["beats_per_bar"])

        tier1 = self._detect_beat_this(ctx, beats_per_bar)
        if tier1 is not None:
            beats, downbeats = tier1
            assumed_meter = False
            strategy = "beat_this"
        else:
            beats, downbeats = self._detect_librosa(ctx, beats_per_bar)
            assumed_meter = True
            strategy = "librosa"

        if beats.size < 4:
            raise DecodeError(
                "too few beats detected",
                track_id=ctx.track.track_id,
                analyzer=self.name,
            )

        ibis = np.diff(beats)
        median_ibi = float(np.median(ibis))
        if median_ibi <= 0.0:
            raise DecodeError(
                "too few beats detected",
                track_id=ctx.track.track_id,
                analyzer=self.name,
            )

        # Coarse: what the grid literally says, one interval at a time. Kept and labelled,
        # because it is the number every other tool will report and the difference is worth
        # being able to explain.
        bpm_coarse_unfolded = float(60.0 / median_ibi)
        bpm_coarse = _fold(bpm_coarse_unfolded, min_bpm, max_bpm)
        # Which octave the coarse value was folded into. The refined value must use the same
        # one: a 2% correction that pushes 187.5 past the 190 ceiling would otherwise be
        # halved, turning a refinement into a metrical flip.
        octave = bpm_coarse / bpm_coarse_unfolded
        period_s, run_span_s, run_intervals = _refine_period(beats, median_ibi)
        # A clean run can catch every other beat — a metrical-level change, not a quantisation
        # correction — and that halves the tempo. Quantisation can only ever move the median by
        # half a grid step, so anything past 1.5 of that is the wrong beat level, and the coarse
        # value is the safer answer.
        max_move = 0.75 * GRID_QUANTISATION_S / median_ibi
        if run_intervals and abs(period_s / median_ibi - 1.0) > max_move:
            period_s, run_span_s, run_intervals = median_ibi, 0.0, 0
        bpm_measured = float(60.0 / period_s)
        bpm = bpm_measured * octave
        # How precisely the refined period is known: the grid's 20 ms, divided by the number of
        # intervals it was averaged over.
        period_resolution_s = (
            GRID_QUANTISATION_S / run_intervals if run_intervals else GRID_QUANTISATION_S
        )

        stdev_ibi = float(np.std(ibis))
        bpm_confidence = 1.0 - min(1.0, stdev_ibi / median_ibi)
        # A period known only to one grid step is not a confident measurement, whatever the
        # intervals do. If the refinement had to fall back to the median, say so in the number.
        if run_intervals == 0:
            bpm_confidence = min(bpm_confidence, 0.4)
        if assumed_meter:
            bpm_confidence *= 0.5
        bpm_confidence = float(max(0.0, min(1.0, bpm_confidence)))

        beat_grid = {
            "first_downbeat_s": float(downbeats[0]),
            "bpm": float(bpm),
            "bpm_coarse": float(bpm_coarse),
            "grid_quantisation_s": GRID_QUANTISATION_S,
            "period_s": float(period_s),
            "period_resolution_s": float(period_resolution_s),
            "refined_over_intervals": int(run_intervals),
            "refined_over_span_s": float(run_span_s),
            "n_beats": int(beats.size),
            "beats": [float(b) for b in beats],
            "downbeats": [float(d) for d in downbeats],
            "beats_per_bar": beats_per_bar,
            "assumed_meter": assumed_meter,
        }

        source = f"{self.name}:{self.version}:{strategy}"
        return {
            "bpm": measured("bpm", float(bpm), source, confidence=bpm_confidence),
            # bpm_raw is the unfolded measurement, as it always was. The coarse grid value
            # lives in beat_grid["bpm_coarse"] instead, so nothing that reads bpm_raw sees a
            # quantised number without being told it is one.
            "bpm_raw": measured("bpm_raw", bpm_measured, source, confidence=bpm_confidence),
            "bpm_confidence": measured(
                "bpm_confidence",
                bpm_confidence,
                source,
                confidence=bpm_confidence,
            ),
            "beat_grid": measured(
                "beat_grid",
                beat_grid,
                source,
                confidence=bpm_confidence,
            ),
        }
