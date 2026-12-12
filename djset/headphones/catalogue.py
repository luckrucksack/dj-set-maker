"""The vendored catalogue: measured curves, keyed by the gear people actually own.

Two different things wear the same name, and keeping them apart is the whole design:

* **Monitoring correction.** The file is right and the *headphones* are wrong. You correct the
  playback path so what you hear is what is in the file. This is what the standalone app does, and
  it is what the curve is for.
* **Delivery correction.** You want the mix to sound right on one pair of headphones and nowhere
  else. You bake the curve into the render. Useful for a personal listening copy, wrong as a
  master, and it is a flag on the renderer, never a default.

Either way the arithmetic is the same: a preamp and a handful of biquad bands, measured by someone
else, aiming at a target that is a *preference* (oratory1990's Harman-style target) and not a fact.
A correction curve is a good default and a bad religion.

This module is the *catalogue*: it reads ``data/profiles.json`` and answers "which models are
there" and "what are this one's bands". :mod:`djset.headphones.profiles` is the *resolver*, which
turns an entry into a filter set at a given rate and band; :mod:`djset.headphones.chain` is the
engine. A catalogue entry is not yet a correction — it is the data a correction is built from.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA = Path(__file__).with_name("data") / "profiles.json"

#: How far up the spectrum a correction is fitted. The number is AutoEq's, not ours.
#:
#: AutoEq's release notes for 2022-09-18, describing the reworked parametric optimizer: "has limits
#: for Fc, Q and gain value ranges and treats +10 kHz range as average value instead of trying to
#: fix it precisely." The reason is neither the transport nor audibility: above roughly 10 kHz a
#: headphone's measured response is dominated by the shape of the pinna and the ear canal, which
#: differ per person. oratory1990, whose measurements every preset here is built from, says the
#: ~9-10 kHz dip "is caused by the shape of the pinna, it depends strongly on how your exact ear is
#: shaped" and is "very important for localization" — so filling it in for one ear is meaningless.
#: A genuine peak up there is worth fixing; the dip is not.
#:
#: It is therefore a property of the measurement, not of the link: 10 kHz on a wired connection too.
#: An earlier version made it a per-transport cap (16 kHz on Bluetooth AAC) on the theory that AAC
#: truncates near 16 kHz. Measured with Apple's own encoder (bench/aac_bandwidth.py), 256 kbps is
#: flat to 20 kHz — that measurement was right and the conclusion drawn from it was wrong, so no
#: transport cap was ever the standard and 16 kHz was a number invented to fit a story.
#:
#: Filters centred above the limit are dropped rather than left to leak their skirts downward, and
#: the report names them. All 27 shipped profiles already stop at 10 kHz, so this changes no audio:
#: it fixes what the code claims, not what it does.
FIT_LIMIT_HZ = 10000.0

#: Kept as a per-transport mapping because callers look a band up by transport. Every transport now
#: resolves to the same standard fit limit — the key is a lookup, not a claim about the codec.
TRANSPORT_BANDS: dict[str, float] = {
    "bluetooth-aac": FIT_LIMIT_HZ,
    "bluetooth-sbc": FIT_LIMIT_HZ,
    "bluetooth-ldac": FIT_LIMIT_HZ,
    "wired": FIT_LIMIT_HZ,
    "usb-c": FIT_LIMIT_HZ,
}

#: The transport assumed for an entry that does not say. It no longer selects a band — every
#: transport resolves to FIT_LIMIT_HZ — but it is still reported, because it says what the
#: measurement was taken through.
DEFAULT_TRANSPORT = "wired"

#: AutoEq's band kinds, mapped onto the three shapes the EQ code can build.
KIND_MAP = {
    "PK": "peaking",
    "PEQ": "peaking",
    "LS": "low_shelf",
    "LSC": "low_shelf",
    "HS": "high_shelf",
    "HSC": "high_shelf",
}


@dataclass(frozen=True)
class Profile:
    """One catalogue entry: an id, a name, and the bands AutoEq computed for it."""

    id: str
    name: str
    family: str
    source: str
    preamp_db: float
    bands: tuple[dict[str, Any], ...]
    transport: str = DEFAULT_TRANSPORT
    usable_band_hz: float = FIT_LIMIT_HZ
    anc: str = "unstated"
    rig: str = ""
    target: str = ""
    #: Which signal paths this entry has something to say about, and what it says. A key whose
    #: ``measured`` is true is a path the curve is a measurement of; a key whose ``measured`` is
    #: false is a path with no measurement and a ``reason`` attached. ``{"unstated": {...}}`` means
    #: the publisher does not record which path the sweep went over. See :mod:`.modes`.
    connections: dict[str, dict] = field(default_factory=dict)
    #: The selectable DSP profiles a device offers on a path, where the vendor documents them.
    #: Empty for everything that does not have any.
    usb_profiles: tuple[str, ...] = ()

    def as_bands(self) -> list[dict[str, Any]]:
        """The band list the effects EQ module eats, unchanged."""
        return [dict(b) for b in self.bands]

    def module_params(self, *, crossfeed: float = 0.0, width: float = 1.0) -> dict[str, Any]:
        return {
            "model": self.id,
            "crossfeed": float(crossfeed),
            "width": float(width),
        }

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "family": self.family,
            "source": self.source,
            "preamp_db": self.preamp_db,
            "bands": len(self.bands),
            "transport": self.transport,
            "usable_band_hz": self.usable_band_hz,
            "anc": self.anc,
            "rig": self.rig,
            "target": self.target,
            "connections": {
                str(k): {**v, "measured": bool(v.get("measured"))}
                for k, v in self.connections.items()
            },
            "usb_profiles": list(self.usb_profiles),
        }


@lru_cache(maxsize=1)
def _data() -> dict:
    return json.loads(DATA.read_text())


def source() -> dict:
    return _data()["source"]


def target() -> str:
    return _data()["target"]


def dominant_target() -> str:
    """The target most entries are measured against — the scale the catalogue is mostly on.

    Not a "correct" target and not a default to fall back to: it exists so a profile measured on a
    different rig against a different target can say so, by name, in its own report.
    """
    counts: dict[str, int] = {}
    for d in _data()["devices"]:
        t = str(d.get("target", ""))
        if t:
            counts[t] = counts.get(t, 0) + 1
    if not counts:
        return ""
    return max(counts.items(), key=lambda kv: kv[1])[0]


def _transport_for(entry: dict) -> tuple[str, float]:
    """Transport and usable band for an entry: explicit if given, else derived from ``family``.

    Derivation exists so a catalogue written before the band was a field still gets a sensible
    answer. Every transport now resolves to the standard fit limit, so the band is the same either
    way; what the derivation still decides is the transport label, which records what the
    measurement was taken through.
    """
    family = str(entry.get("family", "")).lower()
    transport = str(entry.get("transport") or "")
    if not transport:
        if "bluetooth" in family:
            transport = "bluetooth-aac"
        elif "usb-c" in family:
            transport = "usb-c"
        else:
            transport = DEFAULT_TRANSPORT
    if entry.get("usable_band_hz") is not None:
        band = float(entry["usable_band_hz"])
    else:
        band = TRANSPORT_BANDS.get(transport, TRANSPORT_BANDS[DEFAULT_TRANSPORT])
    return transport, band


def devices() -> list[Profile]:
    return [
        Profile(
            id=d["id"],
            name=d["name"],
            family=d.get("family", ""),
            source=d.get("source", ""),
            preamp_db=float(d["preamp_db"]),
            bands=tuple(d["bands"]),
            transport=_transport_for(d)[0],
            usable_band_hz=_transport_for(d)[1],
            anc=str(d.get("anc", "unstated")),
            rig=str(d.get("rig", "")),
            # Per device, not per catalogue: 26 entries are oratory1990 on Harman over-ear 2018
            # and one is Rtings on a B&K 5128 against AutoEq's 5128 target. A different rig and a
            # different target put those gains on a different scale, so the target travels with
            # the curve and nothing may average or rank across that line.
            target=str(d.get("target", "")),
            # Every entry carries the connection dimension, even when the answer is "unstated":
            # an absent key would read as "no difference between paths", which is a claim nobody
            # has made. See modes.resolve() for what each shape means.
            connections={
                str(k): dict(v or {}) for k, v in (d.get("connections") or {}).items()
            },
            usb_profiles=tuple(str(x) for x in (d.get("usb_profiles") or ())),
        )
        for d in _data()["devices"]
    ]


def find(query: str) -> Profile:
    """Resolve a device by id, exact name, or the shortest unambiguous fragment of its name.

    The renderer takes a name from a person, so 'h600' should not need a lookup table: an exact id
    or name wins, otherwise a case-insensitive substring, and an ambiguous fragment is an error
    that names the candidates rather than a silent pick.
    """
    q = (query or "").strip()
    if not q:
        raise KeyError("no headphone model given")
    allof = devices()
    for d in allof:
        if q == d.id or q.lower() == d.name.lower():
            return d
    needle = q.lower()
    hits = [d for d in allof if needle in d.name.lower() or needle in d.id]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise KeyError(f"no headphone profile matches {q!r}; try `djset headphones list`")
    raise KeyError(
        f"{q!r} matches {len(hits)} profiles: " + ", ".join(d.name for d in hits[:6])
    )


def find_or_none(query: str) -> Profile | None:
    try:
        return find(query)
    except KeyError:
        return None


def to_filter_specs(profile: Profile):
    """Catalogue bands → the engine's :class:`FilterSpec`, so both halves share one parser.

    This is the seam that makes the two products one product: the catalogue is generated by
    ``fetch.py`` and consumed here without either side knowing about the other's schema.
    """
    from .autoeq import FilterSpec

    specs = []
    for i, band in enumerate(profile.bands, start=1):
        kind = str(band.get("kind", "peaking")).lower()
        canonical = {"peaking": "PK", "low_shelf": "LS", "high_shelf": "HS"}.get(kind)
        if canonical is None:
            raise ValueError(
                f"{profile.name}: catalogue band {i} has kind {kind!r}; the engine can build "
                f"peaking, low_shelf and high_shelf"
            )
        specs.append(
            FilterSpec(
                kind=canonical,
                fc=float(band["freq"]),
                gain_db=float(band["gain_db"]),
                q=float(band.get("q", 0.707)),
                index=i,
                enabled=True,
            )
        )
    return tuple(specs)


def response(profile: Profile, freqs, sample_rate: int = 48000):
    """Analytic magnitude response in dB, so a curve can be shown or tested without rendering.

    Uses the same coefficient builders the renderer uses (``djset.mix.dsp.Biquad``), so a mismatch
    here is a real mismatch in the audio rather than a difference of formula.
    """
    import numpy as np
    from scipy.signal import sosfreqz

    from djset.mix.dsp import Biquad

    biquads = []
    for band in profile.bands:
        kind = band.get("kind", "peaking")
        f, g, q = float(band["freq"]), float(band["gain_db"]), float(band.get("q", 0.707))
        if kind == "low_shelf":
            biquads.append(Biquad.low_shelf(sample_rate, f, g, q))
        elif kind == "high_shelf":
            biquads.append(Biquad.high_shelf(sample_rate, f, g, q))
        else:
            biquads.append(Biquad.peaking(sample_rate, f, g, q))
    f = np.asarray(freqs, dtype=float)
    total = np.full(f.shape, profile.preamp_db, dtype=float)
    for b in biquads:
        w, h = sosfreqz([[b.b0, b.b1, b.b2, 1.0, b.a1, b.a2]], worN=f, fs=sample_rate)
        total += 20.0 * np.log10(np.maximum(np.abs(h), 1e-12))
    return total
