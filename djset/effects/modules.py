"""The DSP: eleven modules, every one of them measurable.

Design rules this file keeps:

* **Float32 through the pipeline.** Buffers are float32, state is float32 or float64 where a
  filter coefficient needs it, and the only conversion is at the file boundary.
* **Block-invariant.** Every stateful module carries its state, so processing a signal as one
  array or as 64 blocks of 4096 gives the *same* answer. That is what makes the streaming engine
  honest instead of approximately honest, and `test_effects_modules.py` asserts it.
* **No unseeded randomness.** The reverb impulse and the granular jitter come from an integer
  hash (splitmix64 arithmetic), not from an RNG object: same input, same seed, same bytes, on any
  machine, in any process.
* **Proxies are labelled.** "Warmth" is not a number. THD, spectral centroid, crest factor and
  correlation are, and those are what the tests assert.

Everything here is scipy + numpy. No new dependency, no GPL import — see docs/effects-survey.md.
"""

from __future__ import annotations

import math
from fractions import Fraction

import numpy as np
from scipy.signal import fftconvolve, lfilter, sosfilt

from djset.core.units import db_to_gain, gain_to_db
from djset.mix.dsp import Biquad

__all__ = [
    "MODULES",
    "Autopan",
    "Bitcrush",
    "Compress",
    "Duck",
    "Eq",
    "Filter",
    "Granular",
    "Module",
    "Reverb",
    "Saturate",
    "Stretch",
    "Width",
    "build_module",
]


# --------------------------------------------------------------------------- helpers
def _as2d(x: np.ndarray) -> np.ndarray:
    return x if x.ndim == 2 else x[:, None]


def _sos_from(biquads: list[Biquad]) -> np.ndarray:
    rows = [[b.b0, b.b1, b.b2, 1.0, b.a1, b.a2] for b in biquads]
    return np.asarray(rows, dtype=np.float64)


def _hash_u64(n: int, seed: int) -> np.ndarray:
    """splitmix64 over the sample index: deterministic on every platform, no RNG state."""
    # The multiply is done in Python ints and masked, because numpy 2 warns (and 2.x will
    # eventually raise) on uint64 scalar overflow — the wraparound here is the point.
    start = (0x9E3779B97F4A7C15 * (int(seed) + 1)) & 0xFFFFFFFFFFFFFFFF
    z = np.arange(n, dtype=np.uint64) + np.uint64(start)
    z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
    z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
    return z ^ (z >> np.uint64(31))


def _hash_unit(n: int, seed: int) -> np.ndarray:
    """``n`` deterministic values in [0, 1)."""
    return (_hash_u64(n, seed) >> np.uint64(11)).astype(np.float64) / float(1 << 53)


def _coef(ms: float, sr: int) -> float:
    """One-pole smoothing coefficient for a time constant in ms."""
    return float(math.exp(-1.0 / max(sr * ms / 1000.0, 1e-9)))


def _gains(db: np.ndarray) -> np.ndarray:
    """Amplitude gain for an array of dB values (the scalar helper is typed for floats)."""
    return np.power(10.0, np.asarray(db, dtype=np.float64) / 20.0)


def _hann(n: int) -> np.ndarray:
    if n <= 1:
        return np.ones(max(n, 0), dtype=np.float64)
    return 0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(n) / n)


