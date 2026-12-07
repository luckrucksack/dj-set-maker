"""Frame-level features, computed once per track and sliced per candidate.

The reason this is a separate pass rather than a function per metric: a 30 s preview yields 45
candidates and a 4-minute track yields ~600. Recomputing an onset envelope per candidate would be
600 spectrograms of the same audio. Everything here is a function of the *track*, and a candidate
is a slice of it, so scoring is array indexing rather than DSP.

Memory is bounded per track, not per candidate: the mono waveform at the native rate plus a
32-band mel spectrogram plus two frame arrays. For a 6-minute 44.1 kHz track that is roughly
63 MB + 2 MB + 2 MB, and it does not grow with the number of candidates. The per-bar spectra are
accumulated one bar at a time (`bar_spectra`), so no full-length STFT is ever held.

The mel bands are used for *shape* comparisons only (a normalised distribution over 32 bands), not
for pitch or timbre claims. 32 bands is coarse on purpose — it is enough to say "this bar sounds
unlike the rest of the track" and not enough to pretend we know why.
"""

from __future__ import annotations

from dataclasses import dataclass

import librosa
import numpy as np

from .grid import Grid

# 23.2 ms at 22.05 kHz is librosa's 512-sample default; keeping the *time* constant means the
# analysis is the same regardless of the file's native rate.
TARGET_HOP_S = 512 / 22050
N_MELS = 32
SEAM_N_FFT = 4096


def hop_for(sr: int) -> int:
    """Hop length in samples that keeps the frame rate at ~43 Hz for any sample rate."""
    return max(1, int(round(sr * TARGET_HOP_S)))


@dataclass(slots=True)
class TrackFeatures:
    """Everything a candidate needs, computed once."""

    sr: int
    hop: int
    y: np.ndarray                 # mono float32 at the native rate, for the seam only
    duration_s: float
    onset_env: np.ndarray         # (n_frames,)
    onset_frames: np.ndarray      # frame indices of detected onsets, for density
    rms: np.ndarray               # (n_frames,)
    flatness: np.ndarray          # (n_frames,)
    mel: np.ndarray               # (N_MELS, n_frames) power
    bar_mel: np.ndarray           # (n_bars, N_MELS) power, mean per bar
    bar_spec: np.ndarray          # (n_bars, n_bins) magnitude, mean per bar
    spec_freqs: np.ndarray        # (n_bins,)
    beat_peak: np.ndarray         # (n_beats,) peak onset strength at the beat
    offbeat_peak: np.ndarray      # (n_beats,) peak onset strength at the half-beat
    beat_quarter: np.ndarray      # (n_beats, 4) onset strength per quarter of the beat
    beat_rms: np.ndarray          # (n_beats,)
    beat_flatness: np.ndarray     # (n_beats,)
    n_beats: int
    n_bars: int

    def frame_of(self, t: float) -> int:
        return int(round(t * self.sr / self.hop))

    def frames(self, start_s: float, end_s: float) -> slice:
        lo = max(0, self.frame_of(start_s))
        hi = min(self.onset_env.size, self.frame_of(end_s))
        return slice(lo, max(lo, hi))


