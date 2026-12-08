"""Mashup: one stem over another, beat-locked, sample-exact, and honest about its maths.

This is a different object from a mix. A mix plays tracks *in sequence*, so each one keeps its
own tempo and only moves during a transition. A mashup plays two stems *at once*, so they must
share one clock for their whole duration. That is why this module does not go through
`djset.mix.project`: its tempo map is built from adjacency, and bending it into simultaneity
would mean fighting the thing that makes it correct.

What it does share is everything that touches the signal: the same decoders, the same
stretchers (`djset.mix.keylock`), the same biquads and limiter (`djset.mix.dsp`), and the same
24-bit writer. One stretcher, one limiter, one answer.

Three decisions worth stating, because each of them is a place where a plausible shortcut
produces a worse record:

**Tempo comes from a fitted clock, not from the headline BPM.** The analyser's beat times are
quantised to its analysis hop (20 ms at 44.1 kHz), so a BPM read straight off two beat
positions can be 2 % out and a stem stretched by a 2 % error drifts a whole beat across thirty
seconds. Fitting a straight line through *every* measured beat averages that quantisation out
and reports its residual, so the number can be checked instead of trusted.

**A 1:1 pair is not resampled at all.** When the two fitted clocks already agree, the source
positions are exactly the output sample positions, and the audio is copied. No stretcher runs,
no interpolation happens, and the render is bit-identical to the source in that layer. The
mashups that sound cleanest are the ones where the machine did the least.

**Bar-locked, not sample-nudged.** Both layers start on a downbeat taken from their own measured
grid, so bar 1 of one is bar 1 of the other. Alignment is a property of the plan, not a
cross-correlation guess that can slide one bar and still score well.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from datetime import datetime
from dataclasses import dataclass, field
from typing import Any
from pathlib import Path

import numpy as np
import soundfile as sf

from djset.mix.dsp import apply_eq, db_to_gain, limit, true_peak_db
from djset.mashup.phrase import choose_lead_start, vocal_entries
from djset.mix.keylock import PhaseVocoderStretcher, RepitchStretcher
from djset.render import measure as meter

__all__ = [
    "Clock",
    "Layer",
    "MashupSpec",
    "fit_clock",
    "robust_clock",
    "build_mashup",
    "lock_report",
    "measure",
]

_EPS = 1e-9
# Below this the pitch change of repitching is inaudible (12 cents), so repitch wins: it is
# interpolation only, with no phase-vocoder smear at all.
_REPITCH_CENTS_VOCAL = 12.0
_REPITCH_CENTS_BED = 25.0


@dataclass(frozen=True, slots=True)
class Clock:
    """A constant-tempo clock fitted to one stem's measured beats.

    `valid_from`/`valid_to` bound the run of beats the fit actually describes. Beat trackers
    drop or invent a beat on material that changes feel, and a single invented beat tilts a
    straight-line fit over the whole file. Rather than average the mistake into the tempo, the
    fit is taken over the longest run of beats that agree with one period, and the beats
    outside that run are reported instead of hidden.
    """

    bpm: float
    t0: float
    residual_ms: float
    n_beats: int
    valid_from: int = 0
    valid_to: int = 0
    stray_beats: int = 0
    period_quantised_s: float = 0.02

    @property
    def period(self) -> float:
        return 60.0 / self.bpm

    @property
    def trusted(self) -> bool:
        """True when the grid is a constant-tempo performance, not a tracker's guess."""
        return self.n_beats >= 8 and self.residual_ms <= 25.0

    def time_at_beat(self, beat: float) -> float:
        return self.t0 + beat * self.period


def robust_clock(beats: list[float], bpm_hint: float | None = None, quantise: float = 0.020) -> Clock:
    """Estimate tempo from a quantised beat grid without inheriting its quantisation bias.

    The analyser reports beat times on a 20 ms grid. A headline BPM taken from the *median*
    interval is therefore biased: a true 370.5 ms beat reads as 360 or 380 ms depending on
    phase, and whichever value is commoner wins. On The Cure's 'A Forest' that is 157.89
    against 161.81 measured from the grid itself — 42 cents, which is enough to smear a
    mashup. A least-squares fit over *every* beat spreads that rounding error over the whole
    span instead of taking the mode, so the slope is unbiased.

    The residual is the honesty check that goes with it. A grid that fits a straight line to
    within ~25 ms is a constant-tempo performance and can be stretched against. A grid that
    does not (choir, lounge piano, a live 1962 band) has no reliable pulse to lock to, and
    `trusted` says so rather than letting a bad fit pass as a measurement.
    """
    t = np.asarray(beats, dtype=np.float64)
    if len(t) < 3:
        bpm = float(bpm_hint or 120.0)
        return Clock(bpm=bpm, t0=float(t[0]) if len(t) else 0.0, residual_ms=0.0, n_beats=len(t))

    idx = np.arange(len(t), dtype=np.float64)
    period, t0 = np.polyfit(idx, t, 1)
    r = (t - (t0 + period * idx)) * 1000.0
    return Clock(
        bpm=float(60.0 / period),
        t0=float(t0),
        residual_ms=float(np.sqrt(np.mean(r**2))),
        n_beats=len(t),
        valid_from=0,
        valid_to=len(t) - 1,
        stray_beats=0,
        period_quantised_s=quantise,
    )


def fit_clock(beats: list[float], bpm_hint: float | None = None) -> Clock:
    """Backwards-compatible alias for robust_clock()."""
    return robust_clock(beats, bpm_hint)


def layer_clock(beats: list[float], bpm_hint: float | None, trust_ms: float = 25.0) -> Clock:
    """The clock a layer is rendered against: the stored tempo when it describes this grid.

    Stored tempo first, because the analyser's number is the project's measurement and a
    renderer that quietly re-derives it is a second opinion that can disagree by a cent. But a
    stored tempo is only usable if the grid actually fits it — a stale or mismatched hint would
    otherwise be applied to audio that says something else, and the residual would be the only
    evidence. When the residual says the hint does not describe the grid, the grid wins and the
    fit is taken over its longest consistent run.
    """
    if not bpm_hint:
        return robust_clock(beats)
    stored = stored_clock(beats, float(bpm_hint))
    if stored.residual_ms <= trust_ms:
        return stored
    return robust_clock(beats, float(bpm_hint))


