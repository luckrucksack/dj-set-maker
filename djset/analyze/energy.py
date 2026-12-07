from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
import sqlite3
import statistics
from typing import Any

import librosa
import numpy as np

from djset.analyze.base import Analyzer, Availability, inferred, measured
from djset.config import Config
from djset.errors import DecodeError
from djset.store.queries import (
    get_attributes,
    list_tracks,
    set_library_stats,
    upsert_attribute,
)
from djset.types import AnalysisContext, Attribute

ENERGY_WEIGHTS: dict[str, float] = {
    "lufs": 0.30,
    "spectral_flux": 0.25,
    "pulse_clarity": 0.20,
    "onset_density": 0.15,
    "hf_ratio": 0.10,
}

_SR = 22050
_N_FFT = 2048
_HOP_LENGTH = 512
_HF_CUTOFF_HZ = 4000.0
_LUFS_SILENCE_FLOOR = -70.0
_LUFS_MIN_BLOCK_S = 0.4


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _to_mono_float32(y: np.ndarray) -> np.ndarray:
    arr = np.asarray(y, dtype=np.float32)
    if arr.ndim == 0:
        return arr.reshape(1)
    if arr.ndim > 1:
        axis = 0 if arr.shape[0] <= arr.shape[-1] else -1
        arr = np.mean(arr, axis=axis, dtype=np.float32)
    return np.ascontiguousarray(arr, dtype=np.float32)


def _compute_lufs(y: np.ndarray, sr: int) -> float:
    if y.size == 0 or not np.any(y):
        return float(_LUFS_SILENCE_FLOOR)

    import pyloudnorm

    meter = pyloudnorm.Meter(sr)
    min_samples = int(math.ceil(_LUFS_MIN_BLOCK_S * sr)) + 1
    samples = np.resize(y, min_samples) if y.size < min_samples else y
    try:
        val = float(meter.integrated_loudness(samples))
    except ValueError:
        return float(_LUFS_SILENCE_FLOOR)

    if not math.isfinite(val):
        return float(_LUFS_SILENCE_FLOOR)
    return val


def _energy_from_cdf(e_raw: float, mean_e: float, stdev_e: float) -> int:
    z = zscore(e_raw, mean_e, stdev_e)
    percentile = _clamp(statistics.NormalDist().cdf(z), 0.0, 1.0)
    return int(_clamp(round(1.0 + 9.0 * percentile), 1, 10))


def features(
    y: np.ndarray,
    sr: int,
    beat_period_s: float | None = None,
) -> dict[str, float]:
    """Compute the five measured energy features for a mono audio signal."""
    if sr <= 0:
        raise ValueError(f"Sample rate must be positive, got {sr}")

    y_mono = _to_mono_float32(y)
    if y_mono.size == 0 or not np.any(y_mono):
        return {
            "lufs": float(_LUFS_SILENCE_FLOOR),
            "spectral_flux": 0.0,
            "pulse_clarity": 0.0,
            "onset_density": 0.0,
            "hf_ratio": 0.0,
        }

    lufs = _compute_lufs(y_mono, sr)

    stft = librosa.stft(y_mono, n_fft=_N_FFT, hop_length=_HOP_LENGTH)
    mag = np.abs(stft)

    if mag.shape[1] >= 2:
        log_mag = np.log1p(mag)
        flux_bins = np.maximum(0.0, log_mag[:, 1:] - log_mag[:, :-1])
        spectral_flux = float(np.mean(np.mean(flux_bins, axis=0)))
    else:
        spectral_flux = 0.0

    power = np.square(mag)
    freqs = librosa.fft_frequencies(sr=sr, n_fft=_N_FFT)
    hf_mask = freqs >= _HF_CUTOFF_HZ
    total_power_t = np.sum(power, axis=0)
    hf_power_t = np.sum(power[hf_mask, :], axis=0)
    frame_ratios = np.divide(
        hf_power_t,
        total_power_t,
        out=np.zeros_like(total_power_t, dtype=np.float64),
        where=total_power_t > 0.0,
    )
    hf_ratio = float(np.mean(frame_ratios)) if frame_ratios.size > 0 else 0.0

    onset_env = librosa.onset.onset_strength(y=y_mono, sr=sr, hop_length=_HOP_LENGTH)
    duration_s = float(y_mono.size) / float(sr)
    if duration_s > 0.0:
        onsets = librosa.onset.onset_detect(
            onset_envelope=onset_env,
            sr=sr,
            hop_length=_HOP_LENGTH,
            units="time",
        )
        onset_density = float(len(onsets) / duration_s)
    else:
        onset_density = 0.0

    pulse_clarity = 0.0
    if onset_env.size > 1:
        ac = librosa.autocorrelate(onset_env)
        ac_max = float(np.max(ac)) if ac.size > 0 else 0.0
        if ac_max > 0.0 and ac.size > 1:
            ac_norm = ac / ac_max
            if beat_period_s is not None and math.isfinite(beat_period_s) and beat_period_s > 0.0:
                lag_frames = beat_period_s * float(sr) / float(_HOP_LENGTH)
                lo = max(1, int(math.floor(lag_frames * 0.95)))
                hi = min(int(ac_norm.size) - 1, int(math.ceil(lag_frames * 1.05)))
                if lo <= hi:
                    pulse_clarity = float(np.max(ac_norm[lo : hi + 1]))
            else:
                pulse_clarity = float(np.max(ac_norm[1:]))
            pulse_clarity = float(_clamp(pulse_clarity, 0.0, 1.0))

    return {
        "lufs": float(lufs),
        "spectral_flux": float(spectral_flux),
        "pulse_clarity": float(pulse_clarity),
        "onset_density": float(onset_density),
        "hf_ratio": float(hf_ratio),
    }


