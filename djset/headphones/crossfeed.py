"""Crossfeed: the four published designs, with their own numbers.

The job is narrow and worth stating, because the wrong solution is the obvious one. A hard-panned
signal on headphones arrives at one ear only. On loudspeakers it reaches the far ear too — about
0.3 ms later (the path difference around a head), and several dB down, with the difference
*growing* with frequency because the head shadows short wavelengths more than long ones. That
asymmetry is what puts the sound outside the head. Blending the two channels toward mono does
none of it: it makes both ears receive the same thing, so the image does not move out, it
collapses inward.

So every design here is a *low-passed, level-reduced copy of the opposite channel added to the
direct one*, and none of them is a blend. Four presets, each with its author's numbers:

``bs2b`` (default)
    Bauer's transform implemented as Boris Mikhaylov's bs2b does it: one-pole filters, no explicit
    delay, ``fcut 700 Hz`` and a 4.5 dB crossfeed level. bs2b's author describes this setting as
    "closest to the virtual speaker placement with azimuth 30 degrees and the removal of about 3
    meters". The delay lives in the filters' phase response instead of in a delay line, which is
    why there is no comb filter in the top octave.

``bauer``
    The 1961 form: the same 700 Hz / 4.5 dB geometry *plus* the explicit 0.3 ms interaural delay
    on the crossfeed path. Bauer's paper gives the delay and the corner; the level split between
    the two paths is taken from bs2b's default, so this preset is a reconstruction, not a
    quotation — and it is here to be heard against ``bs2b``, because the difference is the comb.

``chu-moy``
    Chu Moy's crossfeeder: 700 Hz, 6.0 dB.

``meier``
    Jan Meier's Corda amplifiers: 650 Hz, 9.5 dB. The mildest of the four.

The parameterisation is bs2b's own H-transform, not a model of it. Each preset is
``(fcut, Gd, Ad_h)`` where ``Gd`` is the crossfeed path's DC gain and ``Ad_h`` the direct path's
DC gain, and the published crossfeed level is ``Ad_h - Gd``: 4.5 dB for the default preset,
6.0 dB for Chu Moy, 9.5 dB for Meier. A formula fitted to those three points would be invention;
the three triples are the source's, so they are what is stored. ``Fc_h`` — the high-boost corner
— is computed with the author's own expression rather than guessed.

Reference: https://bs2b.sourceforge.net/ (Boris Mikhaylov), which documents the transform and the
three presets. The code below is an independent implementation of the published maths; no bs2b
source is linked or copied, and bs2b is LGPL while this file is MIT.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.signal import lfilter

__all__ = [
    "PRESETS",
    "Crossfeed",
    "CrossfeedPreset",
    "preset_names",
]


@dataclass(frozen=True)
class CrossfeedPreset:
    """One published design. ``gd_db`` and ``ad_h_db`` are bs2b's two filter gains in dB."""

    name: str
    fcut_hz: float
    gd_db: float
    ad_h_db: float
    delay_ms: float
    doc: str

    @property
    def feed_db(self) -> float:
        """The crossfeed level as the literature quotes it: 4.5, 6.0 or 9.5 dB."""
        return round(self.ad_h_db - self.gd_db, 3)

    @property
    def g(self) -> float:
        """Crossfeed path DC gain."""
        return 10.0 ** (self.gd_db / 20.0)

    @property
    def a_h(self) -> float:
        """Direct path DC gain (1.0 at high frequency: the high-boost shelf)."""
        return 10.0 ** (self.ad_h_db / 20.0)

    @property
    def g_h(self) -> float:
        return 1.0 - self.a_h

    @property
    def fcut_h(self) -> float:
        """High-boost corner, from bs2b's own expression ``Fc * 2 ** ((Gd - Gd_h) / 12)``."""
        gd_h_db = 20.0 * math.log10(self.g_h) if self.g_h > 0.0 else -120.0
        return self.fcut_hz * 2.0 ** ((self.gd_db - gd_h_db) / 12.0)

    @property
    def mono_dc_gain_db(self) -> float:
        """What mono content gains at DC: ``A_h + G``. +1.8 dB for the default preset."""
        return 20.0 * math.log10(self.a_h + self.g)

    def as_dict(self) -> dict:
        return {
            "preset": self.name,
            "fcut_hz": round(self.fcut_hz, 1),
            "fcut_high_boost_hz": round(self.fcut_h, 1),
            "crossfeed_db": round(self.feed_db, 2),
            "direct_dc_db": round(self.ad_h_db, 2),
            "crossfeed_dc_db": round(self.gd_db, 2),
            "delay_ms": round(self.delay_ms, 3),
            "mono_dc_gain_db": round(self.mono_dc_gain_db, 2),
            "doc": self.doc,
        }