# --------------------------------------------------------------------------- base
class Module:
    """One stage of the rack. ``process`` may be called once or many times."""

    whole_buffer = False

    def __init__(self, params: dict):
        self.p = params
        self.sr: int = 44100
        self.channels: int = 2
        # Anything the module had to change to stay well-defined (a filter above the rate's
        # Nyquist, say). The engine lifts these into the render report instead of letting a
        # silent substitution pass as the request.
        self.notes: list[str] = []

    def prepare(self, sr: int, channels: int) -> None:
        self.sr = int(sr)
        self.channels = int(channels)
        self.notes = []

    def process(self, x: np.ndarray) -> np.ndarray:  # pragma: no cover - abstract
        raise NotImplementedError

    def tail_frames(self) -> int:
        """Samples of output still owed after the input ends (reverb ring-out)."""
        return 0

    def _clamp(self, freq: float) -> float:
        """Keep a biquad below the rate's Nyquist, and say so.

        A 20 kHz shelf is a sensible request at 44.1 kHz and an unstable filter at 22.05 kHz —
        the coefficients diverge and the block fills with inf. Clamping is the only correct
        answer at the lower rate; hiding it is not, so it becomes a render warning.
        """
        limit = 0.45 * self.sr
        if freq > limit:
            self.notes.append(
                f"{freq:g} Hz is above this rate's limit; used {limit:g} Hz at {self.sr} Hz"
            )
            return limit
        return freq


# --------------------------------------------------------------------------- EQ / filter
class Eq(Module):
    """Series biquad EQ. One SOS section per band, state carried across blocks."""

    def prepare(self, sr: int, channels: int) -> None:
        super().prepare(sr, channels)
        biquads: list[Biquad] = []
        for band in self.p["bands"]:
            kind = band.get("kind", "peaking")
            freq = self._clamp(float(band["freq"]))
            gain = float(band["gain_db"])
            q = float(band.get("q", 0.707))
            if kind == "low_shelf":
                biquads.append(Biquad.low_shelf(sr, freq, gain, q))
            elif kind == "high_shelf":
                biquads.append(Biquad.high_shelf(sr, freq, gain, q))
            else:
                biquads.append(Biquad.peaking(sr, freq, gain, q))
        self._sos = _sos_from(biquads) if biquads else None
        self._zi = (
            np.zeros((len(biquads), 2, channels), dtype=np.float64) if biquads else None
        )

    def process(self, x: np.ndarray) -> np.ndarray:
        if self._sos is None:
            return x
        y, self._zi = sosfilt(self._sos, _as2d(x), axis=0, zi=self._zi)
        return np.asarray(y, dtype=np.float32)


class Filter(Module):
    """High-pass or low-pass, ``passes`` cascaded 12 dB/oct sections."""

    def prepare(self, sr: int, channels: int) -> None:
        super().prepare(sr, channels)
        mode = self.p["mode"]
        freq = self._clamp(float(self.p["freq"]))
        q = float(self.p["q"])
        passes = int(self.p["passes"])
        make = Biquad.highpass if mode == "highpass" else Biquad.lowpass
        biquads = [make(sr, freq, q) for _ in range(passes)]
        self._sos = _sos_from(biquads)
        self._zi = np.zeros((len(biquads), 2, channels), dtype=np.float64)

    def process(self, x: np.ndarray) -> np.ndarray:
        y, self._zi = sosfilt(self._sos, _as2d(x), axis=0, zi=self._zi)
        return np.asarray(y, dtype=np.float32)


