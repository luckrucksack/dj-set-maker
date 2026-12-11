"""Externalization: put the image in front of the listener instead of inside their head.

Off by default, and that default is a judgement, not caution. A generic HRTF is somebody else's
head — the pinna notch pattern that makes "front" sound like front is the most individual thing
about a listener's hearing, and a mismatch does not merely fail to externalize: it colours the
sound with a filter the listener cannot learn. A wrong HRTF sounds worse than no HRTF. So this
stage only runs when a BRIR is named explicitly, and the report always says which one.

**What is implemented, and what is deliberately not shipped.** The engine loads an impulse
response set and convolves with it, 100% wet. It ships *no* HRTF data: the licences on the good
datasets are mostly non-commercial or research-only, and bundling one would put a licence
question in the middle of a MIT repository. Two loaders:

* ``.sofa`` — AES69 files read directly with ``h5py`` (BSD-3). No ``libmysofa``, no C extension,
  nothing GPL anywhere near the link line.
* a directory with ``brir.json`` naming four WAVs (or two, with the cross terms derived).

**The licence gate is real.** A BRIR carries a ``licence`` field and the loader refuses a file
whose licence it cannot read or that names a copyleft or non-commercial term, unless the caller
passes ``allow_unlicensed=True``. That is the same rule the repo applies to model weights
(``djset/analyze/weights.py``): the licence is checked before the data is used, not mentioned in
a README afterwards.

**100% wet, never blended.** Summing a delayed, filtered copy of a signal with the dry original
is how you build a comb filter; a crossfeed gets away with it because its "delay" is a one-pole's
phase response, but a BRIR's is a real 0.3 ms offset. Externalization replaces the direct path
rather than adding to it. That is also why the four-tap structure below is ``h_LL``/``h_LR``/
``h_RL``/``h_RR``: the contralateral taps are what move the image, and a mono-summed HRTF would
throw them away.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

__all__ = [
    "BRIR",
    "Externalizer",
    "ExternalizeError",
    "ALLOWED_LICENCES",
    "load_brir",
]

#: Substrings that make a licence acceptable. Case-insensitive; matched against the declared
#: string, which is why "cc by-nc" cannot slip through as "cc by".
ALLOWED_LICENCES = (
    "cc0",
    "public domain",
    "cc by 4.0",
    "cc-by-4.0",
    "cc by 3.0",
    "cc-by-3.0",
    "mit",
    "bsd-2-clause",
    "bsd-3-clause",
    "apache-2.0",
)
#: Checked first: "CC BY-NC 4.0" contains "cc by", so a permissive substring alone is not enough.
FORBIDDEN_LICENCES = ("nc", "noncommercial", "non-commercial", "gpl", "research only",
                      "non-commercial use")


class ExternalizeError(ValueError):
    """The BRIR cannot be used: unreadable, unlicensed, or the wrong shape."""


@dataclass(frozen=True)
class BRIR:
    """Four impulse responses: each speaker to each ear, at ``sr``.

    ``h_ll`` is the left speaker at the left ear, ``h_lr`` the left speaker at the right ear.
    They are not symmetric on purpose — the head is in the way, which is the whole effect.
    """

    name: str
    h_ll: np.ndarray
    h_lr: np.ndarray
    h_rl: np.ndarray
    h_rr: np.ndarray
    sr: int
    licence: str
    source: str = ""
    azimuth_deg: float = 30.0

    @property
    def taps(self) -> int:
        return max(len(self.h_ll), len(self.h_lr), len(self.h_rl), len(self.h_rr))

    def itd_ms(self) -> float:
        """Interaural time difference, measured from the two ipsilateral responses."""
        lag = _lag_samples(self.h_ll, self.h_rr)
        return 1000.0 * lag / self.sr

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "taps": int(self.taps),
            "sr": int(self.sr),
            "licence": self.licence,
            "azimuth_deg": round(self.azimuth_deg, 1),
            "itd_ms": round(self.itd_ms(), 3),
            "source": self.source,
        }


def _lag_samples(a: np.ndarray, b: np.ndarray) -> int:
    """Lag of ``a`` behind ``b``, in samples, by cross-correlation."""
    n = min(len(a), len(b))
    if n < 2:
        return 0
    a = np.asarray(a[:n], dtype=np.float64)
    b = np.asarray(b[:n], dtype=np.float64)
    a = a - a.mean()
    b = b - b.mean()
    corr = np.correlate(a, b, mode="full")
    return int(np.argmax(np.abs(corr)) - (n - 1))


def _check_licence(licence: str, *, source: str, allow_unlicensed: bool) -> str:
    text = (licence or "").strip()
    lowered = text.lower()
    if not text:
        if allow_unlicensed:
            return "unstated (allowed by caller)"
        raise ExternalizeError(
            f"{source}: no licence declared. A BRIR that cannot state its licence cannot be "
            f"used here — pass allow_unlicensed=True if you know what it is."
        )
    for bad in FORBIDDEN_LICENCES:
        if bad in lowered:
            raise ExternalizeError(
                f"{source}: licence {text!r} is not usable here (copyleft or non-commercial). "
                f"This module links nothing under those terms. Use a CC0/CC-BY/MIT/BSD BRIR."
            )
    if any(good in lowered for good in ALLOWED_LICENCES):
        return text
    if allow_unlicensed:
        return text
    raise ExternalizeError(
        f"{source}: licence {text!r} is not on the allow-list "
        f"({', '.join(ALLOWED_LICENCES)}). Refusing rather than assuming it is fine."
    )


def _resample(ir: np.ndarray, sr_in: int, sr_out: int, *, source: str) -> np.ndarray:
    if int(sr_in) == int(sr_out):
        return np.asarray(ir, dtype=np.float64)
    from fractions import Fraction

    from scipy.signal import resample_poly

    ratio = Fraction(int(sr_out), int(sr_in))
    if ratio.numerator > 2000 or ratio.denominator > 2000:
        raise ExternalizeError(
            f"{source}: {sr_in} Hz to {sr_out} Hz is too far apart for a polyphase resample"
        )
    return np.asarray(
        resample_poly(np.asarray(ir, dtype=np.float64), ratio.numerator, ratio.denominator),
        dtype=np.float64,
    )


# --------------------------------------------------------------------------- SOFA
def _load_sofa(path: Path, sr: int | None, allow_unlicensed: bool) -> BRIR:
    try:
        import h5py
    except ImportError as exc:  # pragma: no cover - h5py is installed in the dev venv
        raise ExternalizeError(
            "reading a .sofa file needs h5py (BSD-3): pip install h5py. Nothing GPL is involved; "
            "libmysofa is not required."
        ) from exc

    with h5py.File(str(path), "r") as fh:
        if "Data.IR" not in fh:
            raise ExternalizeError(f"{path}: no Data.IR — this is not an AES69 SOFA file")
        ir = np.asarray(fh["Data.IR"][()], dtype=np.float64)
        if ir.ndim != 3 or ir.shape[1] != 2:
            raise ExternalizeError(
                f"{path}: Data.IR has shape {ir.shape}; expected (measurements, 2 ears, taps)"
            )
        native_sr = int(np.asarray(fh["Data.SamplingRate"][()]).ravel()[0])
        positions = np.asarray(fh["SourcePosition"][()], dtype=np.float64)
        units = fh["SourcePosition"].attrs.get("Type", "spherical")
        if isinstance(units, bytes):
            units = units.decode()
        licence = ""
        for key in ("License", "LicenseNote", "licence", "LICENSE"):
            if key in fh.attrs:
                value = fh.attrs[key]
                licence = value.decode() if isinstance(value, bytes) else str(value)
                break
        title = str(fh.attrs.get("Title", path.stem))
        if isinstance(fh.attrs.get("Title", b""), bytes):
            title = fh.attrs["Title"].decode()

    if "spherical" not in str(units).lower():
        raise ExternalizeError(
            f"{path}: SourcePosition is {units!r}; only spherical (azimuth, elevation) is read"
        )
    licence = _check_licence(licence, source=str(path), allow_unlicensed=allow_unlicensed)

    target = 30.0
    azimuth = positions[:, 0]
    elevation = positions[:, 1]
    # Nearest measured direction to a ±30° speaker, and the mirror for the other side.
    near = np.abs(((azimuth - target + 180.0) % 360.0) - 180.0) + 0.25 * np.abs(elevation)
    left_m = int(np.argmin(near))
    mirror = np.abs(((azimuth + target + 180.0) % 360.0) - 180.0) + 0.25 * np.abs(elevation)
    right_m = int(np.argmin(mirror))

    out_sr = int(sr or native_sr)
    h_ll = _resample(ir[left_m, 0], native_sr, out_sr, source=str(path))
    h_lr = _resample(ir[left_m, 1], native_sr, out_sr, source=str(path))
    h_rl = _resample(ir[right_m, 0], native_sr, out_sr, source=str(path))
    h_rr = _resample(ir[right_m, 1], native_sr, out_sr, source=str(path))
    return BRIR(
        name=title,
        h_ll=h_ll,
        h_lr=h_lr,
        h_rl=h_rl,
        h_rr=h_rr,
        sr=out_sr,
        licence=licence,
        source=str(path),
        azimuth_deg=float(azimuth[left_m]),
    )


# --------------------------------------------------------------------------- directory
def _load_dir(path: Path, sr: int | None, allow_unlicensed: bool) -> BRIR:
    manifest_path = path / "brir.json"
    if not manifest_path.is_file():
        raise ExternalizeError(
            f"{path}: no brir.json. A BRIR directory needs a manifest naming its impulse "
            f"responses and its licence — see docs/headphones.md."
        )
    try:
        manifest = json.loads(manifest_path.read_text())
    except json.JSONDecodeError as exc:
        raise ExternalizeError(f"{manifest_path}: not valid JSON: {exc}") from exc

    licence = _check_licence(
        str(manifest.get("licence", "")), source=str(manifest_path),
        allow_unlicensed=allow_unlicensed,
    )
    import soundfile as sf

    native_rates: list[int] = []

    def read(key: str) -> np.ndarray:
        rel = manifest.get(key)
        if not rel:
            raise ExternalizeError(f"{manifest_path}: no {key!r} entry")
        p = (path / rel).expanduser()
        if not p.is_file():
            raise ExternalizeError(f"{manifest_path}: {key} points at a missing file: {p}")
        data, native = sf.read(str(p), dtype="float64", always_2d=True)
        if data.shape[1] != 1:
            raise ExternalizeError(f"{p}: an impulse response must be mono")
        native_rates.append(int(native))
        return _resample(data[:, 0], int(native), int(sr or native), source=str(p))

    if "h_ll" in manifest:
        h_ll, h_lr = read("h_ll"), read("h_lr")
        h_rl, h_rr = read("h_rl"), read("h_rr")
    else:
        # Two files: ipsilateral only. The contralateral taps are taken as the same impulse at
        # reduced level with the ITD removed — an approximation, and the manifest has to say so.
        h_ll = read("ipsilateral_left")
        h_rr = read("ipsilateral_right")
        shadow = float(manifest.get("contralateral_shadow_db", -6.0))
        g = 10.0 ** (shadow / 20.0)
        h_lr = np.asarray(h_ll, dtype=np.float64) * g
        h_rl = np.asarray(h_rr, dtype=np.float64) * g

    # The caller's rate wins, then the file's actual rate, then the manifest, then a default. The
    # manifest is metadata about the directory; it is not authority over what the render needs,
    # and a manifest that disagrees with its own files must not win over either.
    sr_out = int(sr or (native_rates[0] if native_rates else 0) or manifest.get("sr") or 48000)
    return BRIR(
        name=str(manifest.get("name", path.name)),
        h_ll=h_ll,
        h_lr=h_lr,
        h_rl=h_rl,
        h_rr=h_rr,
        sr=sr_out,
        licence=licence,
        source=str(path),
        azimuth_deg=float(manifest.get("azimuth_deg", 30.0)),
    )


def load_brir(path: str | Path, *, sr: int | None = None,
              allow_unlicensed: bool = False) -> BRIR:
    """Load a ``.sofa`` file or a BRIR directory. Refuses an unusable licence."""
    p = Path(path).expanduser()
    if p.is_dir():
        return _load_dir(p, sr, allow_unlicensed)
    if not p.is_file():
        raise ExternalizeError(f"no such BRIR: {p}")
    if p.suffix.lower() == ".sofa":
        return _load_sofa(p, sr, allow_unlicensed)
    raise ExternalizeError(
        f"{p}: unsupported BRIR format {p.suffix!r}. Use a .sofa file or a directory with a "
        f"brir.json manifest."
    )


# --------------------------------------------------------------------------- stage
class Externalizer:
    """2x2 convolution with a BRIR, 100% wet. Whole-buffer: it has to read the whole file."""

    whole_buffer = True

    def __init__(self, brir: BRIR) -> None:
        self.brir = brir
        self.sr = brir.sr
        self._prepared = False

    def prepare(self, sr: int, channels: int = 2) -> None:
        if channels != 2:
            raise ValueError(f"externalization is stereo; got {channels} channels")
        if int(sr) != int(self.brir.sr):
            # load_brir was told a rate; if the engine runs at another one, convert here rather
            # than silently convolving at the wrong rate (which would shift every angle).
            b = self.brir
            self.brir = BRIR(
                name=b.name,
                h_ll=_resample(b.h_ll, b.sr, sr, source=b.source),
                h_lr=_resample(b.h_lr, b.sr, sr, source=b.source),
                h_rl=_resample(b.h_rl, b.sr, sr, source=b.source),
                h_rr=_resample(b.h_rr, b.sr, sr, source=b.source),
                sr=int(sr),
                licence=b.licence,
                source=b.source,
                azimuth_deg=b.azimuth_deg,
            )
        self.sr = int(sr)
        self._prepared = True

    def tail_frames(self) -> int:
        return self.brir.taps - 1

    def process(self, x: np.ndarray) -> np.ndarray:
        from scipy.signal import fftconvolve

        y = np.asarray(x, dtype=np.float64)
        if y.ndim == 1:
            y = y[:, None]
        if y.shape[1] != 2:
            raise ValueError(f"externalization needs stereo input, got {y.shape[1]} channels")
        b = self.brir
        left, right = y[:, 0], y[:, 1]
        out_l = fftconvolve(left, b.h_ll) + fftconvolve(right, b.h_rl)
        out_r = fftconvolve(left, b.h_lr) + fftconvolve(right, b.h_rr)
        n = y.shape[0]
        out = np.stack([out_l[:n], out_r[:n]], axis=1)
        return np.asarray(out, dtype=np.float32)

    def as_dict(self) -> dict:
        return self.brir.as_dict()
