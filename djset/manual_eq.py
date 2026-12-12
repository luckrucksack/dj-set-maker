"""Ten bands of taste — a manual graphic EQ that sits *after* the measured correction.

Two different objects, deliberately kept apart:

* **Correction** is parametric and profile-driven. It is a claim about the headphone, it comes from
  a measurement somebody published, and its bands are wherever the error is — 67 Hz, 304 Hz,
  6509 Hz, unevenly spaced. You do not dial it by ear.
* **The ten-band is taste.** Fixed octave centres from 31.5 Hz to 16 kHz, one slider each, and no
  claim about anything except that you wanted more or less of that octave on this track.

Stacking them naively is what makes mush, so the composition is fixed rather than free: correction
first, manual second, and the report keeps the two curves separable. The cascade is linear, so the
order is not load-bearing mathematically — it is load-bearing for the *report*, which has to be able
to say "the profile asked for +3.8 dB at 304 Hz and you added +2 dB at 250 Hz, and together that is
+5.1 dB, which is why the limiter engaged".

**The honest number is the headroom.** A graphic EQ is the easiest way in this whole tool to push a
render into clipping, because every slider only adds. So the composite boost is summed, the largest
one is reported in dB, and the render says how much of the available headroom that consumed — before
it decides whether to trim or to limit.

**The top band sits above the fit limit, and that is the honest thing to say about it.** AutoEq
fits a correction up to 10 kHz and averages above it, because a headphone's response up there
depends on pinna and ear-canal shape that differs per person (the sources are quoted in
`catalogue.FIT_LIMIT_HZ`). The 16 kHz slider is a taste control in that averaged region — which is
exactly what the manual EQ is for, and 31.5 Hz-16 kHz is the classic octave layout Chris asked for.
What it is not is a correction, and `band_reach` reports how much of each band's effect lands above
the fit limit so a slider that is mostly taste says so with a number instead of implying precision.
An earlier version of this paragraph claimed Apple's AAC low-passes near 16 kHz and that the band
was therefore nearly a placebo; the codec claim was measured false at 256 kbps
(`bench/aac_bandwidth.py`).
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from djset.headphones import (
    HeadphoneProfile,
    ParametricSet,
    Settings,
    render,
    render_file,
)
from djset.headphones.autoeq import FilterSpec
from djset.headphones.filters import cascade_db, design_correction

__all__ = [
    "BANDS_HZ",
    "BAND_LABELS",
    "ManualEQ",
    "ManualEQError",
    "compose",
    "composite_curve",
    "headroom",
    "render_manual",
    "render_manual_file",
]

#: The ten octave centres. ISO-ish, and the same set every hardware graphic EQ ships.
BANDS_HZ: tuple[float, ...] = (
    31.5,
    63.0,
    125.0,
    250.0,
    500.0,
    1000.0,
    2000.0,
    4000.0,
    8000.0,
    16000.0,
)

BAND_LABELS: tuple[str, ...] = (
    "31.5", "63", "125", "250", "500", "1k", "2k", "4k", "8k", "16k",
)

#: Q for one-octave spacing: adjacent centres overlap at their -3 dB points and no further, so
#: moving one slider barely touches its neighbour. Narrower Q gives a comb of notches with holes
#: between them; wider turns ten sliders into one smooth tilt.
OCTAVE_Q = 1.4142135623730951

class ManualEQError(ValueError):
    """The manual EQ was given something it cannot interpret."""


@dataclass(frozen=True)
class ManualEQ:
    """Ten gains in dB, one per octave band. Flat by default, which is a true bypass."""

    gains_db: tuple[float, ...] = (0.0,) * 10
    preamp_db: float = 0.0

    def __post_init__(self) -> None:
        if len(self.gains_db) != len(BANDS_HZ):
            raise ManualEQError(
                f"the graphic EQ has {len(BANDS_HZ)} bands ({', '.join(BAND_LABELS)}); "
                f"got {len(self.gains_db)} values"
            )
        for label, g in zip(BAND_LABELS, self.gains_db):
            if not -24.0 <= float(g) <= 24.0:
                raise ManualEQError(
                    f"band {label}: {g:+.1f} dB is outside the ±24 dB a graphic EQ band is "
                    f"allowed. If it needs more than that, it is a correction, not a taste."
                )

    # ---------------------------------------------------------------- constructors
    @classmethod
    def flat(cls) -> "ManualEQ":
        return cls()

    @classmethod
    def from_list(cls, values) -> "ManualEQ":
        try:
            gains = tuple(float(v) for v in values)
        except (TypeError, ValueError) as exc:
            raise ManualEQError(f"gains must be numbers: {exc}") from exc
        return cls(gains_db=gains)

    @classmethod
    def from_string(cls, text: str) -> "ManualEQ":
        """``"+3,-2,0,0,1,0,0,-1,0,0"`` — the way somebody would type it."""
        parts = [p.strip() for p in text.replace(";", ",").split(",") if p.strip()]
        if not parts:
            raise ManualEQError("no gains in that string")
        return cls.from_list(parts)

    @classmethod
    def from_dict(cls, data: dict) -> "ManualEQ":
        """Accept ``{"250": 2, "2k": -1}`` as well as a full list — a sparse sketch is a taste."""
        if "gains_db" in data:
            return cls(
                gains_db=tuple(float(v) for v in data["gains_db"]),
                preamp_db=float(data.get("preamp_db", 0.0)),
            )
        gains = [0.0] * len(BANDS_HZ)
        for key, value in data.items():
            label = str(key).strip().lower().replace("hz", "")
            match = None
            for i, (centre, lbl) in enumerate(zip(BANDS_HZ, BAND_LABELS)):
                if label in (lbl.lower(), f"{centre:g}"):
                    match = i
                    break
            if match is None:
                raise ManualEQError(
                    f"unknown band {key!r}; bands are {', '.join(BAND_LABELS)} (or their Hz values)"
                )
            gains[match] = float(value)
        return cls(gains_db=tuple(gains))

    # ---------------------------------------------------------------- shape
    @property
    def is_flat(self) -> bool:
        return all(g == 0.0 for g in self.gains_db) and self.preamp_db == 0.0

    @property
    def max_boost_db(self) -> float:
        return max(0.0, max(self.gains_db))

    @property
    def max_cut_db(self) -> float:
        return min(0.0, min(self.gains_db))

    def moved(self) -> list[tuple[str, float]]:
        """The bands the user actually touched, in order — what the report should name."""
        return [(lbl, g) for lbl, g in zip(BAND_LABELS, self.gains_db) if g != 0.0]

    def bands(self) -> tuple[FilterSpec, ...]:
        """The ten bands as biquad specs, in the same vocabulary the correction uses."""
        return tuple(
            FilterSpec(kind="PK", fc=fc, gain_db=float(g), q=OCTAVE_Q, index=i + 1)
            for i, (fc, g) in enumerate(zip(BANDS_HZ, self.gains_db))
        )

    def parametric(self, source: str = "manual") -> ParametricSet:
        return ParametricSet(
            preamp_db=self.preamp_db,
            filters=self.bands(),
            source=source,
        )

    # ---------------------------------------------------------------- response
    def curve_db(self, freqs, sample_rate: int = 44100) -> np.ndarray:
        """This EQ's own response, preamp excluded, so it can be added to another curve."""
        design = design_correction(self.parametric(), sample_rate, band_hz=20000.0)
        if design.sos is None:
            return np.zeros(len(np.atleast_1d(freqs)))
        return cascade_db(design.sos, np.atleast_1d(freqs), sample_rate)

    def gain_at(self, hz: float, sample_rate: int = 44100) -> float:
        return float(self.curve_db([hz], sample_rate)[0])

    def as_dict(self) -> dict:
        return {
            "bands_hz": list(BANDS_HZ),
            "labels": list(BAND_LABELS),
            "gains_db": [float(g) for g in self.gains_db],
            "moved": {lbl: float(g) for lbl, g in self.moved()},
            "preamp_db": float(self.preamp_db),
            "q": OCTAVE_Q,
            "max_boost_db": float(self.max_boost_db),
            "max_cut_db": float(self.max_cut_db),
            "flat": self.is_flat,
        }