def zscore(x: float, mean: float, stdev: float) -> float:
    """Compute a guarded z-score using a minimum stdev floor of 1e-6."""
    return float((float(x) - float(mean)) / max(float(stdev), 1e-6))


def energy_from_stats(
    feats: dict[str, float],
    stats: dict[str, tuple[int, float, float]],
) -> float | None:
    """Compute unrounded weighted z-score sum E_raw, or None if any stat is missing."""
    if any(k not in stats or k not in feats for k in ENERGY_WEIGHTS):
        return None
    total = 0.0
    for key, weight in ENERGY_WEIGHTS.items():
        _, mean, stdev = stats[key]
        total += weight * zscore(feats[key], mean, stdev)
    return float(total)


def _extract_beat_period_s(ctx: AnalysisContext) -> float | None:
    tempo_up = ctx.upstream.get("tempo")
    if not isinstance(tempo_up, Mapping):
        return None
    bpm_raw = tempo_up.get("bpm")
    if isinstance(bpm_raw, Attribute):
        bpm_raw = bpm_raw.value
    if bpm_raw is None:
        beat_grid = tempo_up.get("beat_grid")
        if isinstance(beat_grid, Attribute):
            beat_grid = beat_grid.value
        if isinstance(beat_grid, Mapping):
            bpm_raw = beat_grid.get("bpm")
    if bpm_raw is None:
        return None
    bpm = float(bpm_raw)
    if not math.isfinite(bpm) or bpm <= 0.0:
        return None
    return 60.0 / bpm


def _extract_segments(
    ctx: AnalysisContext,
    duration_s: float,
    window_s: float,
) -> list[tuple[float, float]]:
    struct_up = ctx.upstream.get("structure")
    if isinstance(struct_up, Mapping) and "sections" in struct_up:
        sections = struct_up["sections"]
        if isinstance(sections, Attribute):
            sections = sections.value
        if (
            isinstance(sections, Sequence)
            and not isinstance(sections, (str, bytes))
            and len(sections) >= 2
        ):
            segs: list[tuple[float, float]] = []
            for sec in sections:
                if not isinstance(sec, Mapping):
                    continue
                start = max(0.0, float(sec["start"]))
                end = min(duration_s, float(sec["end"]))
                if end > start:
                    segs.append((start, end))
            if len(segs) >= 2:
                return segs

    windows: list[tuple[float, float]] = []
    t = 0.0
    while t < duration_s:
        end = min(duration_s, t + window_s)
        if windows and (end - t) < 0.1:
            prev_start, _ = windows[-1]
            windows[-1] = (prev_start, float(end))
            break
        if end > t:
            windows.append((float(t), float(end)))
        t += window_s
    return windows


def _compute_energy_profile(
    y: np.ndarray,
    sr: int,
    beat_period_s: float | None,
    segments: list[tuple[float, float]],
) -> list[dict[str, Any]]:
    if not segments or y.size == 0:
        return []

    seg_feats: list[dict[str, float]] = []
    valid_segments: list[tuple[float, float]] = []
    for start_s, end_s in segments:
        i0 = max(0, int(round(start_s * sr)))
        i1 = min(int(y.size), int(round(end_s * sr)))
        if i1 <= i0:
            continue
        valid_segments.append((float(start_s), float(end_s)))
        seg_feats.append(features(y[i0:i1], sr, beat_period_s=beat_period_s))

    n_seg = len(seg_feats)
    if n_seg == 0:
        return []
    if n_seg == 1:
        start_s, end_s = valid_segments[0]
        return [{"start": start_s, "end": end_s, "energy": 6}]

    seg_stats: dict[str, tuple[int, float, float]] = {}
    for key in ENERGY_WEIGHTS:
        vals = [f[key] for f in seg_feats]
        seg_stats[key] = (n_seg, float(statistics.fmean(vals)), float(statistics.stdev(vals)))

    e_raws: list[float] = []
    for f in seg_feats:
        e_raw = energy_from_stats(f, seg_stats)
        e_raws.append(0.0 if e_raw is None else e_raw)

    mean_e = float(statistics.fmean(e_raws))
    stdev_e = float(statistics.stdev(e_raws))

    profile: list[dict[str, Any]] = []
    for (start_s, end_s), e_raw in zip(valid_segments, e_raws):
        if stdev_e <= 1e-9:
            energy_val = 6
        else:
            energy_val = _energy_from_cdf(e_raw, mean_e, stdev_e)
        profile.append(
            {
                "start": float(start_s),
                "end": float(end_s),
                "energy": int(energy_val),
            }
        )
    return profile


