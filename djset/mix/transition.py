"""The transition: a stored object with curves, not a dict invented at render time.

The vocabulary is DJ.Studio's, because it is proven and because a mix is easier to reason
about when the parts are named the way DJs name them:

    Volume / Bass / Mid / High   each its own curve
    FX In / FX Out               effect slots
    curve   none | crossfade | fade_in | fade_out | swap | manual
    strength 25 | 50 | 75 | 100

plus the parts a DJ actually decides before any of that:

    mix-out region (outgoing), mix-in region (incoming)
    phrase alignment, tempo adjustment, harmonic relation,
    vocal overlap, energy delta, duration in bars

Bass swap defaults to the midpoint and is draggable, with an optional 1/2/4-beat gap where
both basses are out. That gap is real technique, not decoration: two basslines at once beat
against each other and turn the low end to mud, and on a big system the "hole" is what
makes the swap read as a move rather than a mush.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from djset.mix.dsp import Curve, curve_for, equal_power
from djset.mix.keylock import stretch_ratio_for_key

KINDS = ("cut", "crossfade", "beat_blend", "filter", "echo_out", "bass_swap", "volume_swap")
CURVES = ("none", "crossfade", "fade_in", "fade_out", "swap", "manual")
STRENGTHS = (25, 50, 75, 100)
FX_SLOTS = ("none", "echo", "reverb", "delay", "gate", "noise")

# Where the bass swap happens by default, as a fraction of the transition.
DEFAULT_SWAP_AT = 0.5


def _validate_strength(strength: int) -> int:
    if strength not in STRENGTHS:
        raise ValueError(f"strength must be one of {STRENGTHS}, got {strength!r}")
    return strength


def harmonic_relation(
    from_key: str | None, to_key: str | None, pitch_shift_cents: float = 0.0
) -> dict:
    """Describe the harmonic move between two Camelot codes.

    Returns the *nominal* relation and, when repitching, the pitch shift it introduces —
    because a repitch of +53 cents is not a harmonic relation of "same key", it is
    "same key, drifting sharp". Reporting only the nominal relation would hide the very
    thing that makes a mix sound wrong.
    """
    if not from_key or not to_key:
        return {"kind": "unknown", "wheel_steps": None, "mode_change": None, "score": 0.5,
                "pitch_shift_cents": round(pitch_shift_cents, 1), "label": "unknown"}

    from djset.camelot import wheel_distance

    a_num, a_letter = from_key[:-1], from_key[-1]
    b_num, b_letter = to_key[:-1], to_key[-1]
    steps = wheel_distance(from_key, to_key)
    mode_change = a_letter != b_letter

    if steps == 0 and not mode_change:
        kind, score, label = "same", 1.0, f"{from_key} stays {to_key}"
    elif steps == 0 and mode_change:
        kind, score, label = "relative", 0.9, f"{from_key} -> {to_key} (relative major/minor)"
    elif steps == 1 and not mode_change:
        kind, score, label = "adjacent", 0.85, f"{from_key} -> {to_key} (perfect fifth)"
    elif steps == 1 and mode_change:
        kind, score, label = "adjacent_mode", 0.7, f"{from_key} -> {to_key} (fifth, mode change)"
    elif steps == 2:
        kind, score, label = "two_steps", 0.55, f"{from_key} -> {to_key} (two wheel steps)"
    elif steps == 3:
        kind, score, label = "three_steps", 0.4, f"{from_key} -> {to_key} (three wheel steps)"
    elif steps == 7 or (int(b_num) + int(a_num)) % 12 == 0:
        kind, score, label = "energy_boost", 0.45, f"{from_key} -> {to_key} (energy boost)"
    else:
        kind, score, label = "distant", 0.15, f"{from_key} -> {to_key} (distant)"

    if abs(pitch_shift_cents) >= 25:
        label += f", repitched {pitch_shift_cents:+.0f} cents"
        score *= 0.9
    return {
        "kind": kind,
        "wheel_steps": steps,
        "mode_change": mode_change,
        "score": round(score, 3),
        "pitch_shift_cents": round(pitch_shift_cents, 1),
        "label": label,
    }


@dataclass(slots=True)
class Transition:
    """One transition, with everything needed to re-render it identically."""

    from_index: int
    to_index: int
    duration_bars: float
    kind: str = "crossfade"

    # the DJ.Studio five-part tuple
    curve: str = "crossfade"
    strength: int = 100
    volume_curve: Curve | None = None
    bass_curve: Curve | None = None
    mid_curve: Curve | None = None
    high_curve: Curve | None = None
    fx_in: str = "none"
    fx_out: str = "none"

    # the parts a DJ decides
    bass_swap_at: float = DEFAULT_SWAP_AT
    bass_gap_beats: int = 0
    phrase_bars: int = 0
    tempo_ratio: float = 1.0
    tempo_from: float | None = None
    tempo_to: float | None = None
    harmonic: dict = field(default_factory=dict)
    vocal_overlap: bool = False
    energy_delta: float = 0.0

    # source regions, in the outgoing/incoming tracks' own beats
    out_beat: float | None = None
    in_beat: float | None = None
    filter_sweep: bool = False

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}, got {self.kind!r}")
        if self.curve not in CURVES:
            raise ValueError(f"curve must be one of {CURVES}, got {self.curve!r}")
        _validate_strength(self.strength)
        if self.bass_gap_beats not in (0, 1, 2, 4):
            raise ValueError("bass_gap_beats must be 0, 1, 2 or 4")
        if not 0.0 <= self.bass_swap_at <= 1.0:
            raise ValueError("bass_swap_at must be within [0, 1]")
        # A cut has no overlap, so zero is the correct duration for it. Every other kind
        # blends two records and needs a span to do it in.
        if self.duration_bars < 0:
            raise ValueError("duration_bars cannot be negative")
        if self.duration_bars == 0 and self.kind != "cut":
            raise ValueError(f"{self.kind!r} needs a positive duration_bars; only 'cut' is instant")

    # ------------------------------------------------------------------ curves
    def _bass(self, x: np.ndarray, side: str) -> np.ndarray:
        """Bass level through the transition, including the swap gap.

        Before the swap the outgoing keeps the low end and the incoming is filtered out;
        after it, the reverse. The gap (0/1/2/4 beats) is a short window at the swap point
        where *both* are out — which is what stops two basslines fighting.
        """
        s = self.bass_swap_at
        gap = 0.0
        if self.bass_gap_beats and self.duration_bars > 0:
            gap = (self.bass_gap_beats / 4.0) / self.duration_bars
        half = max(gap / 2.0, 1e-4)
        lo, hi = s - half, s + half
        if gap > 1e-6:
            # A gap is not a crossfade: the outgoing bass is *out* before the incoming comes
            # in, so for the gap window neither kick is playing. Ramping across the whole gap
            # (which an earlier version did) leaves both at 50% at the midpoint, which is the
            # exact double-bass collision the gap exists to prevent. The edges get a ~1 ms
            # ramp so the mute is not itself a click.
            eps = min(gap / 4.0, 0.01)
            if side == "out":
                pts = [(0.0, 1.0), (max(0.0, lo), 1.0), (max(0.0, lo) + eps, 0.0), (1.0, 0.0)]
            else:
                pts = [(0.0, 0.0), (min(1.0, hi) - eps, 0.0), (min(1.0, hi), 1.0), (1.0, 1.0)]
        elif side == "out":
            pts = [(0.0, 1.0), (max(0.0, lo), 1.0), (min(1.0, hi), 0.0), (1.0, 0.0)]
        else:
            pts = [(0.0, 0.0), (max(0.0, lo), 0.0), (min(1.0, hi), 1.0), (1.0, 1.0)]
        if gap <= 1e-6:
            # No gap: a short ramp either side of the swap instead of an instant exchange.
            r = 0.06
            pts = (
                [(0.0, 1.0), (max(0.0, s - r), 1.0), (min(1.0, s + r), 0.0), (1.0, 0.0)]
                if side == "out"
                else [(0.0, 0.0), (max(0.0, s - r), 0.0), (min(1.0, s + r), 1.0), (1.0, 1.0)]
            )
        return Curve(pts).at(x)

    def _mid(self, x: np.ndarray, side: str) -> np.ndarray:
        if self.mid_curve is not None:
            return self.mid_curve.at(x)
        if self.kind in ("filter", "bass_swap", "volume_swap"):
            # A small mid dip on the outgoing keeps the vocal from piling up on the incoming.
            return 1.0 - 0.25 * (1.0 - self._volume(x, side)) if side == "out" else np.ones_like(x)
        return np.ones_like(x)

    def _high(self, x: np.ndarray, side: str) -> np.ndarray:
        if self.high_curve is not None:
            return self.high_curve.at(x)
        if self.kind == "filter":
            return 1.0 - 0.5 * (1.0 - self._volume(x, side)) if side == "out" else np.ones_like(x)
        return np.ones_like(x)

    def _volume(self, x: np.ndarray, side: str) -> np.ndarray:
        stored = self.volume_curve
        if stored is not None:
            return stored.at(x)
        if self.kind == "cut":
            return curve_for("cut", side, self.strength).at(x)
        if self.kind == "filter":
            # A filter transition keeps both faders up: the low-pass does the work.
            return np.ones_like(x)
        return curve_for(self.curve if self.curve != "none" else "crossfade", side, self.strength).at(x)

    def filter_cutoff(self, x: np.ndarray, side: str, low_hz: float = 350.0, high_hz: float = 18000.0) -> np.ndarray | None:
        """Low-pass cutoff sweep, when the kind calls for one. None means no filter."""
        if not self.filter_sweep and self.kind != "filter":
            return None
        # Exponential sweep: musical, and it is how a filter knob actually behaves.
        if side == "out":
            t = np.clip(x, 0.0, 1.0)
            return high_hz * (low_hz / high_hz) ** t
        t = np.clip(x, 0.0, 1.0)
        return low_hz * (high_hz / low_hz) ** t

    def render_curves(self, n: int) -> dict[str, dict[str, np.ndarray | None]]:
        """Per-sample curves for both sides over the transition region."""
        # endpoint=True so the final sample sits exactly on the end of the curve. With
        # endpoint=False the last sample of a transition still carries ~1.6% of the outgoing
        # track, which is a -36 dB step when the placement ends.
        x = np.linspace(0.0, 1.0, max(n, 1), endpoint=True) if n > 0 else np.zeros(1)
        return {
            side: {
                "volume": self._volume(x, side),
                "bass": self._bass(x, side),
                "mid": self._mid(x, side),
                "high": self._high(x, side),
                "lowpass_hz": self.filter_cutoff(x, side),
            }
            for side in ("out", "in")
        }

    # ------------------------------------------------------------------ storage
    def to_params(self) -> dict:
        return {
            "curve": self.curve,
            "strength": self.strength,
            "fx_in": self.fx_in,
            "fx_out": self.fx_out,
            "volume_curve": self.volume_curve.to_json() if self.volume_curve else None,
            "bass_curve": self.bass_curve.to_json() if self.bass_curve else None,
            "mid_curve": self.mid_curve.to_json() if self.mid_curve else None,
            "high_curve": self.high_curve.to_json() if self.high_curve else None,
            "bass_swap_at": self.bass_swap_at,
            "bass_gap_beats": self.bass_gap_beats,
            "phrase_bars": self.phrase_bars,
            "tempo_ratio": self.tempo_ratio,
            "tempo_from": self.tempo_from,
            "tempo_to": self.tempo_to,
            "harmonic": self.harmonic,
            "vocal_overlap": self.vocal_overlap,
            "energy_delta": self.energy_delta,
            "out_beat": self.out_beat,
            "in_beat": self.in_beat,
            "filter_sweep": self.filter_sweep,
        }

    @classmethod
    def from_params(
        cls, from_index: int, to_index: int, duration_bars: float, kind: str, params: dict
    ) -> "Transition":
        p = dict(params or {})
        for key in ("volume_curve", "bass_curve", "mid_curve", "high_curve"):
            if p.get(key):
                p[key] = Curve.from_json(p[key])
        allowed = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        kwargs = {k: v for k, v in p.items() if k in allowed}
        return cls(from_index=from_index, to_index=to_index, duration_bars=duration_bars, kind=kind, **kwargs)

    def describe(self) -> str:
        h = self.harmonic.get("label", "unknown")
        tempo = f"{self.tempo_from:.1f}->{self.tempo_to:.1f}" if self.tempo_from and self.tempo_to else "n/a"
        return (
            f"{self.duration_bars:g} bars {self.kind} ({self.curve}@{self.strength}) "
            f"tempo {tempo} harmonic {h}"
            + (f" bass swap {self.bass_swap_at:.2f}" if self.kind != "crossfade" else "")
            + (f" gap {self.bass_gap_beats}b" if self.bass_gap_beats else "")
        )


def repitch_cents(source_bpm: float | None, target_bpm: float | None) -> float:
    if not source_bpm or not target_bpm:
        return 0.0
    return 100.0 * stretch_ratio_for_key(source_bpm, target_bpm)


def equal_power_curve(side: str) -> Curve:
    xs = np.linspace(0.0, 1.0, 33)
    return Curve(list(zip(xs.tolist(), equal_power(xs, side).tolist())))