# --------------------------------------------------------------------------- composition
def compose(
    profile: HeadphoneProfile,
    eq: ManualEQ,
    *,
    band_hz: float | None = None,
) -> HeadphoneProfile:
    """Correction first, manual second, as one profile the engine can render.

    They stay separate objects; this only hands the engine the cascade. The returned profile
    records the split in ``notes`` so a report can still tell you which band came from where, and
    its preamp is the sum of the two preamps — the manual EQ's own headroom request, on top of the
    correction's.
    """
    if eq.is_flat:
        return profile
    combined = ParametricSet(
        preamp_db=float(profile.parametric.preamp_db) + float(eq.preamp_db),
        filters=tuple(profile.parametric.filters) + eq.bands(),
        source=f"{profile.parametric.source} + manual",
    )
    moved = ", ".join(f"{lbl} {g:+.1f}" for lbl, g in eq.moved()) or "none"
    return replace(
        profile,
        parametric=combined,
        band_hz=float(profile.band_hz if band_hz is None else band_hz),
        notes=f"{profile.notes} | manual: {moved}".strip(" |"),
    )


def composite_curve(
    profile: HeadphoneProfile,
    eq: ManualEQ,
    freqs,
    sample_rate: int = 44100,
) -> dict:
    """The three curves, separately and summed, with the preamp folded in once.

    This is the number a person actually wants to look at: not "the profile says -5.1 dB at 8.99
    kHz" and not "you put +3 on the 8k slider", but what the two of them do together at 8 kHz.
    """
    grid = np.atleast_1d(np.asarray(freqs, dtype=float))
    correction = design_correction(profile.parametric, sample_rate, band_hz=profile.band_hz)
    corr = (
        np.zeros(len(grid))
        if correction.sos is None
        else cascade_db(correction.sos, grid, sample_rate)
    )
    manual = eq.curve_db(grid, sample_rate)
    preamp = float(correction.preamp_db) + float(eq.preamp_db)
    return {
        "freqs_hz": [float(f) for f in grid],
        "correction_db": [float(v) for v in corr],
        "manual_db": [float(v) for v in manual],
        "summed_db": [float(v) for v in corr + manual + preamp],
        "preamp_db": preamp,
        "peak_boost_db": float(np.max(corr + manual + preamp)),
        "peak_boost_hz": float(grid[int(np.argmax(corr + manual + preamp))]),
    }