def _lookup_library_stats(ctx: AnalysisContext) -> dict[str, tuple[int, float, float]] | None:
    raw = getattr(ctx, "library_stats", None)
    stats = raw() if callable(raw) else raw
    if not isinstance(stats, Mapping):
        return None
    required_keys = (*ENERGY_WEIGHTS.keys(), "energy_raw")
    if any(k not in stats for k in required_keys):
        return None
    parsed: dict[str, tuple[int, float, float]] = {}
    for key in required_keys:
        entry = stats[key]
        if not isinstance(entry, Sequence) or len(entry) < 3:
            return None
        parsed[key] = (int(entry[0]), float(entry[1]), float(entry[2]))
    return parsed


class EnergyAnalyzer(Analyzer):
    """Measure five acoustic energy features and derive library-relative energy."""

    name = "energy"
    version = "1.0.0"
    requires = ("tempo",)
    prefers = ()
    attrs = (
        "lufs",
        "spectral_flux",
        "pulse_clarity",
        "onset_density",
        "hf_ratio",
        "energy",
        "energy_profile",
    )
    params = {
        "weights": ENERGY_WEIGHTS,
        "min_library": 10,
        "profile_window_s": 30,
    }

    def availability(self, cfg: Config) -> Availability:
        try:
            import pyloudnorm  # noqa: F401
        except ImportError:
            return Availability(False, "not-installed")
        return Availability(True)

    def run(self, ctx: AnalysisContext) -> dict[str, Attribute]:
        try:
            y, sr = ctx.load(sr=_SR, mono=True)
        except DecodeError as exc:
            raise DecodeError(
                exc.message,
                track_id=ctx.track.track_id,
                analyzer=self.name,
            ) from exc

        beat_period_s = _extract_beat_period_s(ctx)
        feats = features(y, sr, beat_period_s=beat_period_s)

        source = f"{self.name}:{self.version}"
        result: dict[str, Any] = {
            key: measured(key, float(feats[key]), source)
            for key in ENERGY_WEIGHTS
        }

        duration_s = float(y.size) / float(sr) if sr > 0 else 0.0
        window_s = float(self.params["profile_window_s"])
        segments = _extract_segments(ctx, duration_s, window_s)
        profile = _compute_energy_profile(y, sr, beat_period_s, segments)
        result["energy_profile"] = inferred("energy_profile", profile, source)

        stats = _lookup_library_stats(ctx)
        if stats is not None:
            e_raw = energy_from_stats(feats, stats)
            if e_raw is not None:
                _, mean_e, stdev_e = stats["energy_raw"]
                energy_val = _energy_from_cdf(e_raw, mean_e, stdev_e)
                result["energy"] = inferred("energy", energy_val, source)
                return result

        result["__warnings__"] = [
            {
                "code": "energy-insufficient-library",
                "message": "library stats unavailable or incomplete; energy not computed",
            }
        ]
        return result


def finalize(conn: sqlite3.Connection, cfg: Config | None = None) -> dict[str, Any]:
    """Compute library-wide feature statistics and derive per-track energy scores."""
    min_library = int(EnergyAnalyzer.params["min_library"])
    tracks = list_tracks(conn)

    track_feats: dict[str, dict[str, float]] = {}
    for track in tracks:
        attrs = get_attributes(conn, track.track_id)
        if not all(k in attrs for k in ENERGY_WEIGHTS):
            continue
        feats: dict[str, float] = {}
        valid = True
        for key in ENERGY_WEIGHTS:
            val = attrs[key].value
            if val is None:
                valid = False
                break
            fval = float(val)
            if not math.isfinite(fval):
                valid = False
                break
            feats[key] = fval
        if valid:
            track_feats[track.track_id] = feats

    n = len(track_feats)
    if n < min_library:
        return {"n": n, "computed": 0, "reason": "energy-insufficient-library"}

    track_ids = list(track_feats.keys())
    stats: dict[str, tuple[int, float, float]] = {}
    for key in ENERGY_WEIGHTS:
        vals = [track_feats[tid][key] for tid in track_ids]
        mu = float(statistics.fmean(vals))
        sigma = float(statistics.stdev(vals))
        set_library_stats(conn, key, n, mu, sigma)
        stats[key] = (n, mu, sigma)

    e_raw_by_track: dict[str, float] = {}
    for tid in track_ids:
        e_raw = energy_from_stats(track_feats[tid], stats)
        assert e_raw is not None
        e_raw_by_track[tid] = e_raw

    e_raw_vals = list(e_raw_by_track.values())
    mean_e = float(statistics.fmean(e_raw_vals))
    stdev_e = float(statistics.stdev(e_raw_vals))
    set_library_stats(conn, "energy_raw", n, mean_e, stdev_e)

    source = f"{EnergyAnalyzer.name}:{EnergyAnalyzer.version}"
    for tid in track_ids:
        energy_val = _energy_from_cdf(e_raw_by_track[tid], mean_e, stdev_e)
        upsert_attribute(conn, tid, inferred("energy", energy_val, source))

    return {"n": n, "computed": n, "reason": None}
