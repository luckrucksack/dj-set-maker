"""The second pass on a bed: subtract the ghost of the vocal stem it was separated from.

Batch 7's beds were cleaned by a driver calling a Wiener subtraction that lived in
`djset.mashup.debox`. That path lost its A/B against `djset.surgery` and was deleted
(`docs/surgery.md` §7) — which left the committed render pipeline with no way to clean a bed at
all: `build_mashup` rendered whatever file it was handed, ghost and all. This module is that way,
and it is the only one.

**Order: clean the stem, then assemble.** A loop bed is a *tiling* of a source, and the ghost
sits at the source's own timeline. Tile first and the ghost is duplicated at every loop point, so
the fit has no single reference to follow and the estimate is an average over several alignments
of the same voice. For a straight bed the two orders are equivalent, so one order that is always
right beats two that are sometimes wrong.

**The rung is `wiener` alone.** The `bin`/`iter` escalation buys 0.12 dB of ghost for 0.15 dB of
change in the frames where nobody is singing, plus a band at −3.46 dB — on a bed that is the
wrong trade, and a bed is the only thing this module cleans (`docs/surgery.md` §7). A stem that
has to be *gone* is a different job and belongs to `djset.surgery.run` directly.

**A silent reference is a skip, not a failure.** A stem whose vocal sits below the reference
floor (`djset.surgery.bleed.MIN_REFERENCE_DB`) comes back unchanged with reason
`degenerate_reference`. The bed still renders; the report says it was never cleanable, which is
the honest outcome and the one a number fitted against silence would have hidden.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import soundfile as sf

from djset.mashup.build import DEFAULT_RENDERS_ROOT

__all__ = [
    "BED_INDEX",
    "clean_bed",
    "clean_bed_file",
    "wiener_only_ladder",
]

BED_INDEX = "beds.json"


def _index_path() -> Path:
    """Where the bed registry lives: beside `renders.json`, under the same root."""
    import os

    override = os.environ.get("DJSET_BEDS_INDEX")
    return Path(override).expanduser() if override else DEFAULT_RENDERS_ROOT / BED_INDEX


def wiener_only_ladder():
    """Surgery's first rung, on its own. The standing configuration for a bed."""
    from djset.surgery import GateConfig, methods

    ladder = tuple(m for m in methods(GateConfig()) if m.name == "wiener")
    if not ladder:
        raise RuntimeError("djset.surgery no longer offers a `wiener` rung: docs/surgery.md 7")
    return ladder


def clean_bed(
    bed: np.ndarray, vocal: np.ndarray, *, sr: int = 44100
) -> tuple[np.ndarray, dict]:
    """Remove the ghost of `vocal` from `bed`. Returns (audio, report).

    Both arrays are the pass-1 stems of the same record: `bed` is what the separator called
    instrumental, `vocal` is what it called vocals. Nothing else is fitted against anything.
    """
    from djset.surgery import run

    bed = np.asarray(bed, dtype=np.float64)
    vocal = np.asarray(vocal, dtype=np.float64)
    n = min(len(bed), len(vocal))
    if n == 0:
        raise ValueError("clean_bed: empty input")
    bed, vocal = bed[:n], vocal[:n]

    result = run(bed, vocal, ladder=wiener_only_ladder())
    out = np.asarray(result.audio, dtype=np.float64)

    kept = [r for r in result.rungs if r.accepted]
    report = {
        "method": "surgery.wiener",
        "reason": result.reason,
        "cleaned": result.reason not in ("degenerate_reference",) and len(kept) > 0,
        "kept": [f"{r.method}:{r.setting}" for r in kept],
        "rungs": [
            {
                "method": r.method,
                "setting": r.setting,
                "score_db": round(float(r.score_db), 2),
                "level_delta_db": round(float(r.level_delta_db), 2),
                "removed_db": round(float(r.removed_db), 2),
                "accepted": r.accepted,
                "reason": r.reason,
            }
            for r in result.rungs
        ],
        "samples": int(n),
        "sample_rate": sr,
    }
    return out, report


def clean_bed_file(
    bed_path: str | Path,
    vocal_path: str | Path,
    out_path: str | Path,
    *,
    force: bool = False,
) -> dict:
    """Clean a bed stem to a file, and register it so a published bed cannot be replaced.

    A bed that a published slot was rendered from is an artifact in the same sense a render is:
    overwriting it silently changes what that slot's audio was made of, and nothing downstream
    can tell. The registry is what makes the refusal possible — an unregistered file is scratch
    and may be replaced (that is what iteration looks like), a registered one may not.
    """
    bed_path, vocal_path, out_path = Path(bed_path), Path(vocal_path), Path(out_path)
    idx_path = _index_path()
    index = json.loads(idx_path.read_text()) if idx_path.exists() else {}
    key = str(out_path.resolve())
    prior = index.get(key)
    if prior and out_path.exists() and not force:
        raise ValueError(
            f"{out_path.name} is a registered bed ({prior.get('vocal')}, "
            f"{prior.get('sha256', '?')[:12]}); a published render may have been made from it. "
            "Pass force=True to replace it, and give any new render a new slot number."
        )

    bed, sr = sf.read(str(bed_path), always_2d=True)
    vocal, _ = sf.read(str(vocal_path), always_2d=True)
    out, report = clean_bed(bed, vocal, sr=int(sr))

    peak = float(np.abs(out).max())
    if peak > 1.0:
        out = out / peak
        report["peak_normalised"] = round(peak, 4)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_path), out, int(sr), subtype="PCM_24")

    report.update(
        {
            "bed": str(bed_path),
            "vocal": str(vocal_path),
            "out": str(out_path),
            "sha256": hashlib.sha256(out_path.read_bytes()).hexdigest(),
            "written_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
    )
    index[key] = report
    idx_path.parent.mkdir(parents=True, exist_ok=True)
    idx_path.write_text(json.dumps(index, indent=2, sort_keys=True) + "\n")
    return report