def headroom(profile: HeadphoneProfile, eq: ManualEQ, sample_rate: int = 44100) -> dict:
    """How much headroom the composite asks for, as a number, before any audio is involved.

    ``needed_db`` is the largest composite boost above 0 dB. If the material has less than that,
    the correction will consume all of it and the render will say so — this function lets the UI
    warn *before* a render is started rather than after.
    """
    grid = np.asarray(
        [20.0, 25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0,
         315.0, 400.0, 500.0, 630.0, 800.0, 1000.0, 1250.0, 1600.0, 2000.0, 2500.0,
         3150.0, 4000.0, 5000.0, 6300.0, 8000.0, 10000.0, 12500.0, 16000.0, 20000.0],
        dtype=float,
    )
    curve = composite_curve(profile, eq, grid, sample_rate)
    peak = curve["peak_boost_db"]
    return {
        "needed_db": float(max(0.0, peak)),
        "at_hz": curve["peak_boost_hz"],
        "correction_peak_db": float(max(0.0, max(curve["correction_db"]))),
        "manual_peak_db": float(max(0.0, max(curve["manual_db"]))),
        "preamp_db": curve["preamp_db"],
    }


# --------------------------------------------------------------------------- what the band can do
def band_reach(
    profile: HeadphoneProfile, eq: ManualEQ, sample_rate: int = 44100
) -> list[dict]:
    """Per band: what it does, and how much of that lands where the correction is a fit.

    The fit limit is AutoEq's 10 kHz and it applies to every profile, wired or not — it is a
    property of the measurement, not of the link (see `catalogue.FIT_LIMIT_HZ`). So the interesting
    row is the 16 kHz band on any profile: above the limit the correction is an average rather than
    a fit, which makes the top slider taste rather than correction. This reports the fraction of
    *that band's own* effect that lands below the limit, so a slider that is mostly taste says so
    with a number.

    Measured per band, not on the summed EQ: with all ten bands summed, the 16 kHz band's skirt
    sits under the 8 kHz band's and every row reads high. The grid stops at Nyquist, because a
    biquad's response above Nyquist is an alias rather than a frequency.
    """
    limit = float(profile.band_hz)
    nyquist = sample_rate / 2.0
    rows: list[dict] = []
    for index, (label, centre, gain) in enumerate(zip(BAND_LABELS, BANDS_HZ, eq.gains_db)):
        row = {"band": label, "hz": centre, "gain_db": float(gain)}
        # This band alone: one slider, one biquad, no neighbours.
        solo = ManualEQ(gains_db=tuple(gain if i == index else 0.0 for i in range(len(BANDS_HZ))))
        low = max(20.0, centre / 4.0)
        high = min(nyquist, centre * 4.0)
        grid = np.geomspace(low, high, 600)
        weight = np.abs(10.0 ** (solo.curve_db(grid, sample_rate) / 20.0) - 1.0)
        total = float(weight.sum())
        fitted = 1.0 - (float(weight[grid > limit].sum()) / total if total > 0 else 0.0)
        row["fitted"] = round(float(fitted), 3)
        row["note"] = ""
        if fitted < 0.85:
            row["note"] = (
                f"{fitted:.0%} of this band's effect sits below the {limit / 1000:.0f} kHz fit "
                f"limit; the rest is in the region AutoEq averages rather than fits, where the "
                f"response depends on your own ear — taste, not correction"
            )
        rows.append(row)
    return rows