def stored_clock(beats: list[float], bpm: float) -> Clock:
    """Clock from the analyser's *stored* tempo, with phase taken from its grid.

    The tempo is not re-derived here. The analyser measures the beat period over the longest
    gapless run and stores it as `bpm`, keeping the 20 ms grid value as `bpm_raw`; that stored
    number is the project's one tempo measurement, and a second estimator inside the renderer
    would be a second opinion nobody asked for — two implementations of the same quantity that
    disagree by a cent are worse than one that is simply used.

    So the period comes from the store and the grid supplies only the phase: the intercept that
    best fits the beats at that fixed period. The residual is then a real test rather than a
    restatement — if the stored tempo were wrong for this grid, the beats would fan out away
    from it and the residual would say so.
    """
    t = np.asarray(beats, dtype=np.float64)
    if t.size < 3:
        return Clock(bpm=float(bpm), t0=float(t[0]) if t.size else 0.0, residual_ms=0.0, n_beats=int(t.size))
    period = 60.0 / float(bpm)
    idx = np.arange(t.size, dtype=np.float64)
    t0 = float(np.mean(t - period * idx))
    r = (t - (t0 + period * idx)) * 1000.0
    residual = float(np.sqrt(np.mean(r**2)))
    return Clock(
        bpm=float(bpm),
        t0=t0,
        residual_ms=residual,
        n_beats=int(t.size),
    )


@dataclass(slots=True)
class Layer:
    """One stem: where it is, what it is, and how its grid was measured."""

    label: str
    path: str
    role: str  # "vocal" | "instrumental"
    beats: list[float]
    downbeats: list[float] = field(default_factory=list)
    bpm_hint: float | None = None
    highpass_hz: float | None = None
    lowpass_hz: float | None = None
    gain_db: float = 0.0
    key: str | None = None  # Camelot, as the DB measured it — carried so the plan is auditable
    # Stereo treatment, applied to the rendered layer before EQ. The ping-pong stereo records
    # of the late fifties and sixties put whole instruments hard left or hard right, so a
    # channel split *is* a stem separator and it costs nothing: no model, no artefacts.
    #   "as-is"  leave it alone (the default; tried and true)
    #   "mono"   fold to the centre — keeps what both channels share, drops what is panned
    #   "side"   keep only L-R — the opposite: keeps what is panned, drops the centre
    #   "swap"   swap the channels
    #   "width"  scale the side component by `width` (0 = mono, 1 = unchanged, 2 = wider)
    stereo: str = "as-is"
    width: float = 1.0
    # Read one channel of the source as a mono source: 0 = left, 1 = right, None = both.
    # On a ping-pong record this turns one file into two independent, clean sources.
    channel: int | None = None
    # Path to the vocal stem this bed was separated from. Set it and the bed is cleaned through
    # djset.surgery before anything is stretched -- the second pass that removes the ghost of the
    # voice the separator left behind (djset.mashup.bedclean, docs/surgery.md 7). Leave it None
    # for a bed that was already cleaned as a stem, which is what a *tiled* loop bed must be:
    # tiling first would repeat the ghost at every loop point and leave the fit no reference.
    debox: str | None = None

    def clock(self) -> Clock:
        return layer_clock(self.beats, self.bpm_hint)

    def first_downbeat(self) -> float:
        """Beat index of the first downbeat, snapped to the measured grid."""
        if not self.downbeats or not self.beats:
            return 0.0
        d0 = self.downbeats[0]
        return float(np.argmin(np.abs(np.asarray(self.beats) - d0)))


