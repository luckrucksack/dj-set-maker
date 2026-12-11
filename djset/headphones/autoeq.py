"""Read AutoEq's own output formats. No dialect of our own.

AutoEq (github.com/jaakkopasanen/AutoEq, MIT) writes four things per measurement and this
module reads three of them, byte for byte as AutoEq wrote them:

* ``<name> ParametricEQ.txt`` — Equalizer APO parametric format: a ``Preamp:`` line and
  ``Filter N: ON PK Fc 105 Hz Gain 6.2 dB Q 0.70`` lines. This is the cheap, real-time-friendly
  correction.
* ``<name> GraphicEQ.txt`` — ``GraphicEQ: 20 -0.7; 21 -0.9; …``, a 1/24-octave gain curve.
* ``<name> minimum phase 44100Hz.wav`` — the exact correction as a convolution impulse response.

The CSV is read too, but only by the tests: its ``parametric_eq`` column is AutoEq's own
computation of the same filter set, so it is the one independent check that our biquads are the
biquads AutoEq meant. Measured: the cascade here reproduces that column to 0.13 dB worst case,
0.02 dB median, at 44.1 kHz (``tests/unit/test_headphones_autoeq.py``).

Why a strict parser: a filter type this module does not implement would otherwise be dropped
silently and the render would claim a correction it did not apply. Every refusal names the line.
"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "FilterSpec",
    "ParametricSet",
    "GraphicCurve",
    "AutoEqError",
    "parse_parametric_eq",
    "parse_graphic_eq",
    "parse_csv",
    "read_fir",
    "find_parametric",
    "find_graphic",
    "find_fir",
    "find_csv",
]


class AutoEqError(ValueError):
    """A file is not in the format AutoEq writes, or asks for something unimplemented."""


#: Filter types Equalizer APO / AutoEq can emit, and the ones this engine can realise exactly.
#: PK/PEQ = peaking, LS/LSC = low shelf, HS/HSC = high shelf, LP/HP = 12 dB/oct, NO = notch.
#: The rest (all-pass, band-pass, the "Q as bandwidth" variants) are refused rather than
#: approximated: a correction that is 2 dB wrong is worse than one that says it cannot.
SUPPORTED = ("PK", "PEQ", "LS", "LSC", "HS", "HSC", "LP", "HP", "NO")
REFUSED = ("AP", "BP", "BPQ", "LPQ", "HPQ", "LS 6dB", "HS 6dB", "LS 12dB", "HS 12dB")

_LINE = re.compile(
    r"^\s*Filter\s+(?P<index>\d+)\s*:\s*(?P<on>ON|OFF)\s+(?P<kind>[A-Za-z0-9]+)\s+"
    r"Fc\s+(?P<fc>[-+]?\d+(?:\.\d+)?)\s*Hz"
    r"(?:\s+Gain\s+(?P<gain>[-+]?\d+(?:\.\d+)?)\s*dB)?"
    r"(?:\s+(?P<qkind>Q|S|BW)\s+(?P<qval>[-+]?\d+(?:\.\d+)?))?\s*$",
    re.IGNORECASE,
)
_PREAMP = re.compile(r"^\s*Preamp\s*:\s*(?P<db>[-+]?\d+(?:\.\d+)?)\s*dB\s*$", re.IGNORECASE)
_GRAPHIC = re.compile(r"^\s*GraphicEQ\s*:\s*(?P<body>.+)$", re.IGNORECASE)


@dataclass(frozen=True)
class FilterSpec:
    """One biquad, exactly as AutoEq wrote it.

    ``q`` is the RBJ Q. AutoEq writes Q for every filter it emits, and its own biquad code uses
    the RBJ Q-shelf form, so Q is applied as Q and never re-interpreted as a shelf slope. When a
    hand-written Equalizer APO file gives ``S`` (slope) instead, it is converted once, here, with
    the RBJ relation — and ``S=1`` must come out as ``Q=0.707``, which the tests check.
    """

    kind: str          # PK | LS | HS | LP | HP | NO
    fc: float          # Hz
    gain_db: float
    q: float
    index: int = 0
    enabled: bool = True
    line: str = ""

    @property
    def is_shelf(self) -> bool:
        return self.kind in ("LS", "HS")

    @property
    def is_boost(self) -> bool:
        return self.gain_db > 0.0

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "fc_hz": round(self.fc, 3),
            "gain_db": round(self.gain_db, 3),
            "q": round(self.q, 4),
            "enabled": self.enabled,
        }


@dataclass(frozen=True)
class ParametricSet:
    """A preamp plus a list of filters — AutoEq's parametric output, parsed."""

    preamp_db: float
    filters: tuple[FilterSpec, ...]
    source: str = ""

    def __post_init__(self) -> None:
        if not math.isfinite(self.preamp_db):
            raise AutoEqError(f"{self.source}: preamp is not finite: {self.preamp_db!r}")
        if not self.filters:
            raise AutoEqError(f"{self.source}: no filters parsed — is this an AutoEq file?")

    @property
    def active(self) -> tuple[FilterSpec, ...]:
        return tuple(f for f in self.filters if f.enabled)

    def as_dict(self) -> dict:
        return {
            "preamp_db": round(self.preamp_db, 2),
            "filters": [f.as_dict() for f in self.filters],
            "source": self.source,
        }


