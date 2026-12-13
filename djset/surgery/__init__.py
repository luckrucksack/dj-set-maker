"""Second-pass stem surgery.

Pass 1 separates a mixture into stems. It always leaves a little of each source in the
wrong one, and that residue is exactly what you hear when an attenuated instrument
"still faintly plays". This package is the second pass: it reads the two pass-1 stems,
works out which time-frequency cells the unwanted stem dominates, gates *only* those,
and measures what it did — before and after, in dB, on the same file.

    from djset.surgery import run, analyse
    report = analyse(bed, vocals)
    print(report.table())
    out = run(bed, vocals)
    print(out.table())

Nothing here imports a model, touches a network, or uses randomness. The heavy part
(separation) stays upstream, which is what keeps this module fast, testable and
byte-reproducible. See ``docs/surgery.md`` for the research behind each step and the
licence findings.
"""

from __future__ import annotations

from .bleed import BleedReport, bass_contamination, bleed_margin, chance_floor
from .gate import GateConfig, GateInfo, SuppressionResult, build_gain, suppress
from .loop import LadderResult, Method, Rung, methods, run
from .measure import (
    HarmBudget,
    StemNumbers,
    band_bleed_db,
    bleed_db,
    evaluate,
    level_delta_db,
    removed_db,
    spectral_delta_db,
)
from .residue import BandStat, ResidueReport, analyse
from .spectral import StftConfig, band_matrix, erb_bands, istft, stft
from .wetness import WetnessReport, analyse as wetness_analyse, band_limit, scalar_lag_fit
from .wiener import WienerConfig, WienerResult, subtract

__all__ = [
    "BandStat",
    "BleedReport",
    "GateConfig",
    "GateInfo",
    "HarmBudget",
    "LadderResult",
    "Method",
    "ResidueReport",
    "Rung",
    "StemNumbers",
    "StftConfig",
    "SuppressionResult",
    "WetnessReport",
    "WienerConfig",
    "WienerResult",
    "analyse",
    "band_bleed_db",
    "band_limit",
    "band_matrix",
    "bass_contamination",
    "bleed_db",
    "bleed_margin",
    "build_gain",
    "chance_floor",
    "erb_bands",
    "evaluate",
    "istft",
    "level_delta_db",
    "methods",
    "removed_db",
    "run",
    "scalar_lag_fit",
    "spectral_delta_db",
    "stft",
    "subtract",
    "suppress",
    "wetness_analyse",
]
