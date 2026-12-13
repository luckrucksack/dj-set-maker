"""Could a perfect de-reverb fix the beds that bleed? Compute the ceiling before building one.

The claim under test (docs/separation-sota.md 7.16): the voice stranded in a separated bed is *wet*
— reverb tail and doubled takes filed under "other" — so de-reverberating the mix before separation
is the real fix. 7.7 measured an implementation of that and withdrew it, but an implementation
landing under its ceiling is what a correct implementation of a wrong idea looks like (7.15). So the
ceiling has to be computed separately, with no model and no de-reverb anywhere in it.

The instrument lives in ``djset/surgery/wetness.py``; read its module docstring for why the obvious
fit — the probe's own per-bin complex gains, extended across lags — cannot answer this, and why the
fit here is one scalar gain per lag instead. Two numbers decide a record:

    ceiling_db     what a perfect de-reverb could buy, against the record's own target
    null_wet_db    what the identical fit reads against another record's voice, level-matched

A ceiling that does not clear its own null is not a ceiling. Read the wet levels, not the null's
ratio, when the null's lag-0 tap lands at nothing.

``--selftest`` runs three synthetic cases with known answers — half dry plus half delayed 116 ms
(3.01 dB), a pure dry copy (0.00 dB), and half dry plus half reverberated at RT60 0.4 s (~3 dB).
The third is the positive control that matters: the instrument has to see a real room response as a
decaying shoulder, or a record reading no shoulder proves nothing.

    PYTHONPATH= .venv/bin/python bench/de_reverb_ceiling.py --selftest
    PYTHONPATH= .venv/bin/python bench/de_reverb_ceiling.py \\
        --pair mix.wav stem.wav --pair mix2.wav stem2.wav --json out.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from djset.surgery import bleed  # noqa: E402
from djset.surgery.wetness import (  # noqa: E402
    HOP,
    NEG_TAPS,
    N_TAPS,
    analyse,
    scalar_lag_fit,
)


def selftest() -> int:
    """Three cases with known answers. The instrument is fixed before it is pointed at a record."""
    sr = 44100
    rng = np.random.default_rng(7)
    n = sr * 6
    t = np.arange(n) / sr
    f0 = 180.0 + 8.0 * np.sin(2 * np.pi * 4.5 * t)
    phase = 2 * np.pi * np.cumsum(f0) / sr
    src = sum((1.0 / k) * np.sin(k * phase) for k in range(1, 6))
    src = src / np.abs(src).max() * 0.3

    def run(name: str, bed: np.ndarray, expect: str, peak: str = "—") -> None:
        per_tap, _ = scalar_lag_fit(bed, src)
        z = NEG_TAPS
        dry, wet = per_tap[z], per_tap[z + 1 :].sum()
        ceiling = 10 * np.log10((dry + wet) / dry)
        got = int(np.argmax(per_tap[z + 1 :]) + 1)
        profile = [round(float(10 * np.log10(max(per_tap[z + k], 1e-30) / dry)), 1)
                   for k in range(0, 41, 2)]
        print(f"{name}\n  ceiling {ceiling:6.2f} dB  (expect {expect})   "
              f"wet peaks at tap {got:3d} (expect {peak})")
        print(f"  profile dB re dry, every 2 taps (11.6 ms): {profile}")

    d = 20 * HOP
    run("1 · half dry, half delayed 116 ms",
        0.5 * src + 0.5 * np.concatenate([np.zeros(d), src[: n - d]]), "3.01", "20")
    run("2 · pure dry copy", 0.5 * src, "0.00", "0")

    rt60, rlen = 0.4, int(0.4 * sr)
    rir = rng.standard_normal(rlen) * np.exp(-6.9 * np.arange(rlen) / rlen)
    rir[0] = 0.0                       # pure reverb: no direct path in the tail
    rir /= np.sqrt(np.sum(rir**2))
    wet = np.convolve(src, rir)[:n]
    wet *= np.sqrt(np.dot(src, src) / np.dot(wet, wet))
    run("3 · half dry, half reverberated (RT60 0.4 s)", 0.5 * src + 0.5 * wet, "~3.0")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pair", action="append", nargs=2, metavar=("MIX", "STEM"),
                    help="a mix and the stem separated from it; repeatable")
    ap.add_argument("--selftest", action="store_true", help="run the three synthetic cases and stop")
    ap.add_argument("--json", type=Path, help="write the full result here")
    args = ap.parse_args()

    if args.selftest or not args.pair:
        return selftest()

    import soundfile as sf

    pairs = [(Path(m), Path(s)) for m, s in args.pair]
    mixes, stems = [], []
    for m, s in pairs:
        mix, _ = sf.read(str(m), dtype="float32", always_2d=True)
        stem, _ = sf.read(str(s), dtype="float32", always_2d=True)
        mixes.append(mix)
        stems.append(stem)

    out = {}
    for i, (_, s) in enumerate(pairs):
        other = stems[(i + 1) % len(stems)]
        n = min(len(mixes[i]), len(stems[i]))
        bed = mixes[i][:n] - stems[i][:n]
        probe = {
            "bleed_db": round(float(bleed.bleed_margin(bed, stems[i][:n])), 2),
            "chance_db": round(float(bleed.chance_floor(bed, other[:n])), 2),
        }
        probe["margin_db"] = round(probe["chance_db"] - probe["bleed_db"], 2)
        report = analyse(mixes[i], stems[i], other)
        out[s.stem] = {
            "probe": probe,
            "ceiling": {
                "dry_db": report.dry_db,
                "wet_db": report.wet_db,
                "all_db": report.all_db,
                "ceiling_db": report.ceiling_db,
                "null_dry_db": report.null_dry_db,
                "null_wet_db": report.null_wet_db,
                "null_ceiling_db": report.null_ceiling_db,
                "neg_taps_db": list(report.neg_taps_db),
                "wet_by_lag_db": list(report.wet_by_lag_db),
                "hop_ms": report.hop_ms,
                "span_ms": report.span_ms,
            },
        }
        ceil = "n/a" if report.ceiling_db is None else f"{report.ceiling_db:.2f}"
        null = "n/a" if report.null_ceiling_db is None else f"{report.null_ceiling_db:.2f}"
        print(f"{s.stem:12} probe {probe['bleed_db']:+7.2f}  target {probe['margin_db']:5.1f}"
              f"  dry {report.dry_db:+7.2f}  wet {report.wet_db:+7.2f}"
              f"  null-wet {report.null_wet_db:+7.2f}  CEILING {ceil} dB  (null {null})")

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(out, indent=2))
        print(f"wrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