def bar_spectra(
    y: np.ndarray, sr: int, grid: Grid, n_bars: int, n_fft: int = SEAM_N_FFT
) -> tuple[np.ndarray, np.ndarray]:
    """Mean magnitude spectrum per bar, accumulated one bar at a time.

    One bar of a 2.5 s track at 44.1 kHz is ~110 k samples; its STFT is ~54 frames of 2049 bins.
    Accumulating bar by bar keeps the peak allocation at one bar's transform rather than the whole
    track's, which is the difference between 0.4 MB and 130 MB on a long track.
    """
    if n_bars <= 0:
        empty = np.zeros((0, n_fft // 2 + 1), dtype=np.float32)
        return empty, librosa.fft_frequencies(sr=sr, n_fft=n_fft).astype(np.float64)

    freqs = librosa.fft_frequencies(sr=sr, n_fft=n_fft).astype(np.float64)
    out = np.zeros((n_bars, n_fft // 2 + 1), dtype=np.float32)
    bar_s = grid.bar_s
    for i in range(n_bars):
        a = int(round(grid.bar_start(i) * sr))
        b = int(round(grid.bar_start(i) + bar_s * sr))
        a = max(0, min(a, y.size))
        b = max(a, min(b, y.size))
        if b - a < n_fft:
            continue
        mag = np.abs(librosa.stft(y[a:b], n_fft=n_fft, hop_length=n_fft // 2))
        out[i] = mag.mean(axis=1).astype(np.float32)
    return out, freqs


def compute_features(y: np.ndarray, sr: int, grid: Grid) -> TrackFeatures:
    """Build the per-track feature set. `y` must be mono float32 at `sr`."""
    y = np.ascontiguousarray(y, dtype=np.float32)
    if y.ndim == 2:
        if y.shape[1] != 1:
            raise ValueError(
                f"compute_features takes a mono signal, got {y.shape[1]} channels"
            )
        y = y[:, 0]
    if y.ndim != 1:
        raise ValueError(f"compute_features takes a 1-D signal, got shape {y.shape}")
    hop = hop_for(sr)
    duration_s = y.size / float(sr)

    onset_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    onset_frames = librosa.onset.onset_detect(
        onset_envelope=onset_env, sr=sr, hop_length=hop, units="frames", backtrack=False
    )
    rms = librosa.feature.rms(y=y, hop_length=hop)[0]
    flatness = librosa.feature.spectral_flatness(y=y, hop_length=hop)[0]
    mel = librosa.feature.melspectrogram(
        y=y, sr=sr, n_fft=2048, hop_length=hop, n_mels=N_MELS, power=2.0
    )

    n_frames = int(min(onset_env.size, rms.size, flatness.size, mel.shape[1]))
    onset_env = np.ascontiguousarray(onset_env[:n_frames], dtype=np.float32)
    rms = np.ascontiguousarray(rms[:n_frames], dtype=np.float32)
    flatness = np.ascontiguousarray(flatness[:n_frames], dtype=np.float32)
    mel = np.ascontiguousarray(mel[:, :n_frames], dtype=np.float32)

    n_bars = grid.n_bars(duration_s)
    bar_spec, spec_freqs = bar_spectra(y, sr, grid, n_bars)

    bar_mel = np.zeros((n_bars, N_MELS), dtype=np.float32)
    for i in range(n_bars):
        a = int(round(grid.bar_start(i) * sr / hop))
        b = int(round((grid.bar_start(i) + grid.bar_s) * sr / hop))
        a = max(0, min(a, n_frames))
        b = max(a, min(b, n_frames))
        if b > a:
            bar_mel[i] = mel[:, a:b].mean(axis=1)

    n_beats = int(np.floor((duration_s - grid.first_downbeat_s) / grid.period_s + 1e-9))
    n_beats = max(0, n_beats)
    beat_peak = np.zeros(n_beats, dtype=np.float32)
    offbeat_peak = np.zeros(n_beats, dtype=np.float32)
    beat_quarter = np.zeros((n_beats, 4), dtype=np.float32)
    beat_rms = np.zeros(n_beats, dtype=np.float32)
    beat_flat = np.zeros(n_beats, dtype=np.float32)

    # Peak over a small window, not mean over the beat. A mean over 27 frames drowns a single
    # onset in the decay that follows it: measured on "Nuthin' but a G Thang", the mean on-beat
    # was 2.28 and the mean between beats 2.46, while the *peaks* were 13.3 and 2.3. The peak is
    # the question being asked ("is there an attack here?"), so the peak is what gets measured.
    # Both sides use the same ±2-frame window (~46 ms at 44.1 kHz) so the ratio is like for like.
    peak_radius = 2
    for k in range(n_beats):
        t0 = grid.first_downbeat_s + k * grid.period_s
        t1 = t0 + grid.period_s

        c = int(round(t0 * sr / hop))
        lo, hi = max(0, c - peak_radius), min(n_frames, c + peak_radius + 1)
        if hi > lo:
            beat_peak[k] = float(onset_env[lo:hi].max())

        cm = int(round((t0 + grid.period_s / 2.0) * sr / hop))
        lo2, hi2 = max(0, cm - peak_radius), min(n_frames, cm + peak_radius + 1)
        if hi2 > lo2:
            offbeat_peak[k] = float(onset_env[lo2:hi2].max())

        a = max(0, min(n_frames, int(round(t0 * sr / hop))))
        b = max(a, min(n_frames, int(round(t1 * sr / hop))))
        if b <= a:
            continue
        beat_rms[k] = rms[a:b].mean()
        beat_flat[k] = flatness[a:b].mean()
        edges = np.linspace(a, b, 5).astype(int)
        for q in range(4):
            qlo, qhi = int(edges[q]), int(edges[q + 1])
            if qhi > qlo:
                beat_quarter[k, q] = onset_env[qlo:qhi].mean()

    return TrackFeatures(
        sr=sr,
        hop=hop,
        y=y,
        duration_s=duration_s,
        onset_env=onset_env,
        onset_frames=np.asarray(onset_frames, dtype=np.int64),
        rms=rms,
        flatness=flatness,
        mel=mel,
        bar_mel=bar_mel,
        bar_spec=bar_spec,
        spec_freqs=spec_freqs,
        beat_peak=beat_peak,
        offbeat_peak=offbeat_peak,
        beat_quarter=beat_quarter,
        beat_rms=beat_rms,
        beat_flatness=beat_flat,
        n_beats=n_beats,
        n_bars=n_bars,
    )


def median_mel(features: TrackFeatures) -> np.ndarray:
    """The track's typical spectral shape, as a normalised distribution over the mel bands.

    The median, not the mean: one loud chorus should not define "normal" for a quiet verse, and a
    mean would let it.
    """
    if features.bar_mel.size == 0:
        return np.full(N_MELS, 1.0 / N_MELS, dtype=np.float64)
    med = np.median(features.bar_mel.astype(np.float64), axis=0)
    total = float(med.sum())
    if total <= 0.0:
        return np.full(N_MELS, 1.0 / N_MELS, dtype=np.float64)
    return med / total


def normalise_distribution(vec: np.ndarray) -> np.ndarray:
    v = np.asarray(vec, dtype=np.float64)
    total = float(v.sum())
    if total <= 0.0 or not np.isfinite(total):
        return np.full(v.size, 1.0 / max(1, v.size), dtype=np.float64)
    return v / total
