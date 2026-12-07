"""The beat-locked timeline.

Everything in a mix is positioned in **mix beats**, never in seconds. Seconds are derived,
once, by integrating the tempo map. That single decision is what keeps two overlapping
tracks locked to the sample instead of drifting apart over a 6-minute mix.

Two facts make this exact rather than approximate:

1. When two tracks are beatmatched, one mix beat consumes exactly one source beat. So a
   track's position *in its own beats* is linear in mix beats: `src_beat = in_beat + (b - start)`.
   Tempo ramps change *when* those beats happen in wall-clock time, never how many there are.
   That means a tempo ramp cannot accumulate beat drift, by construction.

2. Seconds per mix beat is `60 / bpm(b)`. With bpm piecewise **linear** in b, that is
   `60 / (T0 + k*u)`, whose integral is a logarithm — closed form, no numerical stepping,
   no rounding accumulation over 20 minutes of audio.

The inverse (seconds -> beats) is the same expression solved for u. No search, no table.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

_EPS = 1e-9

SHAPES = ("linear", "s_curve")


@dataclass(frozen=True, slots=True)
class TempoSegment:
    """BPM ramps from `bpm0` at `b0` to `bpm1` at `b1`, in mix beats.

    `shape` decides how it gets there. `linear` is the closed form everything else is built
    on. `s_curve` holds the tempo steady at both ends and moves it in the middle: a linear
    tempo change starts and stops abruptly, which is audible as a mechanical lurch on a long
    ramp, while an S-curve has no corner at either end. It costs a lookup table, because the
    integral of 60/bpm against a smoothstep has no elementary closed form.
    """

    b0: float
    b1: float
    bpm0: float
    bpm1: float
    shape: str = "linear"

    def __post_init__(self) -> None:
        if self.b1 < self.b0:
            raise ValueError(f"segment b1={self.b1} < b0={self.b0}")
        if self.bpm0 <= 0 or self.bpm1 <= 0:
            raise ValueError("bpm must be positive")
        if self.shape not in SHAPES:
            raise ValueError(f"shape must be one of {SHAPES}, got {self.shape!r}")

    @property
    def length(self) -> float:
        return self.b1 - self.b0

    @property
    def slope(self) -> float:
        """BPM change per mix beat."""
        if self.length <= _EPS:
            return 0.0
        return (self.bpm1 - self.bpm0) / self.length

    def bpm_at(self, b: float) -> float:
        if self.shape == "linear":
            return self.bpm0 + self.slope * (b - self.b0)
        return self.bpm0 + (self.bpm1 - self.bpm0) * _smoothstep(self._tau(b))

    def _tau(self, b: float) -> float:
        if self.length <= _EPS:
            return 1.0
        return min(1.0, max(0.0, (b - self.b0) / self.length))

    def _cumulative(self) -> tuple[np.ndarray, np.ndarray]:
        """Beats and the seconds elapsed at each of them, on a dense grid.

        Trapezoid over 2048 intervals on a smooth integrand: the error is far below a
        microsecond across a transition, which is below a sample at any sample rate.
        """
        return _smoothstep_table(self.length, self.bpm0, self.bpm1)

    def seconds_of(self) -> float:
        """∫ 60/bpm db over this segment."""
        if self.shape == "s_curve":
            return float(self._cumulative()[1][-1])
        k = self.slope
        if abs(k) < 1e-12:
            return 60.0 * self.length / self.bpm0
        # ∫ 60/(T0 + k u) du = (60/k) * ln((T0 + k L) / T0)
        return (60.0 / k) * math.log(self.bpm1 / self.bpm0)

    def beats_for_seconds(self, dt: float) -> float:
        """Inverse of seconds_of(): how many mix beats elapse in `dt` seconds."""
        if self.shape == "s_curve":
            u, cum = self._cumulative()
            return float(np.interp(dt, cum, u))  # type: ignore[arg-type]
        k = self.slope
        if abs(k) < 1e-12:
            return dt * self.bpm0 / 60.0
        # dt = (60/k) ln((T0 + k u)/T0)  =>  u = T0/k * (exp(dt*k/60) - 1)
        return (self.bpm0 / k) * math.expm1(dt * k / 60.0)

    def seconds_to(self, b: float) -> float:
        """Seconds from this segment's start to mix beat `b`."""
        b = min(max(b, self.b0), self.b1)
        if self.shape == "s_curve":
            u, cum = self._cumulative()
            return float(np.interp(b - self.b0, u, cum))
        return TempoSegment(self.b0, b, self.bpm0, self.bpm0 + self.slope * (b - self.b0)).seconds_of()

    def beats_at_offsets(self, dt: np.ndarray) -> np.ndarray:
        """Vectorised inverse, for the renderer's hot loop."""
        if self.shape == "s_curve":
            u, cum = self._cumulative()
            return np.interp(dt, cum, u)
        k = self.slope
        if abs(k) < 1e-12:
            return dt * self.bpm0 / 60.0
        return (self.bpm0 / k) * np.expm1(dt * k / 60.0)