# --------------------------------------------------------------------------- dynamics
class Compress(Module):
    """Feed-forward compressor with a soft knee and an attack/release-smoothed gain.

    Gain reduction is computed and smoothed in **dB**, which is what makes the release behave
    like a release rather than like an exponential tail on a linear multiplier. The static curve
    is the standard soft-knee form; the detector is RMS (one-pole on x²) or peak.
    """

    def prepare(self, sr: int, channels: int) -> None:
        super().prepare(sr, channels)
        self._rms = np.zeros(channels, dtype=np.float64)
        self._gr_db = 0.0
        self._atk = _coef(float(self.p["attack_ms"]), sr)
        self._rel = _coef(float(self.p["release_ms"]), sr)
        self._rms_coef = _coef(10.0, sr)

    def process(self, x: np.ndarray) -> np.ndarray:
        x = _as2d(x)
        if x.size == 0:
            return x
        p = self.p
        if p["detector"] == "rms":
            # y[i] = c*y[i-1] + (1-c)*u[i] is a first-order IIR, so the detector is one lfilter
            # over the block's per-sample peak energy instead of a Python loop over samples.
            coef = self._rms_coef
            energy = np.square(x, dtype=np.float64).max(axis=1)
            smoothed, _ = lfilter([1.0 - coef], [1.0, -coef], energy, zi=[coef * float(np.max(self._rms))])
            self._rms = np.full(self.channels, float(smoothed[-1]) if smoothed.size else 0.0)
            level = np.sqrt(np.maximum(smoothed, 0.0))
        else:
            level = np.max(np.abs(x), axis=1).astype(np.float64)

        level_db = 20.0 * np.log10(np.maximum(level, 1e-9))
        over = level_db - float(p["threshold_db"])
        knee = float(p["knee_db"])
        slope = 1.0 / float(p["ratio"]) - 1.0
        target = np.zeros_like(over)
        if knee > 0.0:
            soft = (over > -knee / 2.0) & (over < knee / 2.0)
            target[soft] = slope * (over[soft] + knee / 2.0) ** 2 / (2.0 * knee)
            target[over >= knee / 2.0] = slope * over[over >= knee / 2.0]
        else:
            target[over > 0.0] = slope * over[over > 0.0]

        gr: list[float] = []
        prev = self._gr_db
        atk, rel = self._atk, self._rel
        for t in target.tolist():
            c = atk if t < prev else rel
            prev = c * prev + (1.0 - c) * t
            gr.append(prev)
        self._gr_db = prev
        gain = _gains(np.asarray(gr) + float(p["makeup_db"]))
        return (x * gain[:, None]).astype(np.float32)

    def state(self) -> dict:
        return {"gain_reduction_db": round(float(self._gr_db), 2)}


class Duck(Module):
    """Duck the signal under its own low band — a sidechain without a second file.

    ``key: self-low`` filters the input at ``key_hz`` and uses that envelope, which is what a
    kick-triggered duck hears. ``key: self`` uses the full band. The reduction is depth × how far
    the key is over threshold across ``range_db``, so a quiet passage is not touched.
    """

    def prepare(self, sr: int, channels: int) -> None:
        super().prepare(sr, channels)
        self._env = np.zeros(channels, dtype=np.float64)
        self._gr_db = 0.0
        self._atk = _coef(float(self.p["attack_ms"]), sr)
        self._rel = _coef(float(self.p["release_ms"]), sr)
        if self.p["key"] == "self-low":
            b = Biquad.lowpass(sr, self._clamp(float(self.p["key_hz"])), 0.707)
            self._key_sos = np.asarray([[b.b0, b.b1, b.b2, 1.0, b.a1, b.a2]])
            self._key_zi = np.zeros((1, 2, channels), dtype=np.float64)
        else:
            self._key_sos = None
            self._key_zi = None

    def process(self, x: np.ndarray) -> np.ndarray:
        x = _as2d(x)
        if x.size == 0:
            return x
        if self._key_sos is not None:
            key, self._key_zi = sosfilt(self._key_sos, x, axis=0, zi=self._key_zi)
        else:
            key = x
        mag = np.max(np.abs(key), axis=1).astype(np.float64)
        env: list[float] = []
        prev = float(np.max(self._env))
        atk, rel = self._atk, self._rel
        for t in mag.tolist():
            c = atk if t > prev else rel
            prev = c * prev + (1.0 - c) * t
            env.append(prev)
        self._env = np.full(self.channels, prev, dtype=np.float64)

        level_db = 20.0 * np.log10(np.maximum(np.asarray(env), 1e-9))
        over = np.clip((level_db - float(self.p["threshold_db"])) / float(self.p["range_db"]), 0.0, 1.0)
        target = float(self.p["depth_db"]) * over
        return (x * _gains(target)[:, None]).astype(np.float32)

    def state(self) -> dict:
        return {"max_duck_db": round(float(self.p["depth_db"]), 2)}


