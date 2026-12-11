"""The effect chain as a value: JSON in, validated object out, JSON back.

A chain is data, not code, for three reasons that each cost something real if broken:

* **It can be saved.** A flavor is a chain with a name. If a chain were a Python call, saving
  one would mean saving a script — unrunnable without the package, unverifiable, and a security
  question every time somebody opens somebody else's preset.
* **It can be diffed and replayed.** The same chain object produces the same audio, so a render
  can record *which* chain made it and a later run can reproduce it byte for byte.
* **It can be taught.** Every parameter has a default, a range and a unit, so "what does this
  do?" has an answer that comes from the same table the validator uses. A parameter that is not
  in the table is not accepted — which is how a typo (`threshhold_db`) becomes an error naming
  the valid keys instead of a module that silently does nothing.

This module is deliberately numpy-free: validation, JSON and the parameter table, nothing else.
The DSP lives in :mod:`djset.effects.modules`.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from djset.errors import UsageError

__all__ = [
    "CHAIN_VERSION",
    "Chain",
    "ChainError",
    "Module",
    "Param",
    "MODULE_SPECS",
    "module_docs",
    "parse_chain",
    "load_chain",
]


class ChainError(UsageError):
    """A chain cannot be built as asked: unknown module, unknown parameter, out of range.

    A ``UsageError`` (exit 1, code ``usage``) because the fix is always the same: change the
    JSON. It is not an internal failure and it is not a decode problem.
    """

    code = "effects-chain"


CHAIN_VERSION = 1


@dataclass(frozen=True)
class Param:
    """One parameter: default, type, range, unit. The single source for validation and help."""

    default: Any
    kind: str = "float"  # float | int | bool | str | enum | bands
    lo: float | None = None
    hi: float | None = None
    choices: tuple[str, ...] = ()
    unit: str = ""
    doc: str = ""
    nullable: bool = False

    def describe(self) -> str:
        if self.kind == "enum":
            shape = "|".join(self.choices)
        elif self.kind == "bool":
            shape = "true|false"
        elif self.kind == "bands":
            shape = "[{kind,freq,gain_db,q}…]"
        elif self.kind in ("float", "int"):
            lo = "" if self.lo is None else f"{self.lo:g}"
            hi = "" if self.hi is None else f"{self.hi:g}"
            shape = f"{lo}..{hi}" if lo or hi else "number"
            if self.unit:
                shape += f" {self.unit}"
        else:
            shape = "text"
        return f"{shape} (default {self.default!r})"


# --------------------------------------------------------------------------- parameter table
# Every module the rack has. Adding a module means adding a row here *and* a class in modules.py;
# the registry test asserts the two sets are equal, so a module cannot exist without a spec.

MODULE_SPECS: dict[str, dict[str, Param]] = {
    "eq": {
        "bands": Param(
            default=[],
            kind="bands",
            doc="list of {kind: peaking|low_shelf|high_shelf, freq, gain_db, q}",
        ),
    },
    "filter": {
        "mode": Param("highpass", kind="enum", choices=("highpass", "lowpass")),
        "freq": Param(80.0, lo=10.0, hi=20000.0, unit="Hz"),
        "q": Param(0.707, lo=0.3, hi=4.0),
        "passes": Param(1, kind="int", lo=1, hi=4, doc="cascaded 12 dB/oct sections"),
    },
    "compress": {
        "threshold_db": Param(-18.0, lo=-60.0, hi=0.0, unit="dBFS"),
        "ratio": Param(3.0, lo=1.0, hi=20.0),
        "attack_ms": Param(8.0, lo=0.1, hi=500.0, unit="ms"),
        "release_ms": Param(120.0, lo=5.0, hi=4000.0, unit="ms"),
        "knee_db": Param(6.0, lo=0.0, hi=24.0, unit="dB"),
        "makeup_db": Param(0.0, lo=-24.0, hi=24.0, unit="dB"),
        "detector": Param("rms", kind="enum", choices=("rms", "peak")),
    },
    "saturate": {
        "drive_db": Param(6.0, lo=0.0, hi=30.0, unit="dB"),
        "mix": Param(1.0, lo=0.0, hi=1.0),
        "mode": Param("tanh", kind="enum", choices=("tanh", "tape", "fold")),
        "tone_hz": Param(9000.0, lo=500.0, hi=20000.0, unit="Hz", doc="tape-mode high cut"),
        "output_db": Param(0.0, lo=-24.0, hi=12.0, unit="dB"),
    },
    "width": {
        "width": Param(1.2, lo=0.0, hi=2.5, doc="side gain; 0 = mono, 1 = untouched"),
        "mono_below_hz": Param(0.0, lo=0.0, hi=500.0, unit="Hz"),
    },
    "headphones": {
        "model": Param(
            "beats-studio-pro",
            kind="str",
            doc="profile id from djset.headphones (see `djset headphones list`); the measured "
                "bands and preamp are applied as measured, never re-normalised",
        ),
        "preamp": Param(
            True,
            kind="bool",
            doc="apply the measurement's own preamp; false lets the master stage absorb it",
        ),
        "crossfeed": Param(
            0.0,
            lo=0.0,
            hi=1.0,
            doc="Bauer crossfeed amount, 0..1; 0 leaves the measurement alone",
        ),
        "width": Param(
            1.0, lo=0.0, hi=2.5, doc="side gain after crossfeed; 0 = mono, 1 = untouched"
        ),
    },
    "autopan": {
        "shape": Param("sine", kind="enum", choices=("sine", "triangle", "pingpong")),
        "rate": Param("1/4", kind="str", doc="beats per cycle ('1/4', '1/2', '1', '1/8') or Hz"),
        "bpm": Param(100.0, lo=40.0, hi=220.0, unit="BPM"),
        "depth": Param(0.8, lo=0.0, hi=1.0),
        "phase": Param(0.0, lo=0.0, hi=1.0, doc="0..1 of one cycle"),
        "width_keep": Param(
            0.0,
            lo=0.0,
            hi=1.0,
            doc="1.0 pans the mono sum and replaces the source image; 0.0 moves the whole "
            "stereo signal and keeps it",
        ),
    },
    "reverb": {
        "decay_s": Param(1.2, lo=0.05, hi=8.0, unit="s"),
        "predelay_ms": Param(15.0, lo=0.0, hi=200.0, unit="ms"),
        "wet": Param(0.2, lo=0.0, hi=1.0),
        "tone_hz": Param(6000.0, lo=500.0, hi=18000.0, unit="Hz"),
        "size": Param(0.5, lo=0.0, hi=1.0, doc="early-reflection density"),
        "seed": Param(0, kind="int", lo=0, hi=2**31 - 1),
    },
    "granular": {
        "grain_ms": Param(90.0, lo=10.0, hi=500.0, unit="ms"),
        "overlap": Param(0.5, lo=0.1, hi=0.9),
        "smear": Param(0.3, lo=0.0, hi=1.0),
        "pitch_spread": Param(0.0, lo=0.0, hi=12.0, unit="semitones"),
        "wet": Param(0.5, lo=0.0, hi=1.0),
    },
    "bitcrush": {
        "bits": Param(10, kind="int", lo=2, hi=16),
        "downsample": Param(2, kind="int", lo=1, hi=32),
        "mix": Param(0.5, lo=0.0, hi=1.0),
    },
    "duck": {
        "depth_db": Param(-6.0, lo=-30.0, hi=0.0, unit="dB"),
        "threshold_db": Param(-24.0, lo=-60.0, hi=0.0, unit="dBFS"),
        "range_db": Param(12.0, lo=1.0, hi=40.0, unit="dB", doc="over-threshold span for full depth"),
        "attack_ms": Param(5.0, lo=0.1, hi=200.0, unit="ms"),
        "release_ms": Param(150.0, lo=5.0, hi=2000.0, unit="ms"),
        "key_hz": Param(120.0, lo=20.0, hi=2000.0, unit="Hz", doc="low band used as the key"),
        "key": Param("self-low", kind="enum", choices=("self-low", "self")),
    },
    "stretch": {
        "rate": Param(1.0, lo=0.25, hi=4.0, doc=">1 faster"),
        "semitones": Param(0.0, lo=-24.0, hi=24.0, unit="st"),
        "keylock": Param(True, kind="bool", doc="false = re-pitch by resampling, like a turntable"),
    },
    "master": {
        "lufs": Param(
            -13.0,
            lo=-24.0,
            hi=-6.0,
            unit="LUFS",
            doc="null disables loudness matching (ceiling only)",
            nullable=True,
        ),
        "max_gr_db": Param(
            3.0,
            lo=0.0,
            hi=12.0,
            unit="dB",
            doc="most gain reduction the limiter may do to reach the loudness target; the gain "
            "stops short of the target instead of squashing",
        ),
        "true_peak_db": Param(-1.0, lo=-6.0, hi=-0.1, unit="dBTP"),
        "limiter": Param(True, kind="bool", doc="engage the lookahead limiter if gain would clip"),
    },
}

MODULE_DOCS: dict[str, str] = {
    "eq": "Biquad EQ: peaking, low-shelf and high-shelf bands in series.",
    "filter": "High-pass or low-pass, 12 dB/oct per pass, up to four passes.",
    "compress": "Feed-forward compressor, soft knee, RMS or peak detector, in dB of gain reduction.",
    "saturate": "tanh / tape (asymmetric + HF loss) / fold waveshaping with a dry-wet blend.",
    "width": "Mid/side width, with an optional mono-below frequency.",
    "headphones": "Correction for one measured headphone, then optional crossfeed and width.",
    "autopan": "Tempo-synced autopan; 'pingpong' is the hard L/R era, not a sine sweep.",
    "reverb": "Convolution reverb with a synthesised, seeded impulse response (deterministic).",
    "granular": "Overlap-add grain smearing with deterministic jitter and per-grain repitch.",
    "bitcrush": "Bit-depth reduction plus sample-and-hold decimation.",
    "duck": "Sidechain-style ducking keyed off the low band of the signal itself.",
    "stretch": "Phase-vocoder time-stretch and pitch-shift (keylock), or re-pitch by resampling.",
    "master": "Loudness match to the target and a true-peak ceiling. Always applied.",
}


def module_docs() -> list[tuple[str, str, dict[str, Param]]]:
    """(name, one-line doc, params) for every module, in table order — the `list` surface."""
    return [(name, MODULE_DOCS.get(name, ""), params) for name, params in MODULE_SPECS.items()]


# --------------------------------------------------------------------------- chain objects
@dataclass(frozen=True)
class Module:
    """One stage: a type and the parameters that were written down (not the defaults)."""

    type: str
    params: Mapping[str, Any]

    def resolved(self) -> dict[str, Any]:
        """Every parameter, defaults filled — what the DSP actually receives."""
        spec = MODULE_SPECS[self.type]
        out = {name: p.default for name, p in spec.items()}
        out.update(self.params)
        return out

    def to_json(self) -> dict[str, Any]:
        return {"type": self.type, **dict(self.params)}


@dataclass(frozen=True)
class Chain:
    """An ordered rack plus its master stage. Immutable; edit by building a new one."""

    modules: tuple[Module, ...] = ()
    name: str | None = None
    description: str = ""
    version: int = CHAIN_VERSION

    # ------------------------------------------------------------------ master
    def master_params(self) -> dict[str, Any]:
        """The master parameters, resolved. Defaults apply even when no master module is given.

        The ceiling is not optional. A chain that forgets to name a master still leaves the rack
        at -1.0 dBTP / -13 LUFS, because the invariant is a property of the product, not of a
        preset somebody remembered to write.
        """
        for module in self.modules:
            if module.type == "master":
                return module.resolved()
        return {name: p.default for name, p in MODULE_SPECS["master"].items()}

    def audio_modules(self) -> tuple[Module, ...]:
        """Everything that touches audio, in order — master excluded (the engine applies it)."""
        return tuple(m for m in self.modules if m.type != "master")

    # ------------------------------------------------------------------ serialisation
    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"version": self.version}
        if self.name:
            out["name"] = self.name
        if self.description:
            out["description"] = self.description
        out["modules"] = [m.to_json() for m in self.modules]
        return out

    def dumps(self) -> str:
        """Canonical JSON: sorted keys, fixed separators, so two equal chains are equal text."""
        return json.dumps(self.to_json(), sort_keys=True, indent=2) + "\n"

    def fingerprint(self) -> str:
        """Short hash of what the chain *does*: modules and master, never the name.

        A flavor's name is a label, not a signal path. Renaming ``tape-bed`` to ``tape-bed-2``
        must not change the fingerprint, or every rename looks like a different sound and the
        render report's chain identity stops meaning anything.
        """
        payload = {"version": self.version, "modules": [m.to_json() for m in self.modules]}
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]

    def with_master(self, **params: Any) -> "Chain":
        """Return a copy whose master stage has ``params`` set (other modules untouched)."""
        modules = [m for m in self.modules if m.type != "master"]
        master = Module("master", dict(params))
        return Chain(tuple(modules) + (master,), name=self.name, description=self.description)


def parse_chain(obj: Mapping[str, Any] | str, *, source: str = "<chain>") -> Chain:
    """Validate a JSON object (or JSON text) into a :class:`Chain`.

    Strict on purpose: an unknown module or parameter is an error, not a warning. A chain that
    silently ignores half its parameters is worse than one that refuses to load, because the
    audio still comes out and the difference is only audible.
    """
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except json.JSONDecodeError as exc:
            raise ChainError(f"{source}: not valid JSON: {exc}") from exc
    if not isinstance(obj, Mapping):
        raise ChainError(f"{source}: a chain is a JSON object, got {type(obj).__name__}")

    version = obj.get("version", CHAIN_VERSION)
    if int(version) != CHAIN_VERSION:
        raise ChainError(f"{source}: chain version {version!r} is not {CHAIN_VERSION}")

    raw_modules = obj.get("modules", [])
    if not isinstance(raw_modules, list):
        raise ChainError(f"{source}: 'modules' must be a list")

    modules: list[Module] = []
    for index, raw in enumerate(raw_modules):
        modules.append(_parse_module(raw, index, source))

    names = [m.type for m in modules]
    if "master" in names[:-1]:
        raise ChainError(f"{source}: 'master' must be the last module, not at index {names.index('master')}")
    if names.count("master") > 1:
        raise ChainError(f"{source}: 'master' may appear once")

    name = obj.get("name")
    if name is not None and not isinstance(name, str):
        raise ChainError(f"{source}: 'name' must be a string")
    return Chain(tuple(modules), name=name, description=str(obj.get("description", "")))


def _parse_module(raw: Any, index: int, source: str) -> Module:
    if not isinstance(raw, Mapping):
        raise ChainError(f"{source}: module {index} must be an object, got {type(raw).__name__}")
    kind = raw.get("type")
    if not isinstance(kind, str):
        raise ChainError(f"{source}: module {index} has no 'type'")
    if kind not in MODULE_SPECS:
        raise ChainError(
            f"{source}: unknown module type {kind!r}. Valid types: {', '.join(MODULE_SPECS)}"
        )
    spec = MODULE_SPECS[kind]
    # Accept both {"type": "eq", "bands": [...]} and {"type": "eq", "params": {...}}.
    given = dict(raw.get("params", {})) if "params" in raw else {}
    given.update({k: v for k, v in raw.items() if k not in ("type", "params")})

    unknown = [k for k in given if k not in spec]
    if unknown:
        raise ChainError(
            f"{source}: module {index} ({kind}) has no parameter {unknown[0]!r}. "
            f"Valid: {', '.join(spec)}"
        )

    params: dict[str, Any] = {}
    for key, value in given.items():
        params[key] = _coerce(kind, key, value, spec[key], index, source)
    return Module(kind, params)


def _coerce(kind: str, key: str, value: Any, param: Param, index: int, source: str) -> Any:
    where = f"{source}: module {index} ({kind}) {key!r}"
    if value is None and param.nullable:
        return None
    if param.kind == "bool":
        if isinstance(value, bool):
            return value
        raise ChainError(f"{where} must be true or false, got {value!r}")
    if param.kind == "enum":
        if value not in param.choices:
            raise ChainError(f"{where} must be one of {', '.join(param.choices)}, got {value!r}")
        return value
    if param.kind == "str":
        if not isinstance(value, str) or not value:
            raise ChainError(f"{where} must be a non-empty string, got {value!r}")
        return value
    if param.kind == "bands":
        if not isinstance(value, list):
            raise ChainError(f"{where} must be a list of bands")
        return [_coerce_band(b, f"{where}[{i}]") for i, b in enumerate(value)]
    if param.kind == "int":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) != int(value):
            raise ChainError(f"{where} must be an integer, got {value!r}")
        number: float = int(value)
    else:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ChainError(f"{where} must be a number, got {value!r}")
        number = float(value)
        if not math.isfinite(number):
            raise ChainError(f"{where} must be finite, got {value!r}")
    if param.lo is not None and number < param.lo:
        raise ChainError(f"{where} must be >= {param.lo:g}, got {value!r}")
    if param.hi is not None and number > param.hi:
        raise ChainError(f"{where} must be <= {param.hi:g}, got {value!r}")
    return number


_BAND_KINDS = ("peaking", "low_shelf", "high_shelf")


def _coerce_band(band: Any, where: str) -> dict[str, Any]:
    if not isinstance(band, Mapping):
        raise ChainError(f"{where} must be an object")
    unknown = [k for k in band if k not in ("kind", "freq", "gain_db", "q")]
    if unknown:
        raise ChainError(f"{where} has no key {unknown[0]!r}. Valid: kind, freq, gain_db, q")
    kind = band.get("kind", "peaking")
    if kind not in _BAND_KINDS:
        raise ChainError(f"{where}.kind must be one of {', '.join(_BAND_KINDS)}, got {kind!r}")
    freq = float(band.get("freq", 1000.0))
    if not 10.0 <= freq <= 20000.0:
        raise ChainError(f"{where}.freq must be 10..20000 Hz, got {freq:g}")
    gain = float(band.get("gain_db", 0.0))
    if not -24.0 <= gain <= 24.0:
        raise ChainError(f"{where}.gain_db must be -24..24 dB, got {gain:g}")
    q = float(band.get("q", 0.707))
    if not 0.1 <= q <= 10.0:
        raise ChainError(f"{where}.q must be 0.1..10, got {q:g}")
    return {"kind": kind, "freq": freq, "gain_db": gain, "q": q}


def load_chain(path: str | Path) -> Chain:
    """Read a chain from a JSON file. Errors name the file, never a bare traceback."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise ChainError(f"chain file not found: {p}")
    try:
        text = p.read_text()
    except OSError as exc:
        raise ChainError(f"cannot read chain file {p}: {exc}") from exc
    return parse_chain(text, source=str(p))