# --------------------------------------------------------------------------- render
@dataclass(frozen=True)
class ManualResult:
    """One render with both curves kept apart: the engine's report plus the manual section."""

    audio: np.ndarray
    report: object
    manual: dict

    def as_dict(self) -> dict:
        data = dict(self.report.as_dict())
        data["manual"] = self.manual
        return data


def render_manual(
    audio: np.ndarray,
    sr: int,
    *,
    profile: HeadphoneProfile,
    eq: ManualEQ,
    settings: Settings | None = None,
    band_hz: float | None = None,
) -> ManualResult:
    """Correction, then the ten-band, then the engine's re-pin — with both curves in the report."""
    base = settings or Settings()
    merged = compose(profile, eq, band_hz=band_hz)
    result = render(audio, sr, replace(base, profile=merged.name), profile=merged)
    return ManualResult(
        audio=result.audio,
        report=result.report,
        manual=_manual_block(profile, eq, sr),
    )


def render_manual_file(
    source: str | Path,
    destination: str | Path,
    *,
    profile: HeadphoneProfile,
    eq: ManualEQ,
    settings: Settings | None = None,
    sr: int | None = None,
    fmt: str = "wav24",
    band_hz: float | None = None,
) -> ManualResult:
    """File in, file out, through the same decode and export path the rest of the tool uses.

    A bypass hands the job to the engine's own bypass, because a bypass ignores the profile — it
    is a byte copy of the source, and a manual EQ applied to the control arm would not be a
    control arm.
    """
    import soundfile as sf

    from djset.decode import _probe_sr, decode_audio
    from djset.effects.engine import write_audio
    from djset.headphones import render_file

    base = settings or Settings()
    src = Path(source).expanduser()
    if not src.is_file():
        raise FileNotFoundError(f"no such audio file: {src}")
    dst = Path(destination).expanduser()
    dst.parent.mkdir(parents=True, exist_ok=True)

    if base.bypass:
        report = render_file(src, dst, base, sr=sr, fmt=fmt)
        return ManualResult(
            audio=np.empty(0, dtype=np.float32),
            report=report,
            manual=_manual_block(profile, eq, sr or 44100),
        )

    rate = int(sr) if sr else (_probe_sr(src) or 44100)
    audio = decode_audio(src, rate, channels=2)
    result = render_manual(
        audio, rate, profile=profile, eq=eq, settings=base, band_hz=band_hz
    )
    write_audio(result.audio, rate, dst, fmt=fmt, project_id=f"hp-{profile.name}")

    read_back, read_sr = sf.read(str(dst), dtype="float32", always_2d=True)
    from djset.headphones.report import levels

    verified = levels(read_back, read_sr)
    report = replace(
        result.report,
        source=str(src),
        output=str(dst),
        warnings=tuple(result.report.warnings)
        + (
            f"read back: {verified['lufs']:.2f} LUFS, {verified['true_peak_db']:.2f} dBTP, "
            f"{verified['clipped']} clipped samples",
        ),
    )
    return ManualResult(audio=result.audio, report=report, manual=result.manual)


def _manual_block(profile: HeadphoneProfile, eq: ManualEQ, sr: int) -> dict:
    grid = [20.0, 31.5, 63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0, 20000.0]
    return {
        "eq": eq.as_dict(),
        "composite": composite_curve(profile, eq, grid, sr),
        "headroom": headroom(profile, eq, sr),
        "bands": band_reach(profile, eq, sr),
        "honesty": _honesty(profile, eq),
    }