#: The three presets bs2b documents, plus the literal Bauer form. The numbers in the first
#: three are quoted from the bs2b H-transform script's own examples.
PRESETS: dict[str, CrossfeedPreset] = {
    "bs2b": CrossfeedPreset(
        name="bs2b",
        fcut_hz=700.0,
        gd_db=-6.75,
        ad_h_db=-2.25,
        delay_ms=0.0,
        doc="Bauer transform, one-pole (bs2b default): 700 Hz, 4.5 dB, no comb filter",
    ),
    "bauer": CrossfeedPreset(
        name="bauer",
        fcut_hz=700.0,
        gd_db=-6.75,
        ad_h_db=-2.25,
        delay_ms=0.3,
        doc="Bauer 1961: 700 Hz, 4.5 dB, plus the explicit 0.3 ms interaural delay",
    ),
    "chu-moy": CrossfeedPreset(
        name="chu-moy",
        fcut_hz=700.0,
        gd_db=-8.00,
        ad_h_db=-2.00,
        delay_ms=0.0,
        doc="Chu Moy's crossfeeder: 700 Hz, 6.0 dB",
    ),
    "meier": CrossfeedPreset(
        name="meier",
        fcut_hz=650.0,
        gd_db=-10.917,
        ad_h_db=-1.417,
        delay_ms=0.0,
        doc="Jan Meier's Corda amplifiers: 650 Hz, 9.5 dB, the mildest of the four",
    ),
}


def preset_names() -> tuple[str, ...]:
    return tuple(PRESETS)