# --------------------------------------------------------------------------- colour
class Saturate(Module):
    """tanh / tape / fold waveshaping, unity small-signal gain, dry-wet blend.

    ``tanh(g·x)/g`` is unity for small signals (the derivative at 0 is 1) and compresses peaks,
    which is the definition of a saturator: no gain change on the quiet parts, harmonics on the
    loud ones. Tape mode adds asymmetry (even harmonics) and a high cut.
    """

    def prepare(self, sr: int, channels: int) -> None:
        super().prepare(sr, channels)
        self._tone: np.ndarray | None = None
        self._dc: np.ndarray | None = None
        if self.p["mode"] == "tape":
            b = Biquad.lowpass(sr, float(self.p["tone_hz"]), 0.707)
            self._tone = np.asarray([[b.b0, b.b1, b.b2, 1.0, b.a1, b.a2]])
            self._tone_zi = np.zeros((1, 2, channels), dtype=np.float64)
            h = Biquad.highpass(sr, 20.0, 0.707)
            self._dc = np.asarray([[h.b0, h.b1, h.b2, 1.0, h.a1, h.a2]])
            self._dc_zi = np.zeros((1, 2, channels), dtype=np.float64)

    def process(self, x: np.ndarray) -> np.ndarray:
        x = _as2d(x)
        if x.size == 0:
            return x
        g = db_to_gain(float(self.p["drive_db"]))
        u = x * g
        mode = self.p["mode"]
        if mode == "tape":
            shaped = np.where(u >= 0.0, np.tanh(u), np.tanh(u * 0.7) / 0.7)
        elif mode == "fold":
            shaped = np.sin(u * (np.pi / 2.0))
        else:
            shaped = np.tanh(u)
        shaped = shaped / max(g, 1e-6)
        if self._tone is not None:
            shaped, self._tone_zi = sosfilt(self._tone, shaped, axis=0, zi=self._tone_zi)
            shaped, self._dc_zi = sosfilt(self._dc, shaped, axis=0, zi=self._dc_zi)
        mix = float(self.p["mix"])
        y = (1.0 - mix) * x + mix * shaped
        y = y * db_to_gain(float(self.p["output_db"]))
        return np.asarray(y, dtype=np.float32)


class Bitcrush(Module):
    """Quantise to ``bits`` and hold every ``downsample`` samples. Both are stateful."""

    def prepare(self, sr: int, channels: int) -> None:
        super().prepare(sr, channels)
        self._levels = float(2 ** (int(self.p["bits"]) - 1))
        self._hold = np.zeros(channels, dtype=np.float32)
        self._phase = 0

    def process(self, x: np.ndarray) -> np.ndarray:
        x = _as2d(x)
        n = x.shape[0]
        if n == 0:
            return x
        q = np.round(np.asarray(x, dtype=np.float64) * self._levels) / self._levels
        ds = int(self.p["downsample"])
        if ds > 1:
            pos = np.arange(n) + self._phase
            group = pos // ds
            src = group * ds - self._phase
            # A group that started in the previous block keeps that block's held value; a group
            # that starts exactly on this block's first sample takes the current sample. Testing
            # `group == 0` got the second case wrong whenever the phase happened to be zero, so
            # the same audio rendered in 64-sample blocks differed from one 1000-sample block.
            carry = src < 0
            held = q[np.clip(src, 0, n - 1)]
            if np.any(carry):
                held[carry] = self._hold
            self._hold = held[-1].copy()
            self._phase = int((self._phase + n) % ds)
            q = held
        mix = float(self.p["mix"])
        return ((1.0 - mix) * x + mix * q).astype(np.float32)


# --------------------------------------------------------------------------- space
class Width(Module):
    """Mid/side width. ``mono_below_hz`` removes side content under a frequency."""

    def prepare(self, sr: int, channels: int) -> None:
        super().prepare(sr, channels)
        hz = self._clamp(float(self.p["mono_below_hz"]))
        if hz > 0.0:
            b = Biquad.highpass(sr, hz, 0.707)
            self._sos = np.asarray([[b.b0, b.b1, b.b2, 1.0, b.a1, b.a2]])
            self._zi = np.zeros((1, 2, 1), dtype=np.float64)
        else:
            self._sos = None

    def process(self, x: np.ndarray) -> np.ndarray:
        x = _as2d(x)
        if x.shape[1] < 2:
            return x
        mid = 0.5 * (x[:, 0] + x[:, 1])
        side = 0.5 * (x[:, 0] - x[:, 1])
        if self._sos is not None:
            side, self._zi = sosfilt(self._sos, side[:, None], axis=0, zi=self._zi)
            side = side[:, 0]
        side = side * float(self.p["width"])
        return np.stack([mid + side, mid - side], axis=1).astype(np.float32)


