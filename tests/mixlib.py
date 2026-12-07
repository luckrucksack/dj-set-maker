"""Helpers for building a small analysed library in tests.

Attributes are inserted directly instead of running the analysers, because the analysers are
slow and these tests are about the mix engine, not about measurement. The values are the
fixtures' real tempos and keys; only the *derivation* is skipped.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from djset.ingest.scan import scan
from djset.mix.project import candidates_from_library
from djset.store import db, queries
from djset.types import Attribute, Provenance

# filename -> (bpm, camelot, lufs)
SPECS = {
    "prog_am_120.wav": (120.0, "8A", -19.4),
    "prog_fsm_124.wav": (125.0, "11A", -18.9),
    # Measured from the fixtures by envelope-peak spacing, not assumed from the filenames:
    # click128/prog_c_128 are 128.00 and 128.01 BPM. An earlier table said 130.4, which made
    # the beat-lock test measure a 2.4 BPM error in the *library* and blame the renderer.
    "prog_c_128.wav": (128.0, "8B", -17.6),
    "click128.wav": (128.0, "11A", -21.0),
    "click174.wav": (176.5, "12A", -20.0),
    "click90.wav": (90.9, "4B", -22.0),
    "click128b.wav": (128.0, "11A", -21.0),  # a second copy, for same-tempo tests
}


def seed_library(
    tmp_path: Path,
    fixtures_dir: Path,
    files: list[str],
    bpm_override: dict[str, float] | None = None,
    aliases: dict[str, str] | None = None,
    specs: dict[str, tuple[float, str, float]] | None = None,
) -> tuple[object, list]:
    """Copy `files` into a temp library, scan it, and write plausible attributes.

    `aliases` copies {new_name: source_name}, so a test can have two tracks that are the same
    recording without touching the fixtures directory.
    """
    db_path = tmp_path / "lib.db"
    db.init_db(db_path)
    conn = db.connect(db_path)
    lib = tmp_path / "audio"
    lib.mkdir(exist_ok=True)
    for name in files:
        shutil.copy2(fixtures_dir / name, lib / name)
    for name, source in (aliases or {}).items():
        shutil.copy2(fixtures_dir / source, lib / name)
    scan(conn, [lib])

    table = {**SPECS, **(specs or {})}
    for track in queries.list_tracks(conn):
        name = track.path.name
        bpm, camelot, lufs = table[name]
        if bpm_override and name in bpm_override:
            bpm = bpm_override[name]
        _write_attrs(conn, track, bpm, camelot, lufs)
    return conn, candidates_from_library(conn)


def _write_attrs(conn, track, bpm: float, camelot: str, lufs: float) -> None:
    from djset.camelot import key_from_camelot

    if bpm <= 0:
        raise ValueError(f"bpm must be positive, got {bpm!r}")
    period = 60.0 / bpm
    duration = track.duration_s or 30.0
    n_beats = int(duration / period)
    beats = [round(i * period, 6) for i in range(n_beats)]
    downbeats = beats[::4]
    pc, mode = key_from_camelot(camelot)

    values = [
        ("bpm", bpm),
        ("bpm_raw", bpm),
        ("bpm_confidence", 0.95),
        ("camelot", camelot),
        ("key_confidence", 0.9),
        ("key", {"tonic_pc": pc, "mode": mode, "name": f"{camelot} test key"}),
        ("lufs", lufs),
        ("onset_density", 5.0),
        ("spectral_flux", 0.03),
        ("pulse_clarity", 0.8),
        ("beat_grid", {
            "first_downbeat_s": 0.0,
            "bpm": bpm,
            # A synthetic grid is exact, so coarse and refined agree; the fields still have to
            # be present, because the engine reports them and a missing one reads as "unknown".
            "bpm_coarse": bpm,
            "grid_quantisation_s": 0.020,
            "period_s": period,
            "period_resolution_s": 0.020 / max(n_beats - 1, 1),
            "refined_over_intervals": max(n_beats - 1, 0),
            "refined_over_span_s": period * max(n_beats - 1, 0),
            "n_beats": n_beats,
            "beats": beats,
            "downbeats": downbeats,
        }),
        ("energy_profile", [{"start": 0.0, "end": duration, "energy": 5}]),
        ("duration_s", duration),
    ]
    for name, value in values:
        queries.upsert_attribute(
            conn,
            track.recording_id,
            Attribute(
                name=name,
                value=value,
                provenance=Provenance.MEASURED,
                source=f"test:1.0:{name}",
                confidence=0.9,
            ),
        )
