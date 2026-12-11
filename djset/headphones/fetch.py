"""Fetch the headphone correction curves this repo ships, from AutoEq, at build time.

AutoEq (jaakkopasanen/AutoEq, MIT) publishes, for every measurement it holds, a *parametric EQ*
text file: a preamp gain and up to ten biquad bands that flatten the headphone to a target. That
file is the whole input this module needs — no audio, no model, a few hundred bytes per device.

The data is vendored into ``djset/headphones/data/profiles.json`` rather than downloaded at run
time, because a correction curve is a small deterministic artifact and a renderer that reaches the
network mid-render is a renderer that fails on a plane. ``--check`` re-fetches and reports drift;
nothing else here runs during a render.

    python -m djset.headphones.fetch            # write data/profiles.json
    python -m djset.headphones.fetch --check    # compare against AutoEq, change nothing
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from .catalogue import FIT_LIMIT_HZ

RAW = "https://raw.githubusercontent.com/jaakkopasanen/AutoEq/master/results"
DATA = Path(__file__).with_name("data") / "profiles.json"

# The curated set: gear a person actually owns, one entry per model, chosen from the oratory1990
# measurement set because it is the largest single-target collection (every curve here aims at the
# same target, so the profiles are comparable with each other — a set mixed across targets is not).
CURATED: list[tuple[str, str, str]] = [
    # (AutoEq model folder, display name, family note)
    ("Sennheiser HD 600", "Sennheiser HD 600", "open, wired"),
    ("Sennheiser HD 650", "Sennheiser HD 650", "open, wired"),
    ("Sennheiser HD 6XX", "Sennheiser HD 6XX", "open, wired"),
    ("Sennheiser HD 560S", "Sennheiser HD 560S", "open, wired"),
    ("Beyerdynamic DT 770 Pro", "Beyerdynamic DT 770 Pro", "closed, wired"),
    ("Beyerdynamic DT 990 Pro", "Beyerdynamic DT 990 Pro", "open, wired"),
    ("Beyerdynamic DT 1990 (analytic earpads)", "Beyerdynamic DT 1990 (analytic)", "open, wired"),
    ("Audio-Technica ATH-M50x", "Audio-Technica ATH-M50x", "closed, wired"),
    ("AKG K371", "AKG K371", "closed, wired"),
    ("Sony MDR-7506", "Sony MDR-7506", "closed, wired"),
    ("Sony WH-1000XM4", "Sony WH-1000XM4", "closed, bluetooth, ANC"),
    ("Sony WH-1000XM5", "Sony WH-1000XM5", "closed, bluetooth, ANC"),
    ("Bose QuietComfort 45", "Bose QuietComfort 45", "closed, bluetooth, ANC"),
    ("Bose QuietComfort 25", "Bose QuietComfort 25", "closed, wired, ANC"),
    ("Apple AirPods Max", "Apple AirPods Max", "closed, bluetooth, ANC"),
    ("Beats Pro", "Beats Pro", "closed, wired"),
    ("Beats Solo Pro", "Beats Solo Pro", "closed, bluetooth, ANC"),
    ("Beats Studio3 Wireless", "Beats Studio3 Wireless", "closed, bluetooth, ANC"),
    ("Focal Clear", "Focal Clear", "open, wired"),
    ("Focal Elegia", "Focal Elegia", "closed, wired"),
    ("HIFIMAN Sundara (post-2020 earpads)", "HIFIMAN Sundara (post-2020)", "open, wired"),
    ("HIFIMAN Arya", "HIFIMAN Arya", "open, wired"),
    ("Philips SHP9500", "Philips SHP9500", "open, wired"),
    ("Grado SR60x", "Grado SR60x", "open, wired"),
    ("Grado SR325x", "Grado SR325x", "open, wired"),
    ("Moondrop Para", "Moondrop Para", "open, wired"),
    # Chris's own headphone, and the module's default. Not in oratory1990's set: Rtings measured
    # it on a Bruel & Kjaer 5128, and that is the only AutoEq measurement of this model.
    (
        "Beats Studio Pro",
        "Beats Studio Pro",
        "closed, bluetooth, ANC",
        "Rtings/Bruel & Kjaer 5128 over-ear",
    ),
]

# The ANC state a curve was measured in changes the curve, so it is a field rather than a
# footnote — and where the source does not state it, the field says so instead of guessing.
# Rtings measures ANC headphones in both states and AutoEq imported one graph per product; which
# one is not recorded in the AutoEq output, so this entry cannot claim either.
ANC_OVERRIDES: dict[str, str] = {
    "Beats Studio Pro": "unverified",
}

# The target a curve was flattened to is part of what the curve *means*. AutoEq builds its results
# per measurement source and applies that source's own target, so a curve from the 5128 tree and a
# curve from the oratory1990 tree are not measured against the same ideal — they differ by up to
# 12 dB in the treble. Recorded per device so a UI cannot average across them by accident.
ORATORY_TARGET = "oratory1990 (Harman over-ear 2018)"
RIG_TARGETS = {"Rtings": "5128 (AutoEq's Rtings target)"}

_FILTER = re.compile(
    r"Filter\s+\d+:\s+(ON|OFF)\s+(\w+)\s+Fc\s+([\d.]+)\s*Hz\s+Gain\s+(-?[\d.]+)\s*dB\s+Q\s+([\d.]+)"
)
_PREAMP = re.compile(r"Preamp:\s*(-?[\d.]+)\s*dB")

# AutoEq's filter kinds, mapped onto the three shapes this repo's EQ module can build. Anything
# else (LP/HP, notch) is a band we cannot express, and dropping it silently would ship a curve that
# is not the one measured — so it is counted and reported.
KINDS = {"PK": "peaking", "LSC": "low_shelf", "HSC": "high_shelf", "LS": "low_shelf", "HS": "high_shelf"}


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return re.sub(r"-+", "-", s)


def parse_parametric_eq(text: str) -> dict:
    """AutoEq's ParametricEQ.txt -> preamp and bands, refusing anything it cannot express."""
    pre = _PREAMP.search(text)
    if not pre:
        raise ValueError("no 'Preamp:' line — not an AutoEq ParametricEQ file")
    bands, dropped = [], []
    for line in text.splitlines():
        m = _FILTER.search(line)
        if not m:
            continue
        state, kind, freq, gain, q = m.groups()
        if state != "ON":
            continue
        if kind not in KINDS:
            dropped.append(kind)
            continue
        bands.append(
            {
                "kind": KINDS[kind],
                "freq": float(freq),
                "gain_db": float(gain),
                "q": float(q),
            }
        )
    return {"preamp_db": float(pre.group(1)), "bands": bands, "dropped_kinds": dropped}