class Headphones(Module):
    """Correction for one measured headphone, then an optional crossfeed for stage depth.

    ``model`` is a profile id or name from :mod:`djset.headphones`; the preamp and the biquad bands
    are applied exactly as measured, because a correction curve that is quietly re-normalised is no
    longer the measurement. ``crossfeed`` (0..1) mixes a low-passed, slightly delayed copy of each
    channel into the other — the Bauer arrangement — which is what puts a centred vocal in front of
    the head instead of inside it. ``width`` scales the side signal after that.

    Both extras are *taste*, not correction: at 0 and 1.0 this module is the measurement alone.
    """

    def prepare(self, sr: int, channels: int) -> None:
        super().prepare(sr, channels)
        from djset.headphones import find

        profile = find(self.p["model"])
        self.profile_id = profile.id
        self.profile_name = profile.name
        biquads: list[Biquad] = []
        for band in profile.bands:
            kind = band.get("kind", "peaking")
            freq = self._clamp(float(band["freq"]))
            gain = float(band["gain_db"])
            q = float(band.get("q", 0.707))
            if kind == "low_shelf":
                biquads.append(Biquad.low_shelf(sr, freq, gain, q))
            elif kind == "high_shelf":
                biquads.append(Biquad.high_shelf(sr, freq, gain, q))
            else:
                biquads.append(Biquad.peaking(sr, freq, gain, q))
        self._sos = _sos_from(biquads) if biquads else None
        self._zi = np.zeros((len(biquads), 2, channels), dtype=np.float64) if biquads else None

        self._preamp = (
            10.0 ** (profile.preamp_db / 20.0) if self.p.get("preamp", True) else 1.0
        )
        if self._preamp != 1.0:
            self.notes.append(
                f"{profile.name}: preamp {profile.preamp_db:+.1f} dB applied (the measurement's own "
                "headroom, kept so the correction cannot clip before the master stage)"
            )

        amount = float(self.p.get("crossfeed", 0.0))
        self._cf = max(0.0, min(1.0, amount)) * 0.5
        if self._cf > 0.0:
            b = Biquad.lowpass(sr, self._clamp(700.0), 0.707)
            self._cf_sos = np.asarray([[b.b0, b.b1, b.b2, 1.0, b.a1, b.a2]])
            self._cf_zi = np.zeros((1, 2, 2), dtype=np.float64)
            self._delay = max(1, int(round(0.0003 * sr)))
            self._dbuf = np.zeros((self._delay, 2), dtype=np.float64)
        else:
            self._cf_sos = None
        self._width = float(self.p.get("width", 1.0))

    def process(self, x: np.ndarray) -> np.ndarray:
        x = _as2d(x)
        y = x
        if self._sos is not None:
            y, self._zi = sosfilt(self._sos, y, axis=0, zi=self._zi)
        y = np.asarray(y, dtype=np.float64) * self._preamp
        if y.shape[1] >= 2 and self._cf_sos is not None:
            # The opposite channel, low-passed and delayed, is added at ``self._cf``: the two ears
            # hear the same source with a level and time difference, which is the whole cue.
            lp, self._cf_zi = sosfilt(self._cf_sos, y[:, ::-1], axis=0, zi=self._cf_zi)
            buf = np.vstack([self._dbuf, lp])
            feed = buf[: y.shape[0]]
            self._dbuf = buf[y.shape[0]:]
            y = y + self._cf * feed
        if y.shape[1] >= 2 and self._width != 1.0:
            mid = 0.5 * (y[:, 0] + y[:, 1])
            side = 0.5 * (y[:, 0] - y[:, 1]) * self._width
            y = np.stack([mid + side, mid - side], axis=1)
        return np.asarray(y, dtype=np.float32)


