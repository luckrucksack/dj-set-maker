"""The measurements a candidate loop is judged on.

Each metric answers a question a person would actually ask about a loop, and each is a *measured*
number rather than a taste claim. Where a number is a stand-in for taste it is marked `PROXY` in
its docstring and in the CLI output, because the difference between "this seam jumps by 0.3 % of
peak" and "this is cool" is the whole difference between a tool and a horoscope.

The seam metric deserves its own paragraph. A loop is played as `… end-2, end-1, start, start+1 …`,
so the waveform must survive two tests at that join: the value must not jump, and the slope must
not change. A jump is a click; a slope break is a tick. Both are measured at the file's native
sample rate, because a sample-exact claim cannot be made at a decimated rate — the very sample
that clicks may be the one resampling throws away. AGENTS.md already holds this standard for every
join in a render; a loop seam is a join.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .features import TrackFeatures, normalise_distribution
from .grid import Grid, LoopWindow

_EPS = 1e-12
# Below this the loop is effectively silent and every ratio in here is noise over noise.
SILENCE_FLOOR_DBFS = -50.0
# The band a bass note or a horn stab lives in. Above 2 kHz the "peak" is usually a cymbal, which
# is broadband and therefore not a stab at all.
STAB_BAND_HZ = (60.0, 2000.0)
STAB_PEAK_HALF_WIDTH_BINS = 3


@dataclass(frozen=True, slots=True)
class LoopMetrics:
    """Every measured quantity for one candidate window."""

    # --- splice ---------------------------------------------------------
    edge_residue: float          # max(|jump|, |slope mismatch|/2) / robust peak, 0 = seamless
    edge_residue_db: float       # the same, in dB below the loop's own peak

    # --- beat -----------------------------------------------------------
    pulse_alignment: float       # onset strength on the beat / between the beats
    backbeat_ratio: float | None  # onset strength on 2+4 / on 1+3, 4/4 only

    # --- steadiness -----------------------------------------------------
    energy_slope_db_per_bar: float
    energy_cv: float
    flatness_cv: float

    # --- repetition -----------------------------------------------------
    self_similarity: float       # onset-pattern agreement between the loop's own bars
    onset_density_per_bar: float

    # --- coolness proxies (not taste) -----------------------------------
    onset_variety: float         # PROXY: entropy of the 16th-note onset profile
    spectral_surprise: float     # PROXY: how unlike the track's median spectral shape it is
    peak_crest: float            # PROXY: strongest partial vs the band median, 60-2000 Hz
    peak_freq_hz: float

    # --- context --------------------------------------------------------
    rms_dbfs: float

    def as_dict(self) -> dict[str, float | None]:
        return {
            "edge_residue": self.edge_residue,
            "edge_residue_db": self.edge_residue_db,
            "pulse_alignment": self.pulse_alignment,
            "backbeat_ratio": self.backbeat_ratio,
            "energy_slope_db_per_bar": self.energy_slope_db_per_bar,
            "energy_cv": self.energy_cv,
            "flatness_cv": self.flatness_cv,
            "self_similarity": self.self_similarity,
            "onset_density_per_bar": self.onset_density_per_bar,
            "onset_variety": self.onset_variety,
            "spectral_surprise": self.spectral_surprise,
            "peak_crest": self.peak_crest,
            "peak_freq_hz": self.peak_freq_hz,
            "rms_dbfs": self.rms_dbfs,
        }


def seam_residue(y: np.ndarray, sr: int, start_s: float, end_s: float) -> tuple[float, float]:
    """How badly the waveform breaks when `end` is spliced back to `start`.

    Returns `(residue, residue_db)`, where `residue` is a fraction of the loop's own robust peak:
    0.0 is sample-exact continuity, 0.01 is a 1 % step. The robust peak is the 99.9th percentile of
    |y| over the loop rather than the true maximum, so one stray sample cannot define the scale
    and make every seam look clean.

    **The jump is measured against the loop's own typical sample-to-sample motion, not against
    zero.** A loop that is genuinely periodic still steps by one sample of waveform when it wraps:
    measured on a 500 Hz sine at 8 kHz, a *perfect* two-second loop has a raw wrap jump of 0.38 of
    its peak, which a naive metric reports as a loud click. What matters is whether the wrap looks
    like any other sample step in that material. So the metric is the part of the jump that
    exceeds the loop's own 99th-percentile step, which is zero for a truly periodic loop and grows
    with the size of the discontinuity. A DC or level offset is caught by comparing the mean of the
    last block of the loop with the mean of its first block.
    """
    if y.size == 0 or sr <= 0:
        return 1.0, 0.0
    s = int(round(start_s * sr))
    e = int(round(end_s * sr))
    s = max(0, min(s, y.size - 1))
    e = max(s + 4, min(e, y.size))
    seg = y[s:e]
    if seg.size < 8:
        return 1.0, 0.0

    scale = float(np.percentile(np.abs(seg), 99.9))
    if not np.isfinite(scale) or scale <= _EPS:
        return 1.0, 0.0

    # The largest step this material takes anywhere inside the loop. Anything at the seam up to
    # that size is indistinguishable from the music moving.
    typical = float(np.percentile(np.abs(np.diff(seg.astype(np.float64))), 99.0))

    jump = abs(float(y[s]) - float(y[e - 1]))
    level_excess = max(0.0, jump - typical)

    # Slope: the step into the seam against the step out of it. Halving keeps the two failure
    # modes on the same footing so neither dominates by construction.
    #
    # Only when there is signal at the seam. A loop that ends in the gap before a downbeat and
    # restarts on the attack has a legitimately discontinuous derivative — that is the onset, not
    # a click — and a discontinuity between two near-zero samples cannot be heard at all.
    slope_excess = 0.0
    seam_level = max(abs(float(y[s])), abs(float(y[e - 1])))
    if seam_level > 0.05 * scale:
        slope_in = float(y[e - 1]) - float(y[e - 2])
        slope_out = float(y[s + 1]) - float(y[s])
        slope_excess = max(0.0, abs(slope_out - slope_in) / 2.0 - typical)

    residue = max(level_excess, slope_excess) / scale
    residue_db = 20.0 * float(np.log10(max(residue, 1e-9)))
    return float(residue), float(residue_db)


def _beat_indices(grid: Grid, window: LoopWindow, n_beats: int) -> np.ndarray:
    first = grid.first_downbeat_s
    k0 = int(np.ceil((window.start_s - first) / grid.period_s - 1e-9))
    k1 = int(np.floor((window.end_s - first) / grid.period_s + 1e-9))
    if k1 <= k0:
        return np.empty(0, dtype=np.int64)
    ks = np.arange(k0, k1, dtype=np.int64)
    return ks[(ks >= 0) & (ks < n_beats)]


def _slope_per_bar(values: np.ndarray, beats_per_bar: int) -> float:
    """Least-squares slope of `values` over beat index, expressed per bar."""
    if values.size < 2:
        return 0.0
    x = np.arange(values.size, dtype=np.float64)
    x -= x.mean()
    denom = float(np.dot(x, x))
    if denom <= _EPS:
        return 0.0
    y = np.asarray(values, dtype=np.float64)
    return float(np.dot(x, y - y.mean()) / denom * beats_per_bar)


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na <= _EPS or nb <= _EPS:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def _self_similarity(profiles: list[np.ndarray]) -> float:
    """Mean onset-pattern agreement between the loop's own bars.

    A one-bar loop has no second bar to agree with, so its two halves are compared instead. The
    number is only meaningful as a comparison *within* a track: it says "this window repeats
    itself" and nothing about whether the repeat is good.
    """
    if not profiles:
        return 0.0
    if len(profiles) >= 2:
        sims = [
            _cosine(profiles[i], profiles[j])
            for i in range(len(profiles))
            for j in range(i + 1, len(profiles))
        ]
        return float(np.mean(sims)) if sims else 0.0
    p = profiles[0]
    half = p.size // 2
    if half < 2:
        return 0.0
    return _cosine(p[:half], p[half:])


def _onset_variety(profile16: np.ndarray) -> float:
    """PROXY. Entropy of where onsets fall across a bar's 16 sixteenths, normalised by log(16).

    0 means every onset lands on the same sixteenth; 1 means they are spread evenly. Syncopation
    scores high and a four-on-the-floor kick scores low — which is a statement about *variety*, not
    about quality. A perfect house loop would score badly here and that is a known bias.
    """
    p = normalise_distribution(profile16)
    p = p[p > 0]
    if p.size <= 1:
        return 0.0
    ent = -float(np.sum(p * np.log(p)))
    return float(ent / np.log(profile16.size))


def _spectral_surprise(loop_mel: np.ndarray, track_mel: np.ndarray) -> float:
    """PROXY. Total-variation distance between the loop's spectral shape and the track's median.

    Shape only — both sides are normalised to sum to 1, so a loud bar and a quiet bar with the same
    timbre score 0. Range 0..1: 0 identical, 1 disjoint.
    """
    a = normalise_distribution(loop_mel)
    b = normalise_distribution(track_mel)
    return float(0.5 * np.abs(a - b).sum())


def _peak_crest(
    spec: np.ndarray, freqs: np.ndarray, band_hz: tuple[float, float] = STAB_BAND_HZ
) -> tuple[float, float]:
    """PROXY. Strongest partial against the band's median level, and where it sits.

    A sustained bass note or a horn stab puts most of a narrow band's energy in one partial; a full
    mix spreads it. Crest of 1 means perfectly flat, 10 means the strongest partial is ten times the
    band median. The median is the baseline rather than the mean so one huge peak cannot inflate
    its own reference.
    """
    if spec.size == 0 or freqs.size != spec.size:
        return 1.0, 0.0
    band = (freqs >= band_hz[0]) & (freqs <= band_hz[1])
    if not np.any(band):
        return 1.0, 0.0
    v = np.asarray(spec[band], dtype=np.float64)
    med = float(np.median(v))
    if med <= _EPS:
        return 1.0, 0.0
    i = int(np.argmax(v))
    crest = float(v[i] / med)
    return crest, float(freqs[band][i])


def measure(
    window: LoopWindow,
    features: TrackFeatures,
    grid: Grid,
    track_median_mel: np.ndarray,
) -> LoopMetrics:
    """Every metric for one candidate. Pure function of the track's features."""
    residue, residue_db = seam_residue(features.y, features.sr, window.start_s, window.end_s)

    ks = _beat_indices(grid, window, features.n_beats)
    bpb = grid.beats_per_bar

    if ks.size:
        on = float(np.mean(features.beat_peak[ks]))
        off = float(np.mean(features.offbeat_peak[ks]))
        # Relative floor, so a loop with silence between the beats reports a large contrast rather
        # than dividing by an epsilon and reporting 2e13.
        pulse = on / max(off, 0.02 * on, _EPS)
        rms_beats = features.beat_rms[ks]
        flat_beats = features.beat_flatness[ks]
        rms_mean = float(np.mean(rms_beats))
        energy_cv = float(np.std(rms_beats) / max(rms_mean, _EPS))
        flat_mean = float(np.mean(flat_beats))
        flat_cv = float(np.std(flat_beats) / max(flat_mean, _EPS))
        energy_db = 20.0 * np.log10(np.maximum(rms_beats.astype(np.float64), 1e-9))
        energy_slope = _slope_per_bar(energy_db, bpb)
        rms_dbfs = 20.0 * float(np.log10(max(rms_mean, 1e-9)))
    else:
        pulse = 0.0
        energy_cv = 1.0
        flat_cv = 1.0
        energy_slope = 0.0
        rms_dbfs = -120.0

    backbeat: float | None = None
    if bpb == 4 and ks.size:
        pos = ks % 4
        back = features.beat_peak[ks][(pos == 1) | (pos == 3)]
        front = features.beat_peak[ks][(pos == 0) | (pos == 2)]
        if back.size and front.size:
            backbeat = float(np.mean(back) / max(float(np.mean(front)), _EPS))

    # Onset-pattern profile per bar, for repetition. A bar with fewer than `bpb` beats at the end
    # of the track is skipped rather than padded: a short bar is not a bar.
    profiles: list[np.ndarray] = []
    profile16 = np.zeros(16, dtype=np.float64)
    bars_seen = 0
    for j in range(window.n_bars):
        k_start = int(round((grid.bar_start(window.start_bar + j) - grid.first_downbeat_s) / grid.period_s))
        k_end = k_start + bpb
        if k_start < 0 or k_end > features.n_beats:
            continue
        profiles.append(features.beat_quarter[k_start:k_end].reshape(-1).astype(np.float64))
        bars_seen += 1

        bar_a = grid.bar_start(window.start_bar + j)
        for s16 in range(16):
            t0 = bar_a + window.bar_s * s16 / 16.0
            t1 = bar_a + window.bar_s * (s16 + 1) / 16.0
            a = max(0, min(features.onset_env.size, int(round(t0 * features.sr / features.hop))))
            b = max(a, min(features.onset_env.size, int(round(t1 * features.sr / features.hop))))
            if b > a:
                profile16[s16] += float(features.onset_env[a:b].mean())
    if bars_seen:
        profile16 /= bars_seen

    self_sim = _self_similarity(profiles)
    variety = _onset_variety(profile16) if bars_seen else 0.0

    bar_idx = [
        i for i in range(window.start_bar, window.start_bar + window.n_bars) if 0 <= i < features.n_bars
    ]
    if bar_idx:
        loop_mel = features.bar_mel[bar_idx].astype(np.float64).mean(axis=0)
        loop_spec = features.bar_spec[bar_idx].astype(np.float64).mean(axis=0)
    else:
        loop_mel = np.zeros(track_median_mel.size, dtype=np.float64)
        loop_spec = np.zeros(features.spec_freqs.size, dtype=np.float64)
    surprise = _spectral_surprise(loop_mel, track_median_mel)
    crest, crest_hz = _peak_crest(loop_spec, features.spec_freqs)

    lo_frame = int(round(window.start_s * features.sr / features.hop))
    hi_frame = int(round(window.end_s * features.sr / features.hop))
    if features.onset_frames.size:
        n_onsets = int(
            np.count_nonzero(
                (features.onset_frames >= lo_frame) & (features.onset_frames < hi_frame)
            )
        )
    else:
        n_onsets = 0
    density = n_onsets / float(max(1, window.n_bars))

    return LoopMetrics(
        edge_residue=residue,
        edge_residue_db=residue_db,
        pulse_alignment=pulse,
        backbeat_ratio=backbeat,
        energy_slope_db_per_bar=energy_slope,
        energy_cv=energy_cv,
        flatness_cv=flat_cv,
        self_similarity=self_sim,
        onset_density_per_bar=density,
        onset_variety=variety,
        spectral_surprise=surprise,
        peak_crest=crest,
        peak_freq_hz=crest_hz,
        rms_dbfs=rms_dbfs,
    )