def _honesty(profile: HeadphoneProfile, eq: ManualEQ) -> list[str]:
    """What the numbers do not say by themselves. Nothing here is a codec warning."""
    out: list[str] = []
    top = eq.gains_db[-1]
    if top != 0.0:
        out.append(
            f"the 16 kHz band is set to {top:+.1f} dB, and 16 kHz is above the "
            f"{profile.band_hz / 1000:.0f} kHz fit limit: it is a taste setting in the region "
            f"AutoEq averages rather than fits, not a correction."
        )
    if eq.max_boost_db > 6.0:
        out.append(
            f"the largest manual boost is {eq.max_boost_db:+.1f} dB on top of the correction's "
            f"own peaks; that is the band most likely to consume headroom."
        )
    return out


# --------------------------------------------------------------------------- CLI
def _parse_gains(text: str | None) -> ManualEQ:
    if not text:
        return ManualEQ.flat()
    if Path(text).expanduser().is_file():
        return ManualEQ.from_dict(json.loads(Path(text).expanduser().read_text()))
    return ManualEQ.from_string(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m djset.manual_eq",
        description="Ten bands of manual taste on top of a measured headphone correction.",
    )
    ap.add_argument("source", metavar="IN")
    ap.add_argument("destination", metavar="OUT")
    ap.add_argument("--profile", "-p", default="beats-studio-pro")
    ap.add_argument("--gains", "-g", default=None,
                    help='ten dB values, e.g. "+3,-2,0,0,1,0,0,-1,0,0" (or a JSON file)')
    ap.add_argument("--preamp", type=float, default=0.0)
    ap.add_argument("--band", type=float, default=None, help="override the profile's usable band")
    ap.add_argument("--crossfeed", default="bs2b")
    ap.add_argument("--bypass", action="store_true")
    # The same connection question the correction path asks, because this path applies a
    # correction too: a Bluetooth curve is not a measurement of the USB-C path, and a manual band
    # on top of a wrong curve is a wrong curve with taste applied.
    ap.add_argument("--connection", default="auto", metavar="PATH",
                    help="bluetooth | usb-c | analog-3.5mm | auto (ask the OS)")
    ap.add_argument("--usb-profile", default=None, metavar="NAME",
                    help="the earcup's USB DSP profile; the host cannot read it")
    ap.add_argument("--anc", default=None, metavar="STATE")
    ap.add_argument("--accept-unmeasured", action="store_true")
    ap.add_argument("--fmt", default="wav24")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--report", default=None, metavar="JSON")
    args = ap.parse_args(argv)

    eq = _parse_gains(args.gains)
    if args.preamp:
        eq = replace(eq, preamp_db=args.preamp)

    from djset.headphones import load_profile

    profile = load_profile(args.profile)
    connection = args.connection
    if connection in (None, "auto"):
        from djset.headphones import detect

        found = detect()
        connection = found.connection if found is not None else None
    settings = Settings(
        profile=profile.name, crossfeed=args.crossfeed, bypass=args.bypass, band_hz=args.band,
        connection=connection, usb_profile=args.usb_profile, anc=args.anc,
        accept_unmeasured=args.accept_unmeasured,
    )
    try:
        report = render_manual_file(
            args.source, args.destination, profile=profile, eq=eq, settings=settings, fmt=args.fmt
        )
    except (ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}")
        return 1

    data = report.as_dict()
    if args.report:
        Path(args.report).expanduser().write_text(json.dumps(data, indent=1) + "\n")
    if args.json:
        print(json.dumps(data, indent=1, default=str))
        return 0

    manual = report.manual
    head = manual["headroom"]
    print(f"{profile.display} + ten-band  →  {args.destination}")
    print(f"  correction peak {head['correction_peak_db']:+.2f} dB, "
          f"manual peak {head['manual_peak_db']:+.2f} dB")
    print(f"  composite asks for {head['needed_db']:+.2f} dB of headroom at {head['at_hz']:.0f} Hz")
    if eq.moved():
        print("  moved: " + ", ".join(f"{lbl} {g:+.1f}" for lbl, g in eq.moved()))
    lv = data["levels"]
    print(f"  loudness {lv['lufs_in']:+.2f} → {lv['lufs_out']:+.2f} LUFS, "
          f"true peak {lv['true_peak_in']:+.2f} → {lv['true_peak_out']:+.2f} dBTP")
    for note in manual["honesty"]:
        print(f"  ! {note}")
    for band in manual["bands"]:
        if band.get("note"):
            print(f"  · {band['band']}: {band['note']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