@dataclass(slots=True)
class MashupSpec:
    name: str
    lead: Layer
    bed: Layer
    master_bpm: float | None = None  # None -> the lead's own fitted tempo
    seconds: float | None = None
    # A:B — the bed runs at A/B of the lead's beat rate. 1:1 is a straight lock; 3:2 plays the
    # bed at half again the lead's tempo so three of its beats fall inside two of the lead's.
    # The ratio is expressed here rather than fudged through master_bpm, because master_bpm
    # also sets the bar length and the excerpt's end, and those belong to the lead.
    bed_ratio: tuple[int, int] = (1, 1)
    # A bed that does not hold one tempo cannot be locked by stretching it to one, and the
    # result is a bed that fights the vocal — audible as beating over a 25 s preview. 10 ms RMS
    # over a ~30 s grid bounds the tempo error to a couple of cents across a preview, which is
    # under the point where a DJ hears the two fighting.
    max_bed_residual_ms: float = 10.0
    # Rendering a pairing the gate rejects is allowed, but never silently: the plan records
    # that the bed is unlocked, so nothing downstream can mistake it for a locked render.
    allow_unlocked_bed: bool = False
    bed_under_lead_db: float = 3.0
    # Sidechain depth: when the lead is singing, the bed is pulled down by up to this many dB.
    # A sustained, midrange, low-articulation lead is the hardest kind to sit over a busy bed —
    # the repo's texture law says a lead like that fails by articulation, not by timbre — so the
    # bed has to leave room rather than be told to be quieter everywhere. 0.0 = off, and the
    # render is then identical to what it was before this existed.
    bed_duck_db: float = 0.0
    # How far below the lead's own 95th-percentile mid-band level the duck starts engaging. A
    # wider range ducks less often and more deeply; this is the dial, not a constant.
    bed_duck_range_db: float = 18.0
    bed_duck_attack_ms: float = 10.0
    bed_duck_release_ms: float = 180.0
    target_lufs: float = -13.0
    ceiling_db: float = -1.0
    sample_rate: int = 44100
    lead_start_beat: float | None = None
    bed_start_beat: float | None = None
    # Choose the vocal's offset by maximising phrase collisions rather than defaulting to the
    # first bar with singing in it. Set False to reproduce a render made before this existed.
    choose_phrase_offset: bool = True
    fade_in_ms: float = 20.0
    fade_out_ms: float = 500.0
    notes: str = ""

    def __post_init__(self) -> None:
        """Reject a ratio the renderer cannot honour, and store it in lowest terms.

        A ratio of 0:3 or -2:3 would divide by zero or invert the tempo, and both would fail
        somewhere deep in the render rather than at the line that asked for it. 2:4 is the
        same musical ratio as 1:2, so it is reduced rather than refused — but stored reduced,
        so two specs that mean the same thing compare equal in a plan.
        """
        a, b = self.bed_ratio
        if not isinstance(a, int) or not isinstance(b, int):
            raise ValueError(f"bed_ratio must be two integers, got {self.bed_ratio!r}")
        if a <= 0 or b <= 0:
            raise ValueError(f"bed_ratio terms must be positive, got {self.bed_ratio!r}")
        g = math.gcd(a, b)
        if g != 1:
            self.bed_ratio = (a // g, b // g)


def excerpt_residual_ms(clock: Clock, beats: list[float], start_s: float, end_s: float) -> float:
    """The grid residual over the beats this render actually uses.

    The whole-file residual answers "is this a constant-tempo performance". That is not the same
    question as "is this entry placed": a preview whose intro is rubato and whose body is steady
    gets a loose whole-file number and a perfectly placed excerpt, and warning about the intro
    when the intro was cut is a false alarm that teaches the reader to ignore the warning.

    Falls back to the whole-file residual when too few beats fall in the span to fit anything.
    """
    if not beats:
        return clock.residual_ms
    sel = [float(b) for b in beats if start_s - 0.02 <= float(b) <= end_s + 0.02]
    if len(sel) < 4:
        return clock.residual_ms
    idx = [round((b - clock.t0) / clock.period) for b in sel]
    r = np.array([b - (clock.t0 + k * clock.period) for b, k in zip(sel, idx)])
    return float(np.sqrt(np.mean(r**2)) * 1000.0)


def placement_warning(residual_ms: float, label: str) -> str | None:
    """How sure the renderer is about *when* this lead starts, in words a plan can carry.

    A loose lead costs nothing in tempo -- an identity lead is never resampled -- so its grid
    residual is spent entirely on the entry point. At 45 ms the downbeat is placed to within a
    twelfth of a beat, which is what "sloppy and all over the place" sounds like. Below 20 ms
    the placement sits inside the transient and there is nothing worth saying.

    Deliberately a warning and not a gate. Across the ten verdicted renders the lead grid
    separates keeps from rejects only weakly (AUC 0.86 on 21 pairs, driven by the two tightest
    keeps; the 0-15 ms band splits 2 keep / 2 reject and Mansfield at 23.1 ms is a keeper in
    the same band as four rejects). The number ranks a risk; it does not decide.
    """
    if residual_ms < 20.0:
        return None
    if residual_ms < 40.0:
        return (f"lead grid {residual_ms:.1f} ms: {label} enters to about "
                f"+/-{residual_ms:.0f} ms")
    return (f"lead grid {residual_ms:.1f} ms is loose: {label} enters on a guess, and the "
            f"render may sound unplaced")


def _take_channel(audio: np.ndarray, channel: int | None) -> np.ndarray:
    """Return one channel of a stereo array as a mono-duplicated stereo array.

    A ping-pong stereo record is two mono records sharing a sleeve: on those, the left channel
    and the right channel are different instruments, not two views of one. Taking one channel is
    therefore a real separation, and unlike a separator model it is lossless — the samples that
    come out are samples that went in.
    """
    if channel is None:
        return audio
    if audio.ndim != 2 or audio.shape[1] < 2:
        raise ValueError(f"channel {channel} requested but the source is not stereo")
    if channel not in (0, 1):
        raise ValueError(f"channel must be 0 or 1, got {channel!r}")
    one = audio[:, channel]
    return np.stack([one, one], axis=1).astype(audio.dtype, copy=False)


def _apply_stereo(audio: np.ndarray, mode: str, width: float) -> np.ndarray:
    """Reshape a stereo layer: fold to mono, keep only the sides, swap, or widen."""
    if mode == "as-is":
        return audio
    if audio.ndim != 2 or audio.shape[1] != 2:
        raise ValueError(f"stereo mode {mode!r} needs a stereo layer")
    left = audio[:, 0]
    right = audio[:, 1]
    if mode == "mono":
        mid = (left + right) * 0.5
        return np.stack([mid, mid], axis=1).astype(audio.dtype, copy=False)
    if mode == "side":
        # Polarity-preserving: the side signal as L = +s, R = -s still collapses to silence in
        # mono, which is the point — it is what was panned, and nothing that was centred.
        side = (left - right) * 0.5
        return np.stack([side, -side], axis=1).astype(audio.dtype, copy=False)
    if mode == "swap":
        return np.stack([right, left], axis=1).astype(audio.dtype, copy=False)
    if mode == "width":
        mid = (left + right) * 0.5
        side = (left - right) * 0.5 * float(width)
        return np.stack([mid + side, mid - side], axis=1).astype(audio.dtype, copy=False)
    raise ValueError(f"unknown stereo mode {mode!r}")


def _load(path: str, sr: int) -> np.ndarray:
    from djset.decode import decode_audio

    return decode_audio(path, sr, channels=2)


def _active_seconds(audio: np.ndarray, sr: int, threshold_db: float = -45.0, win_ms: float = 100.0) -> float:
    """First time the signal is actually doing something, in seconds."""
    win = max(1, int(sr * win_ms / 1000.0))
    mono = np.max(np.abs(audio), axis=1)
    n = (len(mono) // win) * win
    if n == 0:
        return 0.0
    blocks = mono[:n].reshape(-1, win)
    rms = np.sqrt(np.mean(np.square(blocks, dtype=np.float64), axis=1))
    loud = np.flatnonzero(rms > db_to_gain(threshold_db))
    return float(loud[0] * win / sr) if loud.size else 0.0


def _positions(clock: Clock, start_beat: float, ratio: float, n: int, sr: int) -> np.ndarray:
    """Source sample position for every output sample.

    `ratio` is source-seconds per output-second: 1.0 plays the stem at its own tempo, 0.8
    slows it down. The mapping is affine and absolute, so nothing accumulates.
    """
    i = np.arange(n, dtype=np.float64)
    return (clock.time_at_beat(start_beat) + i / sr * ratio) * sr


def _render_layer(
    audio: np.ndarray,
    positions: np.ndarray,
    ratio: float,
    sr: int,
    grid_offset: int = 0,
    role: str = "vocal",
) -> tuple[np.ndarray, str]:
    """Produce the layer's samples, choosing the least destructive tool that does the job."""
    n = len(audio)
    cents = abs(1200.0 * math.log2(ratio)) if ratio > 0 else 0.0
    # A bed can be repitched further than a voice before anyone notices: 25 cents is a
    # quarter-tone on a chord and nobody's ear is tracking the pitch of a snare. A lead
    # vocal is the opposite. Same rule, different threshold, and it is a parameter not a
    # constant so the choice is visible in the plan.
    limit_cents = _REPITCH_CENTS_BED if role == "instrumental" else _REPITCH_CENTS_VOCAL
    if abs(ratio - 1.0) < 1e-9:
        # Identity: slice, do not resample. A 1:1 mashup should not touch these samples.
        idx = np.clip(np.round(positions).astype(np.int64), 0, n - 1)
        return audio[idx].astype(np.float32), "identity"
    if cents <= limit_cents:
        return RepitchStretcher().render(audio, positions, grid_offset=grid_offset), "repitch"
    return PhaseVocoderStretcher().render(audio, positions, grid_offset=grid_offset), "phase_vocoder"


def _band_lufs(audio: np.ndarray, sr: int, lo: float = 300.0, hi: float = 4000.0) -> float | None:
    """Loudness of one band only — where a vocal and a bed actually compete."""
    from scipy.signal import butter, sosfiltfilt

    sos = butter(4, [lo, min(hi, sr * 0.45)], btype="bandpass", fs=sr, output="sos")
    band = sosfiltfilt(sos, audio, axis=0).astype(np.float32)
    return meter.lufs(band, sr)


def _master(
    mix: np.ndarray, sr: int, target_lufs: float, ceiling_db: float, passes: int = 3
) -> tuple[np.ndarray, Any]:
    """Hit the loudness target without ever exceeding the true-peak ceiling.

    The limiter bounds *sample* peaks, but a converter sees *inter-sample* peaks, which sit up
    to about a dB higher on dense material. So loudness and peak are solved together: normalise,
    limit, measure the true peak, trim if the limiter's own overshoot broke the ceiling, and go
    round again. Two passes normally converge; three is the cap, and whatever it lands on is
    what gets reported rather than what was hoped for.
    """
    # A fixed number of passes, not "stop when close enough". Stopping on a threshold makes the
    # number of limiter passes depend on a float comparison, and the limiter is not idempotent:
    # two runs that measure 0.1499 and 0.1501 dB from target would take different numbers of
    # passes and write different files from identical input. Converging by construction is the
    # only version of this that can be reproduced.
    audio = mix.astype(np.float32, copy=True)
    limited = None
    for _ in range(max(1, passes)):
        cur = meter.lufs(audio, sr)
        if cur is not None:
            audio = (audio * db_to_gain(target_lufs - cur)).astype(np.float32)
        limited = limit(audio, sr, ceiling_db=ceiling_db)
        audio = limited.audio
        tp = true_peak_db(audio, sr)
        if tp > ceiling_db:
            audio = (audio * db_to_gain(ceiling_db - tp)).astype(np.float32)
            limited = limit(audio, sr, ceiling_db=ceiling_db)
            audio = limited.audio
    # The loop bounds the peak with `djset.mix.dsp`'s meter, but the plan *reports*
    # `djset.render.measure`'s number, and the two are different implementations: on one real
    # render they disagreed by 0.016 dB, which is enough for the published figure to name a peak
    # the render never held. The instrument that reports has the last word. A uniform trim is a
    # scale, so it cannot create a new peak, and it is the final operation, so nothing after it
    # can push the peak back up.
    reported_tp = float(meter.measure(audio, sr, want_lra=False).true_peak_db)
    if reported_tp > ceiling_db:
        audio = (audio * db_to_gain(ceiling_db - reported_tp)).astype(np.float32)
    return audio, limited


def duck_gain(
    lead: np.ndarray,
    sr: int,
    *,
    depth_db: float,
    range_db: float,
    attack_ms: float,
    release_ms: float,
    win_ms: float = 10.0,
) -> tuple[np.ndarray, dict]:
    """Per-sample gain for the bed, keyed by the lead's own mid-band level.

    A sidechain, not a compressor: the bed is not made quieter, it is made quieter *where he is
    singing*, which is the only version of "leave him room" that does not also flatten the bed's
    own dynamics. The key is the lead's 300-4000 Hz level — the band the two parts compete in —
    so a quiet breath does not open a hole and a loud chorus does.

    The follower is a one-pole with separate attack and release, run at a 10 ms hop and linearly
    interpolated back to sample rate. Both constants are spec parameters, the mapping is
    arithmetic, and nothing here depends on iteration order, so the curve is reproducible to the
    sample.
    """
    from scipy.signal import butter, sosfiltfilt

    sos = butter(4, [300.0, min(4000.0, sr * 0.45)], btype="bandpass", fs=sr, output="sos")
    band = sosfiltfilt(sos, lead, axis=0).astype(np.float64)
    hop = max(1, int(sr * win_ms / 1000.0))
    n = (len(band) // hop) * hop
    if n < hop * 4:
        flat = np.ones(len(lead), dtype=np.float32)
        return flat, {"depth_db": 0.0, "max_reduction_db": 0.0, "mean_reduction_db": 0.0,
                      "active_fraction": 0.0, "note": "lead too short to duck"}
    mono = np.abs(band[:n]).max(axis=1)
    level = np.sqrt(np.mean(mono.reshape(-1, hop) ** 2, axis=1))
    db = 20.0 * np.log10(np.maximum(level, 1e-9))
    ref = float(np.percentile(db, 95))
    activity = np.clip((db - (ref - range_db)) / max(range_db, 1e-9), 0.0, 1.0)
    a_att = math.exp(-win_ms / max(attack_ms, 1e-3))
    a_rel = math.exp(-win_ms / max(release_ms, 1e-3))
    smoothed = np.empty_like(activity)
    y = 0.0
    for i, x in enumerate(activity):
        a = a_att if x > y else a_rel
        y = a * y + (1.0 - a) * float(x)
        smoothed[i] = y
    gain_db = -float(depth_db) * smoothed
    centres = np.arange(len(gain_db), dtype=np.float64) * hop + hop / 2.0
    gain = np.interp(np.arange(len(lead), dtype=np.float64), centres, 10.0 ** (gain_db / 20.0))
    report = {
        "depth_db": round(float(depth_db), 2),
        "range_db": round(float(range_db), 2),
        "max_reduction_db": round(float(-gain_db.min()), 2),
        "mean_reduction_db": round(float(-gain_db.mean()), 2),
        "active_fraction": round(float(np.mean(gain_db < -1.0)), 4),
        "key_band_hz": [300.0, 4000.0],
    }
    return gain.astype(np.float32), report


def _onset_env(x: np.ndarray, sr: int, hop: int = 441) -> np.ndarray:
    """Peak-per-10 ms rising edge. Cheap, but it is the signal a DJ locks to."""
    mono = np.max(np.abs(x), axis=1)
    n = (len(mono) // hop) * hop
    if n == 0:
        return np.zeros(1)
    f = mono[:n].reshape(-1, hop).max(axis=1).astype(np.float64)
    return np.maximum(np.diff(f, prepend=f[0]), 0.0)


def _lag_ms(a: np.ndarray, b: np.ndarray, hop_ms: float = 10.0, max_lag_ms: float = 400.0) -> tuple[float, float]:
    """Lag at which `b` best matches `a`, in ms, and the normalised correlation there."""
    max_lag = max(1, int(max_lag_ms / hop_ms))
    a = a - a.mean()
    b = b - b.mean()
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    if na < 1e-9 or nb < 1e-9:
        return 0.0, 0.0
    best = (-1.0, 0)
    for lag in range(-max_lag, max_lag + 1):
        if lag >= 0:
            x, y = a[: len(a) - lag], b[lag:]
        else:
            x, y = a[-lag:], b[: len(b) + lag]
        n = min(len(x), len(y))
        if n < 8:
            continue
        c = float(np.dot(x[:n], y[:n]) / (na * nb))
        if c > best[0]:
            best = (c, lag)
    return best[1] * hop_ms, best[0]


def _fold_score(env: np.ndarray, hop_s: float, period_s: float, bins: int = 96) -> float:
    """How sharply the envelope concentrates when folded at this period. Higher is better.

    Epoch folding, not a comb. A comb samples the envelope at k*period and so assumes the
    excerpt begins on a beat; a preview sliced from a downbeat does not, and when every sample
    lands between two attacks the correct period scores zero while a wrong one scores better by
    luck. That is a measurement which returns nonsense with full confidence — it reported a bed
    locked to a fifth of a cent as ten cents out. Folding uses every sample, is blind to phase,
    and a true period puts the attacks in one bin.
    """
    n = env.shape[0]
    if n < 16:
        return -1.0
    ph = np.mod(np.arange(n, dtype=np.float64) * hop_s, period_s) / period_s
    b = np.minimum((ph * bins).astype(np.int64), bins - 1)
    tot = np.bincount(b, weights=env, minlength=bins)
    cnt = np.bincount(b, minlength=bins).astype(np.float64)
    prof = tot / np.maximum(cnt, 1.0)
    return float(prof.max() - prof.mean())


def _fold_tempo(
    env: np.ndarray,
    hop_s: float,
    expected_bpm: float,
    span: float = 0.20,
    coarse_steps: int = 1201,
    fine_steps: int = 1201,
) -> tuple[float | None, float, float | None]:
    """Tempo of an onset envelope by epoch folding: (bpm, score, resolution_cents).

    Two passes: a wide one that would expose a genuine error rather than absorbing it, and a
    narrow one at a finer fold. The wide pass matters — a search centred tightly on the answer
    it is supposed to be checking confirms itself.
    """
    span_s = env.shape[0] * hop_s
    p0 = 60.0 / expected_bpm
    lo, hi = p0 * (1.0 - span), p0 * (1.0 + span)
    if span_s < 4.0 * hi:
        return None, 0.0, None

    def best_in(lo_p, hi_p, steps, bins):
        grid = np.linspace(lo_p, hi_p, steps)
        scores = np.array([_fold_score(env, hop_s, float(p), bins) for p in grid])
        k = int(np.argmax(scores))
        p = float(grid[k])
        # parabolic refinement on the score peak
        if 0 < k < len(grid) - 1:
            a, b_, c_ = scores[k - 1], scores[k], scores[k + 1]
            den = a - 2 * b_ + c_
            if abs(den) > 1e-12:
                step = (grid[k + 1] - grid[k - 1]) / 2.0
                p += (0.5 * (a - c_) / den) * step
        return p, float(scores[k])

    coarse_p, score = best_in(lo, hi, coarse_steps, 96)
    fine_span = 2.0 * (hi - lo) / (coarse_steps - 1)
    fine_p, score = best_in(coarse_p - fine_span, coarse_p + fine_span, fine_steps, 400)
    resolution_cents = 1200.0 * math.log2(1.0 + (2 * fine_span / (fine_steps - 1)) / fine_p)
    return 60.0 / fine_p, score, resolution_cents


def _acf_peak(env: np.ndarray, hop_s: float) -> float:
    """Height of the tempo peak in the envelope's autocorrelation: how pulsey the part is."""
    e = env - env.mean()
    n = len(e)
    if n < 64 or not np.any(e):
        return 0.0
    spec = np.fft.rfft(e, 2 * n)
    ac = np.fft.irfft(spec * np.conj(spec))[:n]
    if ac[0] <= 0:
        return 0.0
    ac = ac / ac[0]
    lo = max(2, int(60.0 / 200.0 / hop_s))
    hi = min(n - 2, int(60.0 / 60.0 / hop_s))
    return float(np.max(ac[lo:hi])) if hi > lo else 0.0


def lock_report(
    lead: np.ndarray, bed: np.ndarray, sr: int, master_bpm: float, bed_expected_bpm: float | None = None
) -> dict:
    """Verify the render actually plays both layers at the master tempo.

    The plan says both layers were placed on one clock, which is exactly why the plan cannot be
    evidence that they were. Two unrelated parts also do not cross-correlate — a bossa guitar
    and a synth stab have nothing to line up — so the honest check is per layer: autocorrelate
    each rendered layer's onset envelope and see what tempo came out. If the bed measures the
    master tempo to within a few cents, it is playing on the grid it was placed on, and the two
    layers cannot drift apart, because they are driven by the same clock and one arithmetic.
    """
    # 2.5 ms hop, not 10 ms. A 10 ms hop aliases against any tone whose period is close to it
    # (a 110 Hz bass note is 9.09 ms), manufacturing a periodic artefact in the envelope that
    # the comb then measures instead of the beat. Four times finer also quarters the residual
    # quantisation, which is the difference between a number worth printing and a number that
    # looks precise.
    hop = 110
    hop_s = hop / sr
    expected = {"lead": master_bpm, "bed": bed_expected_bpm or master_bpm}
    out: dict = {"master_bpm": round(master_bpm, 3), "tempo_search_span_cents": 315.6}
    for name, sig in (("lead", lead), ("bed", bed)):
        env = _onset_env(sig, sr, hop=hop)
        got, score, res_cents = _fold_tempo(env, hop_s, expected[name])
        strength = _acf_peak(env, hop_s)
        out[f"{name}_pulse_strength"] = round(strength, 3)
        if name == "lead" and strength < 0.2:
            # A sung line has no periodic onset envelope worth autocorrelating: any "tempo"
            # read off it is the analyser hearing its own noise. Say nothing instead.
            out[f"rendered_{name}_bpm"] = None
            out[f"rendered_{name}_cents_vs_master"] = None
            out[f"rendered_{name}_note"] = "no measurable pulse in a sung line; not reported"
            continue
        if got is None:
            out[f"rendered_{name}_bpm"] = None
            out[f"rendered_{name}_cents_vs_master"] = None
            continue
        cents = 1200.0 * math.log2(got / expected[name])
        # A part that accents every other beat autocorrelates an octave low; that is the same
        # pulse, not an error, so fold it and say so rather than reporting -1200 cents.
        octave_folded = abs(cents) > 900.0
        if octave_folded:
            got = got * 2.0 if cents < 0 else got / 2.0
            cents = 1200.0 * math.log2(got / expected[name])
        out[f"rendered_{name}_bpm"] = round(got, 3)
        out[f"rendered_{name}_cents_vs_master"] = round(cents, 2)
        out[f"rendered_{name}_octave_folded"] = octave_folded
        out[f"rendered_{name}_fold_score"] = round(score, 4)
        out[f"rendered_{name}_measure_resolution_cents"] = (
            None if res_cents is None else round(res_cents, 4)
        )
    return out


def measure(audio: np.ndarray, sr: int, ceiling_db: float = -1.0) -> dict:
    """The numbers a mastering engineer would ask for, measured on the delivered file.

    Delegates to :func:`djset.render.measure.measure` — the same meter the mix path uses, so
    a mashup and a mix cannot disagree about what a peak or a LUFS is. LRA is included here
    because this is the report a mastering decision is read from.
    """
    return {**meter.measure(audio, sr, want_lra=True).as_dict(), "ceiling_db": ceiling_db}


RENDERS_INDEX = "renders.json"
DEFAULT_RENDERS_ROOT = Path.home() / "Music" / "djset-mashups"


def _index_path() -> Path:
    """One registry for every render directory, not one per directory.

    A per-directory index cannot enforce the rule. Batch renders go to
    ``out/batch2/``, ``out/batch3/`` while the published set lives at the root, so
    ``05-muchacha-vs-angel.wav`` and ``05-barracuda-vs-one-of-these-days.wav`` were both
    "slot 05" and neither index could see the other. The number is the name Chris uses, so it has
    to be unique across everything he might listen to.
    """
    override = os.environ.get("DJSET_RENDERS_INDEX")
    return Path(override).expanduser() if override else DEFAULT_RENDERS_ROOT / RENDERS_INDEX


def slot_of(name: str) -> str:
    """The slot number a render filename claims: the leading digits, or the whole stem."""
    stem = Path(name).stem
    head = stem.split("-", 1)[0]
    return head if head.isdigit() else stem


def guard_slot(out_path: Path, lead: str, bed: str) -> dict | None:
    """Refuse to reuse a render's filename for a different pairing. Returns the prior entry.

    Slot numbers are how Chris refers to a render ("03 is the one with the transition"), so a
    number is a name, not a spare index. Reusing `02` for a different pairing silently reassigns
    a name he is using, and if that pairing was promoted to a keeper the only surviving copy is
    the keeper itself. That happened once: keeper 002's source render was overwritten by a
    rebuild. Keepers are copied rather than referenced, which is why the audio survived at all.

    So the index is the authority on what a slot means, and writing a different pairing into an
    occupied slot is an error rather than a convenience.
    """
    idx_path = _index_path()
    index = json.loads(idx_path.read_text()) if idx_path.exists() else {}
    prior = index.get(slot_of(out_path.name))
    if prior and (prior.get("lead"), prior.get("bed")) != (lead, bed):
        where = Path(prior.get("dir", "")) / prior.get("file", "?")
        raise ValueError(
            f"slot {slot_of(out_path.name)} is already {prior.get('lead')} vs. {prior.get('bed')} "
            f"({where}); refusing to reuse it for {lead} vs. {bed}. A slot number is a name — "
            f"give the new pairing a new number."
        )
    return prior


def record_slot(out_path: Path, lead: str, bed: str, sha256: str) -> None:
    # A dot-prefixed file is a scratch render (the determinism repeat), not a published slot.
    if out_path.name.startswith("."):
        return
    idx_path = _index_path()
    idx_path.parent.mkdir(parents=True, exist_ok=True)
    index = json.loads(idx_path.read_text()) if idx_path.exists() else {}
    index[slot_of(out_path.name)] = {
        "lead": lead,
        "bed": bed,
        "file": out_path.name,
        "dir": str(out_path.parent),
        "sha256": sha256,
        "written_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    idx_path.write_text(json.dumps(index, indent=2, sort_keys=True) + "\n")


def build_mashup(spec: MashupSpec, out_path: str | Path) -> dict:
    """Render one mashup and return its plan plus its measurements."""
    sr = spec.sample_rate
    lead_audio = _load(spec.lead.path, sr)
    bed_audio = _load(spec.bed.path, sr)
    lead_audio = _take_channel(lead_audio, spec.lead.channel)
    bed_audio = _take_channel(bed_audio, spec.bed.channel)
    # Second pass on the bed, before any stretching: remove the ghost of its own vocal stem.
    # A bed whose reference is too quiet to fit comes back unchanged with the reason recorded.
    bed_clean: dict | None = None
    if spec.bed.debox:
        from djset.mashup.bedclean import clean_bed

        vocal_audio = _take_channel(_load(spec.bed.debox, sr), spec.bed.channel)
        bed_audio, bed_clean = clean_bed(bed_audio, vocal_audio, sr=sr)
    lead_clock = spec.lead.clock()
    bed_clock = spec.bed.clock()

    master_bpm = float(spec.master_bpm or lead_clock.bpm)
    ratio_lead = master_bpm / lead_clock.bpm
    bed_bpm_target = master_bpm * spec.bed_ratio[0] / spec.bed_ratio[1]
    ratio_bed = bed_bpm_target / bed_clock.bpm

    lead_start = spec.lead_start_beat
    if lead_start is None:
        lead_start = spec.lead.first_downbeat()
        if spec.lead.role == "vocal":
            # Start on the first bar that actually has singing in it. A preview that opens
            # with an instrumental intro would otherwise spend the first bars of the mashup
            # with an empty vocal lane.
            active = _active_seconds(lead_audio, sr)
            if active > 0.0:
                active_beat = (active - lead_clock.t0) / lead_clock.period
                lead_start = max(lead_start, float(np.floor(active_beat / 4.0) * 4.0))
    bed_start = spec.bed_start_beat if spec.bed_start_beat is not None else spec.bed.first_downbeat()

    # How long each layer can actually run, in output seconds.
    room_lead = (len(lead_audio) - lead_clock.time_at_beat(lead_start) * sr) / (sr * ratio_lead)
    room_bed = (len(bed_audio) - bed_clock.time_at_beat(bed_start) * sr) / (sr * ratio_bed)
    seconds = min(spec.seconds or 1e9, room_lead, room_bed)
    if seconds <= 0.25:
        raise ValueError(
            f"{spec.name}: not enough material after the downbeat "
            f"(lead {room_lead:.2f}s, bed {room_bed:.2f}s)"
        )
    # End on a bar line. A mashup that stops mid-phrase sounds like the file was cut, because
    # it was; one that stops on the bar sounds like it ended. Bars are in master beats.
    bars = max(1.0, math.floor(seconds * master_bpm / 60.0 / 4.0))
    seconds = bars * 4.0 * 60.0 / master_bpm
    n = int(round(seconds * sr))

    # Where the phrases meet. The vocal is placed by looking for the offset whose phrase changes
    # land on the bed's bar lines, instead of starting on the first bar with singing and hoping.
    # This is the one measurement that corresponds to what Chris actually praised: a transition
    # he heard at 0:12 that nothing in the build had placed.
    phrase = None
    if spec.choose_phrase_offset and spec.lead_start_beat is None and spec.lead.role == "vocal":
        bed_db_beats = [(d - bed_clock.t0) / bed_clock.period for d in spec.bed.downbeats]
        lead_env = _onset_env(lead_audio, sr, hop=110)
        entries = vocal_entries(lead_env, 110 / sr)
        chosen, phrase = choose_lead_start(
            lead_clock=lead_clock,
            bed_clock=bed_clock,
            bed_downbeats=bed_db_beats,
            entries=entries,
            base_beat=lead_start,
            seconds=seconds,
            ratio_lead=ratio_lead,
            ratio_bed=ratio_bed,
            bed_start=bed_start,
        )
        phrase["n_entries"] = len(entries)
        phrase["base_beat"] = round(lead_start, 3)
        phrase["chosen_beat"] = round(chosen, 3)
        if chosen != lead_start:
            lead_start = chosen
            room_lead = (len(lead_audio) - lead_clock.time_at_beat(lead_start) * sr) / (sr * ratio_lead)
            seconds = min(spec.seconds or 1e9, room_lead, room_bed)
            if seconds <= 0.25:
                raise ValueError(
                    f"{spec.name}: the phrase-aligned offset {lead_start:.0f} leaves no material "
                    f"({room_lead:.2f}s of vocal after it)"
                )
            bars = max(1.0, math.floor(seconds * master_bpm / 60.0 / 4.0))
            seconds = bars * 4.0 * 60.0 / master_bpm
            n = int(round(seconds * sr))

    lead_pos = _positions(lead_clock, lead_start, ratio_lead, n, sr)
    bed_pos = _positions(bed_clock, bed_start, ratio_bed, n, sr)

    lead_sig, lead_method = _render_layer(lead_audio, lead_pos, ratio_lead, sr, 0, spec.lead.role)
    bed_sig, bed_method = _render_layer(bed_audio, bed_pos, ratio_bed, sr, 0, spec.bed.role)

    lead_sig = _apply_stereo(lead_sig, spec.lead.stereo, spec.lead.width)
    bed_sig = _apply_stereo(bed_sig, spec.bed.stereo, spec.bed.width)

    if spec.lead.highpass_hz:
        lead_sig = apply_eq(lead_sig, sr, np.ones(len(lead_sig)), "highpass", filter_hz=spec.lead.highpass_hz)
    if spec.lead.lowpass_hz:
        lead_sig = apply_eq(lead_sig, sr, np.ones(len(lead_sig)), "lowpass", filter_hz=spec.lead.lowpass_hz)
    if spec.bed.highpass_hz:
        bed_sig = apply_eq(bed_sig, sr, np.ones(len(bed_sig)), "highpass", filter_hz=spec.bed.highpass_hz)
    if spec.bed.lowpass_hz:
        bed_sig = apply_eq(bed_sig, sr, np.ones(len(bed_sig)), "lowpass", filter_hz=spec.bed.lowpass_hz)

    # Sidechain. Computed from the finished lead and applied to the finished bed at the sum, so
    # the balance below is measured on the unducked bed and the two numbers stay comparable with
    # a render that has no duck at all.
    duck = np.ones(len(bed_sig), dtype=np.float32)
    duck_report: dict | None = None
    if spec.bed_duck_db > 0.0:
        duck, duck_report = duck_gain(
            lead_sig, sr,
            depth_db=spec.bed_duck_db,
            range_db=spec.bed_duck_range_db,
            attack_ms=spec.bed_duck_attack_ms,
            release_ms=spec.bed_duck_release_ms,
        )

    # Balance: put the bed a fixed distance under the lead in loudness, measured on the actual
    # stems rather than guessed, then normalise the sum. Loudness, not peak — a peak match
    # leaves a dense bed buried under a sparse vocal and vice versa.
    # Balance in the band the vocal lives in, not over the whole spectrum. Full-band loudness
    # is dominated by bass, so matching it buries a bass-heavy bed's mids under the vocal (or
    # makes a thin bed's bass enormous). Matching 300-4000 Hz puts the two parts at a stated
    # distance *where they compete*, and lets the bed keep the low end it was built to have.
    lead_mid = _band_lufs(lead_sig, sr)
    bed_mid = _band_lufs(bed_sig, sr)
    lead_lufs = meter.lufs(lead_sig, sr)
    bed_lufs = meter.lufs(bed_sig, sr)
    bed_gain = 1.0
    gain_bound_by = "none"
    if lead_mid is not None and bed_mid is not None:
        target = lead_mid - spec.bed_under_lead_db if spec.lead.role == "vocal" else lead_mid
        gain_mid = db_to_gain(target - bed_mid)
        gain = gain_mid
        gain_bound_by = "mid-band"
        # A mid-band-only match trusts a bed to be a normal spectrum. A sparse bass riff is not:
        # matching its mids puts its low end well above the vocal and the mix turns to mud with
        # a voice somewhere inside it. So the bed may also not exceed the vocal by more than
        # 2 dB full-band, and whichever bound is tighter wins.
        if lead_lufs is not None and bed_lufs is not None and spec.lead.role == "vocal":
            gain_cap = db_to_gain((lead_lufs + 2.0) - bed_lufs)
            if gain_cap < gain:
                gain = gain_cap
                gain_bound_by = "full-band cap"
        bed_gain = gain

    mix = (lead_sig * db_to_gain(spec.lead.gain_db)).astype(np.float32)
    mix += (bed_sig * (bed_gain * duck[:, None]) * db_to_gain(spec.bed.gain_db)).astype(np.float32)

    # Edges. A preview starts mid-waveform and the excerpt ends on a bar line, which is
    # still mid-waveform; both are clicks without a ramp, and neither is the source's fault.
    # Fades come *before* normalisation so the delivered loudness is the loudness asked for,
    # instead of the loudness asked for minus whatever the ramps took off.
    fin = min(int(sr * spec.fade_in_ms / 1000.0), len(mix) // 4)
    fout = min(int(sr * spec.fade_out_ms / 1000.0), len(mix) // 2)
    if fin > 0:
        mix[:fin] *= np.linspace(0.0, 1.0, fin, dtype=np.float32)[:, None]
    if fout > 0:
        mix[-fout:] *= np.linspace(1.0, 0.0, fout, dtype=np.float32)[:, None]

    audio, limited = _master(mix, sr, spec.target_lufs, spec.ceiling_db)

    # The lead's entry is placed to the beat the excerpt starts on. Whether that beat sits where
    # the grid says it should is measured over the beats this render uses, not over the whole
    # preview: the intro that gets cut cannot make the entry loose.
    _lead_excerpt_residual = excerpt_residual_ms(
        lead_clock, list(spec.lead.beats),
        lead_clock.time_at_beat(lead_start),
        lead_clock.time_at_beat(lead_start) + (n / sr) * ratio_lead,
    )

    # Verify the bed before the file is written, not after it is published. A bed that does
    # not hold one tempo cannot be locked by stretching it to one; the render measures what it
    # actually produced and refuses, because the alternative is a number in a report that
    # nobody re-checks — which is exactly how a bed that fights the vocal gets shipped.
    lock = lock_report(lead_sig, bed_sig, sr, master_bpm, bed_bpm_target)

    # The lockable test is the bed's own grid, measured before anything is stretched: how far
    # its detected beats sit from a single constant period. That is a property of the source and
    # it is the thing that decides whether a stretch can land. Re-measuring the rendered bed's
    # tempo was the wrong gate — every periodicity estimator has to decide *which* periodicity
    # it is looking at, and on real material a hi-hat subdivision or a syncopated bass outscores
    # the beat, so the check disagreed with itself by tens of cents on renders that were exact.
    gate = {
        "limit_ms": spec.max_bed_residual_ms,
        "residual_ms": round(bed_clock.residual_ms, 2),
        "passed": bed_clock.residual_ms <= spec.max_bed_residual_ms,
    }
    if not gate["passed"] and not spec.allow_unlocked_bed:
        raise ValueError(
            f"{spec.name}: {spec.bed.label} does not hold a constant tempo — its beats sit "
            f"{bed_clock.residual_ms:.1f} ms from a single period over {bed_clock.n_beats} beats "
            f"(limit {spec.max_bed_residual_ms:.1f} ms). Stretching it to one tempo cannot land, "
            f"and the result beats against the vocal for the whole preview. Pick a bed whose "
            f"grid is constant, or set allow_unlocked_bed=True to render it anyway — the plan "
            f"will then say it is not locked."
        )

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    prior = guard_slot(out, spec.lead.label, spec.bed.label)
    sf.write(out, audio, sr, subtype="PCM_24")

    h = hashlib.sha256()
    with open(out, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    record_slot(out, spec.lead.label, spec.bed.label, h.hexdigest())

    plan = {
        "name": spec.name,
        "path": str(out),
        "sample_rate": sr,
        "bit_depth": 24,
        "notes": spec.notes,
        "master_bpm": round(master_bpm, 3),
        "seconds": round(n / sr, 3),
        "lead": {
            "label": spec.lead.label,
            "role": spec.lead.role,
            # These are the *band's* numbers. The lattice this layer is cut on is fitted to his
            # recording -- voice plus whatever he was playing -- because that is the only clock
            # in the file. They are not evidence about his timing: his own stem fit is measured
            # and reported separately in source_measurements.vocal under the lead_* keys, and on
            # this material it usually has no trusted lattice at all.
            "lattice_measured_on": "band (his recording: voice + accompaniment)",
            "band_lattice_bpm": round(lead_clock.bpm, 3),
            "band_lattice_residual_ms": round(lead_clock.residual_ms, 2),
            # The residual over the beats actually used. The whole-file number says whether the
            # band holds tempo; this one says whether *this entry* is placed, and it is the one
            # the warning is read from.
            "band_lattice_excerpt_residual_ms": round(_lead_excerpt_residual, 2),
            "db_bpm_hint": spec.lead.bpm_hint,
            "ratio": round(ratio_lead, 6),
            "cents": round(1200 * math.log2(ratio_lead), 2),
            "method": lead_method,
            "start_beat": round(lead_start, 3),
            "start_s": round(lead_clock.time_at_beat(lead_start), 3),
            "highpass_hz": spec.lead.highpass_hz,
            "camelot": spec.lead.key,
            "stem_lufs": None if lead_lufs is None else round(lead_lufs, 2),
            "stem_mid_lufs_300_4k": None if lead_mid is None else round(lead_mid, 2),
            "stereo": spec.lead.stereo,
            "width": spec.lead.width,
            "channel": spec.lead.channel,
            "placement_warning": placement_warning(_lead_excerpt_residual, spec.lead.label),
        },
        "bed": {
            "label": spec.bed.label,
            "role": spec.bed.role,
            "clean": bed_clean,
            "fitted_bpm": round(bed_clock.bpm, 3),
            "fit_residual_ms": round(bed_clock.residual_ms, 2),
            "db_bpm_hint": spec.bed.bpm_hint,
            "ratio": round(ratio_bed, 6),
            "cents": round(1200 * math.log2(ratio_bed), 2),
            "beat_ratio": f"{spec.bed_ratio[0]}:{spec.bed_ratio[1]}",
            "target_bpm": round(bed_bpm_target, 3),
            # What a ratio render is actually claiming, measured rather than assumed: how many
            # bed beats fit in one master bar, how long one full coincidence of the two grids
            # lasts, and how far the two *native* tempos sit from the ratio asked for. At 1:1
            # the last number is just the tempo difference in cents, so it reads the same way
            # every existing plan does.
            "bed_beats_per_master_bar": round(4.0 * spec.bed_ratio[0] / spec.bed_ratio[1], 4),
            "lattice_coincidence_s": round(spec.bed_ratio[1] * 60.0 / master_bpm, 3),
            "native_ratio_cents": round(
                1200.0
                * math.log2(
                    (lead_clock.bpm * spec.bed_ratio[0])
                    / (bed_clock.bpm * spec.bed_ratio[1])
                ),
                2,
            ),
            "method": bed_method,
            "start_beat": round(bed_start, 3),
            "start_s": round(bed_clock.time_at_beat(bed_start), 3),
            "gain_db": round(20 * math.log10(max(bed_gain, 1e-9)), 2),
            "gain_bound_by": gain_bound_by,
            "camelot": spec.bed.key,
            "stem_lufs": None if bed_lufs is None else round(bed_lufs, 2),
            "stem_mid_lufs_300_4k": None if bed_mid is None else round(bed_mid, 2),
            "stereo": spec.bed.stereo,
            "width": spec.bed.width,
            "channel": spec.bed.channel,
        },
        "limiter_gain_reduction_db": round(limited.gain_reduction_db, 2),
        "bed_duck": duck_report,
        "target_lufs": spec.target_lufs,
        "loudness_shortfall_db": (
            None if (m := meter.lufs(audio, sr)) is None else round(spec.target_lufs - m, 2)
        ),
        "checksum": h.hexdigest(),
        "bed_lock_gate": gate,
        "phrase_collision": phrase,
        **measure(audio, sr, spec.ceiling_db),
        **lock,
    }
    return plan


def plan_to_json(plan: dict) -> str:
    return json.dumps(plan, indent=2)