class Autopan(Module):
    """Tempo-synced autopan, including the hard L/R 'pingpong' the stereo era is made of.

    ``sine`` and ``triangle`` are gentle sweeps. ``pingpong`` shapes the LFO through tanh(4·sin),
    which sits near ±1 for most of the cycle and crosses fast — the Esquivel-era hard alternation
    rather than a stereo chorus. Panning is done on mid/side so the source's own image survives
    by ``width_keep`` instead of being collapsed.

    ``rate`` is **one side-to-side excursion**, not a full LFO cycle: the time the sound spends
    on one side before it crosses, which is what a ping-pong delay's time control means. A
    quarter-note rate therefore swaps channels on quarter notes. Reading it as a full cycle was
    the bug that made both built-in ping-pongs alternate at twice their documented rate.
    ``phase`` is in cycles of the *full* LFO, so 0 starts at centre — a render should enter the
    effect, not begin already hard-panned mid-swing.
    """

    _BEATS = {"1/16": 0.25, "1/8": 0.5, "1/4": 1.0, "1/2": 2.0, "1": 4.0}

    def prepare(self, sr: int, channels: int) -> None:
        super().prepare(sr, channels)
        rate = self.p["rate"]
        if isinstance(rate, str):
            try:
                beats = self._BEATS[rate.strip()]
            except KeyError:
                try:
                    hz = float(rate)
                except ValueError as exc:
                    raise ValueError(
                        f"autopan rate {rate!r} is not a note value {sorted(self._BEATS)} or a number"
                    ) from exc
            else:
                # ``rate`` is one side-to-side excursion (see the class docstring), which is half
                # an LFO cycle. Dividing by the note value alone made every ping-pong alternate
                # at double its stated rate: "1/4" swapped on eighth notes.
                hz = (float(self.p["bpm"]) / 60.0) / beats / 2.0
        else:
            hz = float(rate)
        self._hz = hz
        self._t = float(self.p["phase"])

    def process(self, x: np.ndarray) -> np.ndarray:
        x = _as2d(x)
        n = x.shape[0]
        if n == 0 or x.shape[1] < 2:
            return x
        phase = self._t + self._hz * np.arange(n) / self.sr
        self._t += self._hz * n / self.sr
        self._t %= 1.0
        s = np.sin(2.0 * np.pi * phase)
        shape = self.p["shape"]
        if shape == "pingpong":
            s = np.tanh(4.0 * s) / math.tanh(4.0)
        elif shape == "triangle":
            s = 2.0 / np.pi * np.arcsin(np.clip(np.sin(2.0 * np.pi * phase), -1.0, 1.0))
        depth = float(self.p["depth"])
        # depth scales the excursion around centre, so depth 0 is exactly the identity rather
        # than a slow pan: the LFO is centred on 0.5 and only moves as far as depth allows.
        angle = (0.5 + 0.5 * depth * s) * (np.pi / 2.0)
        # Equal-power law normalised so the centre position is unity gain: at depth 0 the module
        # is the identity, which the null test depends on. The side signal fades as the pan goes
        # hard, so an extreme leaves the other channel silent instead of carrying inverted bleed.
        root2 = math.sqrt(2.0)
        # Clamped at unity: a hard pan moves the sound to one side at its existing level rather
        # than lifting it 3 dB, so the rack does not manufacture peaks the limiter then has to
        # chase. Centre is exactly 1.0, so depth 0 is still the identity.
        gl = np.minimum(1.0, root2 * np.cos(angle))
        gr = np.minimum(1.0, root2 * np.sin(angle))
        fade = 1.0 - depth * np.abs(s)
        keep = float(self.p["width_keep"])
        mid = 0.5 * (x[:, 0] + x[:, 1])
        side = 0.5 * (x[:, 0] - x[:, 1])
        # Two pans, blended by width_keep. Panning the mid/side pair moves the mono sum and
        # leaves the sides behind, which *replaces* the source's image with the module's own:
        # on a decorrelated 60s stereo mix (Green Peppers, correlation +0.25, side/mid -2.1 dB)
        # it measured +0.42 and -3.8 dB, i.e. it narrowed the widest material there is. Panning
        # the two channels by gain moves the whole signal and keeps the image (+0.17, -1.3 dB on
        # the same source). keep=1.0 is the old mid/side behaviour, keep=0.0 the gain pan; depth 0
        # is the identity for both.
        ms_l = gl * mid + fade * side
        ms_r = gr * mid - fade * side
        out_l = keep * ms_l + (1.0 - keep) * (gl * x[:, 0])
        out_r = keep * ms_r + (1.0 - keep) * (gr * x[:, 1])
        return np.stack([out_l, out_r], axis=1).astype(np.float32)