@dataclass(frozen=True)
class GraphicCurve:
    """A ``GraphicEQ`` line: (frequency, gain_db) points, ascending."""

    points: tuple[tuple[float, float], ...]
    source: str = ""

    def as_dict(self) -> dict:
        return {"points": len(self.points), "source": self.source}


# --------------------------------------------------------------------------- parametric
def parse_parametric_eq(text: str, *, source: str = "<parametric>") -> ParametricSet:
    """Parse Equalizer APO / AutoEq parametric text.

    Refuses with the offending line rather than skipping it: a dropped filter is a correction
    the render would silently not make.
    """
    preamp = 0.0
    filters: list[FilterSpec] = []
    saw_preamp = False

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        m = _PREAMP.match(line)
        if m:
            preamp = float(m.group("db"))
            saw_preamp = True
            continue
        m = _LINE.match(line)
        if not m:
            raise AutoEqError(
                f"{source}: cannot read this line: {raw!r}. Expected 'Preamp: X dB' or "
                f"'Filter N: ON|OFF <type> Fc <Hz> Hz Gain <dB> dB Q <q>'."
            )
        kind = m.group("kind").upper()
        if kind not in SUPPORTED:
            hint = " (refused: not implemented exactly)" if kind in REFUSED else ""
            raise AutoEqError(
                f"{source}: filter type {kind!r}{hint} in {raw!r}. Supported: "
                f"{', '.join(SUPPORTED)}."
            )
        fc = float(m.group("fc"))
        gain = float(m.group("gain")) if m.group("gain") is not None else 0.0
        qkind = (m.group("qkind") or "Q").upper()
        qval = float(m.group("qval")) if m.group("qval") is not None else None
        if qkind == "BW":
            raise AutoEqError(
                f"{source}: bandwidth (BW) is not implemented; write Q instead — AutoEq's own "
                f"output always does. Line: {raw!r}"
            )
        if fc <= 0.0:
            raise AutoEqError(f"{source}: Fc must be positive, got {fc} in {raw!r}")

        canonical = {"PEQ": "PK", "LSC": "LS", "HSC": "HS"}.get(kind, kind)
        if qval is None:
            q = 0.707 if canonical in ("LS", "HS") else 1.0
        elif qkind == "S":
            q = _shelf_slope_to_q(qval, gain, source=source, line=raw)
        else:
            q = qval
        if not 0.05 <= q <= 100.0:
            raise AutoEqError(f"{source}: Q {q:g} is outside 0.05..100 in {raw!r}")

        filters.append(
            FilterSpec(
                kind=canonical,
                fc=fc,
                gain_db=gain,
                q=q,
                index=int(m.group("index")),
                enabled=m.group("on").upper() == "ON",
                line=raw.strip(),
            )
        )

    if not filters:
        raise AutoEqError(f"{source}: no 'Filter N:' lines found")
    if not saw_preamp:
        # AutoEq always writes it. Absent, 0 dB is the only safe reading — and the level is
        # re-pinned downstream anyway, so this is a note, not a failure.
        preamp = 0.0
    return ParametricSet(preamp_db=preamp, filters=tuple(filters), source=source)


def _shelf_slope_to_q(slope: float, gain_db: float, *, source: str, line: str) -> float:
    """RBJ shelf slope S → Q. S=1 gives Q=1/sqrt(2), the Butterworth shelf."""
    if not 0.1 <= slope <= 2.0:
        raise AutoEqError(f"{source}: shelf slope S {slope:g} is outside 0.1..2 in {line!r}")
    a = 10.0 ** (gain_db / 40.0)
    denom = (a + 1.0 / a) * (1.0 / slope - 1.0) + 2.0
    if denom <= 0.0:
        raise AutoEqError(f"{source}: shelf slope S {slope:g} is degenerate at {gain_db:g} dB")
    return 1.0 / math.sqrt(denom)


