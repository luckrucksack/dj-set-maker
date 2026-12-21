"""Measure a bed and its original with the repo's own analyzers. One JSON, one table."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path.home() / "workspace" / "dj-set-maker"))

from djset.analyze.tempo import TempoAnalyzer  # noqa: E402
from djset.analyze.key import KeyAnalyzer  # noqa: E402
from djset.config import Config  # noqa: E402
from djset.core.camelot import camelot  # noqa: E402
from djset.library import curate  # noqa: E402
from djset.render import measure as meter  # noqa: E402
from djset.types import AnalysisContext, Track  # noqa: E402

SLUG = os.environ.get("BED_SLUG", "target")
WORK = Path(os.environ.get("BED_DIR", Path.home() / ".local/share/djset/beds" / SLUG))
ARTIST = os.environ.get("BED_ARTIST", "Unknown Artist")


def analyze(path: Path, label: str) -> dict:
    track = Track(track_id=label, path=path)
    cfg = Config.resolve()
    ctx = AnalysisContext(track=track, audio_path=path, cfg=cfg)

    tempo = TempoAnalyzer().run(ctx)
    bpm = tempo["bpm"].value
    grid = tempo["beat_grid"].value if "beat_grid" in tempo else {}
    keyres = KeyAnalyzer().run(ctx)
    key_name = keyres.get("name")
    tonic = keyres.get("tonic_pc")
    mode = keyres.get("mode")
    code = camelot(int(tonic), mode) if tonic is not None else None

    y, sr = sf.read(str(path), dtype="float32", always_2d=True)
    m = meter.measure(y.T if y.ndim == 2 else y, sr)

    row = curate.measure(path, artist=ARTIST, track=label,
                         measured_at="2026-12-19")

    return {
        "label": label,
        "path": str(path),
        "duration_s": round(len(y) / sr, 2),
        "tempo_beat_this_bpm": round(float(bpm), 2),
        "tempo_folded_window": "70-190 (TempoAnalyzer)",
        "key_name": key_name,
        "camelot": code,
        "key_confidence": keyres.get("confidence"),
        "lufs": None if m.lufs is None else round(m.lufs, 2),
        "true_peak_dbtp": round(m.true_peak_db, 2),
        "sample_peak_dbfs": round(m.sample_peak_db, 2),
        "rms_db": round(m.rms_db, 2),
        "crest_db_peak_minus_rms": round(m.sample_peak_db - m.rms_db, 2),
        "lra_lu": None if m.lra is None else round(m.lra, 2),
        "stereo_width_corr": row.width,
        "stereo_label": row.stereo,
        "articulation": row.articulation,
        "texture": row.texture,
        "pulse": row.pulse,
        "pulse_bpm": row.tempo,
        "dyn_range_db": row.dyn_range,
        "role_grade": row.role_grade,
        "clipped_samples": m.clipped_samples,
    }


def main() -> None:
    orig = Path(os.environ.get("BED_SOURCE", WORK / "raw" / "source.wav"))
    bed = WORK / "bed.wav"
    rows = [analyze(orig, "original"), analyze(bed, "bed (voice removed)")]
    out = WORK / "measurements.json"
    out.write_text(json.dumps(rows, indent=1) + "\n")
    print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