class Reverb(Module):
    """Convolution reverb with a synthesised impulse response — deterministic, no downloads.

    The IR is hash noise under an exponential decay, low-passed at ``tone_hz``, plus four early
    reflections scaled by ``size``, energy-normalised so ``wet`` means the same thing at every
    decay time. Left and right use different seeds, which is what makes it stereo rather than a
    mono tail in two channels. Convolution is overlap-add, so the rack streams through it.
    """

    def prepare(self, sr: int, channels: int) -> None:
        super().prepare(sr, channels)
        decay = float(self.p["decay_s"])
        pre = int(float(self.p["predelay_ms"]) / 1000.0 * sr)
        n = max(int(decay * sr), 64)
        t = np.arange(n, dtype=np.float64) / sr
        env = np.exp(-6.907755 * t / decay)  # -60 dB at decay_s
        b = Biquad.lowpass(sr, float(self.p["tone_hz"]), 0.707)
        sos = np.asarray([[b.b0, b.b1, b.b2, 1.0, b.a1, b.a2]])
        size = float(self.p["size"])
        ir = np.zeros((n + pre, channels), dtype=np.float64)
        for ch in range(channels):
            noise = (_hash_unit(n, int(self.p["seed"]) + ch * 7919) * 2.0 - 1.0) * env
            ir[pre : pre + n, ch] = lfilter(sos[0, :3], sos[0, 3:], noise)
            for k, (ms, amp) in enumerate(((11.0, 0.6), (19.0, 0.45), (27.0, 0.35), (41.0, 0.25))):
                idx = pre + int(ms / 1000.0 * sr * (0.5 + size)) + k
                if 0 <= idx < ir.shape[0]:
                    ir[idx, ch] += amp * size * (1.0 if ch == 0 else 0.8)
            energy = math.sqrt(float(np.sum(ir[:, ch] ** 2))) or 1.0
            ir[:, ch] /= energy
        self._ir = ir.astype(np.float32)
        self._tail = np.zeros((self._ir.shape[0] - 1, channels), dtype=np.float32)

    def process(self, x: np.ndarray) -> np.ndarray:
        x = _as2d(x)
        n = x.shape[0]
        if n == 0:
            return x
        full = fftconvolve(x, self._ir, mode="full", axes=0).astype(np.float32)
        m = self._tail.shape[0]
        full[:m] += self._tail
        self._tail = full[n : n + m].copy()
        wet = full[:n]
        mix = float(self.p["wet"])
        return ((1.0 - mix) * x + mix * wet).astype(np.float32)

    def tail_frames(self) -> int:
        return int(self._ir.shape[0] - 1)