class Crossfeed:
    """A block-invariant crossfeed stage.

    ``process`` may be called once or in blocks; the one-pole and shelf state and the delay line
    are carried across calls, so the output is the same arithmetic in either case (asserted in
    ``tests/unit/test_headphones_crossfeed.py`` against a whole-buffer run).
    """

    def __init__(self, preset: str | CrossfeedPreset = "bs2b") -> None:
        if isinstance(preset, CrossfeedPreset):
            self.preset = preset
        else:
            key = preset.strip().lower()
            if key not in PRESETS:
                raise ValueError(
                    f"unknown crossfeed preset {preset!r}; choose from {', '.join(PRESETS)}"
                )
            self.preset = PRESETS[key]
        self.sr = 44100
        self.channels = 2
        self._state_lp: list[float] = []
        self._state_hb: list[float] = []
        self._delay = np.zeros((0, 2), dtype=np.float32)

    # ------------------------------------------------------------------ setup
    def prepare(self, sr: int, channels: int = 2) -> None:
        if channels != 2:
            raise ValueError(f"crossfeed is a stereo operation; got {channels} channels")
        self.sr = int(sr)
        self.channels = 2
        p = self.preset
        # One-pole, as bs2b defines it: x = exp(-2*pi*fc/sr), lowpass b1 = x.
        fc = p.fcut_hz / self.sr
        self._x = math.exp(-2.0 * math.pi * fc)
        self._a0 = p.g * (1.0 - self._x)          # crossfeed path, DC gain G
        fc_h = p.fcut_h / self.sr
        self._x_h = math.exp(-2.0 * math.pi * fc_h)
        self._a0_h = 1.0 - p.g_h * (1.0 - self._x_h)   # direct path high-boost
        self._a1_h = -self._x_h
        self._state_lp = [0.0, 0.0]
        self._state_hb = [0.0, 0.0]
        n_delay = int(round(p.delay_ms * 1e-3 * self.sr))
        self._delay = np.zeros((n_delay, 2), dtype=np.float32)

    @property
    def delay_samples(self) -> int:
        return int(self._delay.shape[0])

    def tail_frames(self) -> int:
        """The delay line's own latency, which the engine must flush to keep the length right."""
        return int(self._delay.shape[0])

    # ------------------------------------------------------------------ DSP
    def _lowpass(self, x: np.ndarray, ch: int) -> np.ndarray:
        y, zf = lfilter([self._a0], [1.0, -self._x], x, zi=[self._state_lp[ch]])
        self._state_lp[ch] = float(zf[0])
        return y

    def _highboost(self, x: np.ndarray, ch: int) -> np.ndarray:
        y, zf = lfilter(
            [self._a0_h, self._a1_h], [1.0, -self._x_h], x, zi=[self._state_hb[ch]]
        )
        self._state_hb[ch] = float(zf[0])
        return y

    def _delay_block(self, x: np.ndarray) -> np.ndarray:
        n = self._delay.shape[0]
        if n == 0:
            return x
        joint = np.concatenate([self._delay, x], axis=0)
        out = joint[: x.shape[0]]
        self._delay = joint[-n:].copy()
        return out

    def process(self, x: np.ndarray) -> np.ndarray:
        """Apply the crossfeed to a ``(frames, 2)`` block. Returns float32.

        Each output channel is its own high-boosted direct signal plus a low-passed copy of the
        *opposite* channel — delayed first, if this preset carries the interaural delay.
        """
        y_in = np.asarray(x, dtype=np.float64)
        if y_in.ndim == 1:
            y_in = y_in[:, None]
        if y_in.shape[1] != 2:
            raise ValueError(f"crossfeed needs stereo input, got {y_in.shape[1]} channels")
        if y_in.shape[0] == 0:
            return np.zeros_like(y_in, dtype=np.float32)

        # One delay pass for the whole block, before any per-channel filtering: the delay line
        # holds the unprocessed input, which is what a real delay line would carry.
        delayed = self._delay_block(y_in)
        out = np.empty_like(y_in, dtype=np.float64)
        for ch in (0, 1):
            opp = 1 - ch
            out[:, ch] = self._highboost(y_in[:, ch], ch) + self._lowpass(delayed[:, opp], ch)
        return out.astype(np.float32)

    # ------------------------------------------------------------------ analysis
    def response(self, freqs) -> dict[str, np.ndarray]:
        """Analytic responses on ``freqs``: ``mono``, ``ild`` (hard-panned), ``crossfeed``.

        ``ild`` is what the stage is for: how far down the far ear receives a hard-panned
        signal, in dB, as a function of frequency. It should rise with frequency the way a real
        pair of speakers does, and it must not be flat — a flat ILD is a blend, not a crossfeed.
        """
        f = np.asarray(freqs, dtype=float)
        w = 2.0 * np.pi * f / self.sr
        z = np.exp(-1j * w)
        lp = self._a0 / (1.0 - self._x * z)
        hb = (self._a0_h + self._a1_h * z) / (1.0 - self._x_h * z)
        if self.preset.delay_ms > 0.0:
            lp = lp * np.exp(-1j * w * self.delay_samples)
        mono = 20.0 * np.log10(np.maximum(np.abs(hb + lp), 1e-12))
        ild = 20.0 * np.log10(np.maximum(np.abs(lp) / np.maximum(np.abs(hb), 1e-12), 1e-12))
        cross = 20.0 * np.log10(np.maximum(np.abs(lp), 1e-12))
        direct = 20.0 * np.log10(np.maximum(np.abs(hb), 1e-12))
        return {"mono": mono, "ild": ild, "crossfeed": cross, "direct": direct}