def fetch_one(model: str, folder: str = "oratory1990/over-ear") -> dict:
    path = f"{folder}/{model}/{model} ParametricEQ.txt"
    url = f"{RAW}/{urllib.parse.quote(path)}"
    with urllib.request.urlopen(url, timeout=30) as fh:
        text = fh.read().decode("utf-8", "replace")
    parsed = parse_parametric_eq(text)
    if parsed["dropped_kinds"]:
        print(f"  ! {model}: dropped unexpressible bands {parsed['dropped_kinds']}", file=sys.stderr)
    return parsed


def build() -> dict:
    devices = []
    for entry in CURATED:
        model, name, family = entry[0], entry[1], entry[2]
        folder = entry[3] if len(entry) > 3 else "oratory1990/over-ear"
        try:
            curve = fetch_one(model, folder)
        except Exception as exc:  # a missing folder must not poison the whole set
            print(f"  ! {model}: {exc}", file=sys.stderr)
            continue
        devices.append(
            {
                "id": slug(name),
                "name": name,
                "family": family,
                "source": f"{folder}/{model}",
                "rig": folder.split("/", 1)[1] if "/" in folder else "",
                "preamp_db": curve["preamp_db"],
                "bands": curve["bands"],
                # The band a correction can honestly reach over the link this headphone is used
                # on. The band is AutoEq's standard fit limit for every device: above it the
                # optimizer averages rather than fits, because pinna and ear-canal shape differ
                # per person. Not a transport property — 256 kbps AAC carries to 20 kHz.
                "transport": "bluetooth-aac" if "bluetooth" in family else "wired",
                "usable_band_hz": FIT_LIMIT_HZ,
                "anc": ANC_OVERRIDES.get(model, "unstated" if "ANC" in family else "n/a"),
                "target": ORATORY_TARGET if folder.startswith("oratory1990/")
                else RIG_TARGETS.get(folder.split("/", 1)[0], "unstated"),
            }
        )
        print(f"  + {name}: {len(curve['bands'])} band(s), preamp {curve['preamp_db']:+.1f} dB")
    return {
        "schema": 1,
        "target": "oratory1990 (Harman over-ear 2018) for 26 entries; 5128 (AutoEq's Rtings "
        "target) for Beats Studio Pro — see each device's 'target'",
        "source": {
            "name": "AutoEq",
            "measurements": "oratory1990, Rtings",
            "url": "https://github.com/jaakkopasanen/AutoEq",
            "licence": "MIT",
            "note": (
                "Parametric EQ curves precomputed by AutoEq. The curves are AutoEq's work under "
                "the MIT licence; the measurements are oratory1990's (26 entries) and Rtings' "
                "(Beats Studio Pro). Each device records the target its curve was flattened to, "
                "because targets are not interchangeable across measurement rigs. Regenerate with "
                "`python -m djset.headphones.fetch`."
            ),
        },
        "devices": devices,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="compare with AutoEq and exit non-zero on drift")
    ap.add_argument("--out", default=str(DATA), help="where to write (default: the packaged data file)")
    args = ap.parse_args(argv)

    fresh = build()
    if args.check:
        if not DATA.exists():
            print("no packaged profiles to check against", file=sys.stderr)
            return 1
        have = json.loads(DATA.read_text())
        before = {d["id"]: d for d in have["devices"]}
        after = {d["id"]: d for d in fresh["devices"]}
        drift = [i for i in after if i not in before or after[i]["bands"] != before[i]["bands"]]
        print(f"{len(after)} device(s) upstream, {len(before)} packaged, {len(drift)} differ")
        for i in drift:
            print(f"  drift: {i}")
        return 1 if drift else 0

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(fresh, indent=1, sort_keys=True) + "\n")
    print(f"wrote {len(fresh['devices'])} device(s) to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