def _smoothstep(tau: np.ndarray | float):
    """3t^2 - 2t^3: zero slope at both ends, so the tempo change has no corner."""
    return tau * tau * (3.0 - 2.0 * tau)


@lru_cache(maxsize=256)
def _smoothstep_table(length: float, bpm0: float, bpm1: float) -> tuple[np.ndarray, np.ndarray]:
    """(beats, elapsed seconds) for one S-curve segment, built once and shared.

    `TempoSegment` is frozen, so the table cannot live on the instance; caching the pure
    function keeps the type immutable and still builds it only once per distinct ramp.
    """
    n = 2049
    if length <= _EPS:
        u = np.zeros(1)
        return u, np.zeros(1)
    u = np.linspace(0.0, length, n)
    bpm = bpm0 + (bpm1 - bpm0) * _smoothstep(u / length)
    integrand = 60.0 / bpm
    cum = np.concatenate(
        [[0.0], np.cumsum((integrand[1:] + integrand[:-1]) * 0.5 * np.diff(u))]
    )
    u.setflags(write=False)
    cum.setflags(write=False)
    return u, cum


class TempoMap:
    """A contiguous tempo map over mix beats [0, total_beats]."""

    def __init__(self, segments: list[TempoSegment]):
        if not segments:
            raise ValueError("TempoMap needs at least one segment")
        for prev, nxt in zip(segments, segments[1:]):
            if abs(prev.b1 - nxt.b0) > 1e-6:
                raise ValueError(f"tempo map is not contiguous: {prev.b1} != {nxt.b0}")
        self.segments = segments
        # Cumulative seconds at each segment start, computed once from the closed form.
        self._starts: list[float] = []
        acc = 0.0
        for seg in segments:
            self._starts.append(acc)
            acc += seg.seconds_of()
        self.total_seconds = acc
        self.total_beats = segments[-1].b1

    @classmethod
    def constant(cls, bpm: float, total_beats: float) -> "TempoMap":
        return cls([TempoSegment(0.0, total_beats, bpm, bpm)])

    def _index(self, b: float) -> int:
        if b <= 0:
            return 0
        for i in range(len(self.segments) - 1, -1, -1):
            if b >= self.segments[i].b0:
                return i
        return 0

    def bpm_at(self, b: float) -> float:
        b = min(max(b, 0.0), self.total_beats)
        seg = self.segments[self._index(b)]
        return seg.bpm_at(min(max(b, seg.b0), seg.b1))

    def seconds_at(self, b: float) -> float:
        """Wall-clock seconds from the start of the mix to mix beat `b`."""
        if b <= 0:
            return 0.0
        if b >= self.total_beats:
            return self.total_seconds
        i = self._index(b)
        seg = self.segments[i]
        return self._starts[i] + seg.seconds_to(b)

    def beat_at(self, t: float) -> float:
        """Inverse of seconds_at(): mix beat at wall-clock second `t`."""
        if t <= 0:
            return 0.0
        if t >= self.total_seconds:
            return self.total_beats
        # segments are few (one per transition); a linear scan is cheaper than a search tree
        for i, seg in enumerate(self.segments):
            start = self._starts[i]
            dur = seg.seconds_of()
            if t <= start + dur or i == len(self.segments) - 1:
                return seg.b0 + seg.beats_for_seconds(t - start)
        return self.total_beats

    def speed_factor(self, b: float, source_bpm: float) -> float:
        """Playback rate for a track whose own tempo is `source_bpm`, at mix beat `b`.

        1.0 means the track is played at its native rate; >1 means it is sped up.
        """
        return self.bpm_at(b) / source_bpm