# --------------------------------------------------------------------------- texture
class Granular(Module):
    """Overlap-add grain smear. Whole-buffer: grains need to read ahead of the write head."""

    whole_buffer = True

    def process(self, x: np.ndarray) -> np.ndarray:
        x = _as2d(x)
        n = x.shape[0]
        if n == 0:
            return x
        grain = max(16, int(float(self.p["grain_ms"]) / 1000.0 * self.sr))
        hop = max(1, int(grain * (1.0 - float(self.p["overlap"]))))
        win = _hann(grain).astype(np.float32)
        out = np.zeros_like(x, dtype=np.float32)
        norm = np.zeros(n, dtype=np.float32)
        smear = float(self.p["smear"]) * grain * 0.5
        spread = float(self.p["pitch_spread"])
        index = np.arange(n, dtype=np.float64)
        for i, pos in enumerate(range(0, n, hop)):
            jitter = smear * (2.0 * float(_hash_unit(1, i * 13 + 1)[0]) - 1.0)
            rate = 2.0 ** (spread * (2.0 * float(_hash_unit(1, i * 17 + 5)[0]) - 1.0) / 12.0)
            src = pos + jitter + np.arange(grain, dtype=np.float64) * rate
            np.clip(src, 0.0, n - 1.0, out=src)
            span = min(grain, n - pos)
            for ch in range(x.shape[1]):
                out[pos : pos + span, ch] += np.interp(src[:span], index, x[:, ch]).astype(np.float32) * win[:span]
            norm[pos : pos + span] += win[:span]
        norm = np.maximum(norm, 1e-6)
        out = out / norm[:, None]
        wet = float(self.p["wet"])
        return ((1.0 - wet) * x + wet * out).astype(np.float32)


# --------------------------------------------------------------------------- pitch / time
class Stretch(Module):
    """Phase-vocoder time-stretch and pitch-shift, or re-pitch by resampling.

    ``keylock: true`` shifts pitch with librosa's phase vocoder (tempo preserved).
    ``keylock: false`` resamples instead — the turntable behaviour, where pitch and tempo move
    together. AGENTS.md allows resampling only in re-pitch mode; this is that mode, named.
    """

    whole_buffer = True

    def process(self, x: np.ndarray) -> np.ndarray:
        x = _as2d(x)
        if x.shape[0] == 0:
            return x
        semis = float(self.p["semitones"])
        rate = float(self.p["rate"])
        if semis == 0.0 and rate == 1.0:
            return x
        import librosa
        from scipy.signal import resample_poly

        y = x
        if semis != 0.0:
            if self.p["keylock"]:
                y = np.stack(
                    [librosa.effects.pitch_shift(y[:, ch].astype(np.float32), sr=self.sr, n_steps=semis)
                     for ch in range(y.shape[1])],
                    axis=1,
                )
            else:
                factor = 2.0 ** (semis / 12.0)
                # The turntable, exactly: up an octave means the record plays twice as fast, so the
                # same groove occupies *half* the samples. Feeding resample_poly 2/1 instead (the
                # first version of this) made the tone half speed and left the length alone — a
                # measured octave-down labelled as an octave-up.
                # A rational pair, not 1e6/…: the interpolator's length grows with the numerator,
                # so a million-point filter is slow and rings.
                ratio = Fraction(1.0 / factor).limit_denominator(512)
                y = np.stack(
                    [resample_poly(y[:, ch], ratio.numerator, ratio.denominator)
                     for ch in range(y.shape[1])],
                    axis=1,
                )
        if rate != 1.0:
            y = np.stack(
                [librosa.effects.time_stretch(y[:, ch].astype(np.float32), rate=rate)
                 for ch in range(y.shape[1])],
                axis=1,
            )
        return np.asarray(y, dtype=np.float32)


# --------------------------------------------------------------------------- registry
MODULES: dict[str, type[Module]] = {
    "eq": Eq,
    "filter": Filter,
    "compress": Compress,
    "saturate": Saturate,
    "width": Width,
    "autopan": Autopan,
    "reverb": Reverb,
    "granular": Granular,
    "bitcrush": Bitcrush,
    "duck": Duck,
    "stretch": Stretch,
    "headphones": Headphones,
}


def build_module(kind: str, params: dict) -> Module:
    """Instantiate a module from its validated parameter dict."""
    return MODULES[kind](params)