# --------------------------------------------------------------------------- graphic
def parse_graphic_eq(text: str, *, source: str = "<graphic>") -> GraphicCurve:
    """Parse ``GraphicEQ: 20 -0.7; 21 -0.9; …`` into ascending points."""
    m = _GRAPHIC.search(text)
    if not m:
        raise AutoEqError(f"{source}: no 'GraphicEQ:' line found")
    points: list[tuple[float, float]] = []
    for chunk in m.group("body").split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = chunk.split()
        if len(parts) != 2:
            raise AutoEqError(f"{source}: cannot read GraphicEQ point {chunk!r}")
        f, g = float(parts[0]), float(parts[1])
        if f <= 0.0:
            raise AutoEqError(f"{source}: GraphicEQ frequency must be positive, got {f}")
        points.append((f, g))
    if len(points) < 8:
        raise AutoEqError(f"{source}: only {len(points)} GraphicEQ points; need at least 8")
    points.sort(key=lambda p: p[0])
    return GraphicCurve(points=tuple(points), source=source)


# --------------------------------------------------------------------------- csv
def parse_csv(text: str, *, source: str = "<csv>") -> list[dict[str, float]]:
    """Parse AutoEq's ``<name>.csv``. Numbers only; this is for tests and reporting."""
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "frequency" not in reader.fieldnames:
        raise AutoEqError(f"{source}: no 'frequency' column — is this AutoEq's CSV?")
    rows: list[dict[str, float]] = []
    for raw in reader:
        row: dict[str, float] = {}
        for key, value in raw.items():
            if key is None or value in (None, ""):
                continue
            try:
                row[key] = float(value)
            except ValueError:
                continue
        if "frequency" in row:
            rows.append(row)
    if not rows:
        raise AutoEqError(f"{source}: no numeric rows")
    return rows


# --------------------------------------------------------------------------- fir
def read_fir(path: str | Path) -> tuple[object, int]:
    """Read a mono impulse-response WAV. Returns ``(float64 impulse, sample rate)``.

    AutoEq's FIR files are single-channel and their sample rate is in the file name
    (``… 44100Hz.wav``) *and* in the header. The header wins; the name is only used to check.
    """
    import soundfile as sf

    p = Path(path)
    data, sr = sf.read(str(p), dtype="float64", always_2d=True)
    if data.shape[1] != 1:
        raise AutoEqError(f"{p}: FIR must be mono, got {data.shape[1]} channels")
    ir = data[:, 0]
    if ir.size < 16:
        raise AutoEqError(f"{p}: only {ir.size} taps — that is not an impulse response")
    if not (ir.size & (ir.size - 1)) == 0:
        # AutoEq pads to a power of two. Not fatal, but worth knowing if a tap count looks odd.
        pass
    named = re.search(r"(\d{4,6})\s*Hz", p.name)
    if named and int(named.group(1)) != int(sr):
        raise AutoEqError(
            f"{p}: the file name says {named.group(1)} Hz but the header says {sr} Hz. "
            f"Refusing to guess which one the impulse was designed for."
        )
    return ir, int(sr)


# --------------------------------------------------------------------------- discovery
def _candidates(directory: Path, suffix: str) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.iterdir() if p.is_file() and p.name.endswith(suffix))


def find_parametric(directory: str | Path) -> Path | None:
    """The ``… ParametricEQ.txt`` in an AutoEq measurement directory."""
    found = [p for p in _candidates(Path(directory), "ParametricEQ.txt")]
    return found[0] if found else None


def find_graphic(directory: str | Path) -> Path | None:
    found = _candidates(Path(directory), "GraphicEQ.txt")
    return found[0] if found else None


def find_csv(directory: str | Path) -> Path | None:
    found = _candidates(Path(directory), ".csv")
    return found[0] if found else None


def find_fir(directory: str | Path, sr: int | None = None) -> Path | None:
    """The best FIR for ``sr``: an exact-rate file if there is one, else any (resampled later)."""
    found = _candidates(Path(directory), ".wav")
    if not found:
        return None
    if sr is not None:
        for p in found:
            m = re.search(r"(\d{4,6})\s*Hz", p.name)
            if m and int(m.group(1)) == int(sr):
                return p
    return found[0]