@dataclass(slots=True)
class BeatGrid:
    """A source track's own beat positions, in seconds.

    Built from the analyser's measured beats, so a track whose tempo drifts internally is
    still placed correctly: we interpolate the *measured* beats rather than assuming a
    constant BPM. When the analyser produced nothing usable we fall back to counting bars
    from the first downbeat, which is what a DJ does when the grid is missing.
    """

    beats: list[float]
    bpm: float
    first_downbeat_s: float = 0.0
    downbeats: list[float] = field(default_factory=list)

    @classmethod
    def from_attribute(cls, value: dict | None, bpm: float | None, duration_s: float | None) -> "BeatGrid":
        beats: list[float] = []
        downbeats: list[float] = []
        first = 0.0
        grid_bpm = bpm
        if isinstance(value, dict):
            raw = value.get("beats") or []
            if raw:
                beats = [float(x) for x in raw]
            downbeats = [float(x) for x in (value.get("downbeats") or [])]
            first = float(value.get("first_downbeat_s") or 0.0)
            grid_bpm = float(value.get("bpm") or bpm or 0.0) or bpm
        if not grid_bpm or grid_bpm <= 0:
            grid_bpm = 120.0
        if not beats:
            # No measured grid: synthesise one from the first downbeat so bar counting
            # still works. Never crash on a track the analyser could not grid.
            beats = _uniform_beats(first, grid_bpm, duration_s)
        return cls(beats=beats, bpm=float(grid_bpm), first_downbeat_s=first, downbeats=downbeats)

    @property
    def beat_period(self) -> float:
        return 60.0 / self.bpm

    def time_at_beat(self, beat: float) -> float:
        """Source seconds at fractional beat `beat` (0-based, from the first beat)."""
        if beat <= 0:
            if len(self.beats) >= 2:
                period = self.beats[1] - self.beats[0]
            else:
                period = self.beat_period
            return self.beats[0] + beat * period
        n = len(self.beats)
        if n == 0:
            return beat * self.beat_period
        i = int(math.floor(beat))
        if i + 1 < n:
            frac = beat - i
            return self.beats[i] + frac * (self.beats[i + 1] - self.beats[i])
        # Past the measured grid: extrapolate with the local (median) period, which is
        # what keeps a track with a long silent tail from accelerating.
        period = self._tail_period()
        last = n - 1
        return self.beats[last] + (beat - last) * period

    def beat_at_time(self, t: float) -> float:
        """Inverse of time_at_beat()."""
        beats = self.beats
        if not beats:
            return t / self.beat_period
        if t <= beats[0]:
            return (t - beats[0]) / (beats[1] - beats[0] if len(beats) > 1 else self.beat_period)
        for i in range(len(beats) - 1):
            if t < beats[i + 1]:
                span = beats[i + 1] - beats[i]
                return i + (t - beats[i]) / span if span > _EPS else float(i)
        return (len(beats) - 1) + (t - beats[-1]) / self._tail_period()

    def _tail_period(self) -> float:
        if len(self.beats) >= 2:
            deltas = [b - a for a, b in zip(self.beats, self.beats[1:]) if b - a > _EPS]
            if deltas:
                deltas.sort()
                return deltas[len(deltas) // 2]
        return self.beat_period

    @property
    def n_beats(self) -> float:
        if len(self.beats) >= 2:
            return (len(self.beats) - 1) + 1.0
        return 0.0


def _uniform_beats(first: float, bpm: float, duration_s: float | None) -> list[float]:
    if not duration_s or duration_s <= 0:
        return [first + i * 60.0 / bpm for i in range(4)]
    period = 60.0 / bpm
    n = int(duration_s / period) + 1
    return [first + i * period for i in range(max(n, 2))]


@dataclass(slots=True)
class Placement:
    """Where one track sits on the master grid."""

    index: int
    recording_id: str
    asset_id: str
    path: str
    bpm: float
    grid: BeatGrid
    start_beat: float
    n_beats: float
    in_beat: float = 0.0        # source beat the track enters at
    duration_s: float | None = None

    @property
    def end_beat(self) -> float:
        return self.start_beat + self.n_beats

    def source_beat_at(self, mix_beat: float) -> float:
        return self.in_beat + (mix_beat - self.start_beat)

    def source_time_at(self, mix_beat: float) -> float:
        return self.grid.time_at_beat(self.source_beat_at(mix_beat))

    def covers(self, mix_beat: float) -> bool:
        return self.start_beat - _EPS <= mix_beat <= self.end_beat + _EPS
