from __future__ import annotations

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

    def _detect_beat_this(
        self,
        ctx: AnalysisContext,
        beats_per_bar: int,
    ) -> tuple[np.ndarray, np.ndarray] | None:
        try:
            from beat_this.inference import File2Beats
        except ImportError:
            return None

        try:
            tracker = File2Beats(checkpoint_path="final0", dbn=False)
            raw_beats, raw_downbeats = tracker(str(ctx.audio_path))
            beats = np.sort(np.asarray(raw_beats, dtype=np.float64).ravel())
            downbeats = np.sort(np.asarray(raw_downbeats, dtype=np.float64).ravel())
            if beats.size >= 4 and downbeats.size == 0:
                downbeats = beats[::beats_per_bar]
            return beats, downbeats
        except Exception as exc:
            logger.warning(
                "beat_this inference failed for track_id=%s: %s; falling back to librosa",
                ctx.track.track_id,
                exc,
            )
            return None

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

        bpm_raw = float(60.0 / median_ibi)
        bpm = bpm_raw
        while bpm < min_bpm:
            bpm *= 2.0
        while bpm >= max_bpm:
            bpm /= 2.0

        stdev_ibi = float(np.std(ibis))
        bpm_confidence = 1.0 - min(1.0, stdev_ibi / median_ibi)
        if assumed_meter:
            bpm_confidence *= 0.5
        bpm_confidence = float(max(0.0, min(1.0, bpm_confidence)))

        beat_grid = {
            "first_downbeat_s": float(downbeats[0]),
            "bpm": float(bpm),
            "n_beats": int(beats.size),
            "beats": [float(b) for b in beats],
            "downbeats": [float(d) for d in downbeats],
            "beats_per_bar": beats_per_bar,
            "assumed_meter": assumed_meter,
        }

        source = f"{self.name}:{self.version}:{strategy}"
        return {
            "bpm": measured("bpm", float(bpm), source, confidence=bpm_confidence),
            "bpm_raw": measured("bpm_raw", float(bpm_raw), source, confidence=bpm_confidence),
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
