"""Swapping an asset must not lose analysis, cues, or project references.

This is the consequence the data-model revision exists for: identity is the Recording,
not the file. If these fail, the revision is cosmetic.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from djset.ingest.scan import scan
from djset.store import db, queries
from djset.types import Attribute, Provenance


@pytest.fixture()
def library(tmp_path: Path, fixtures_dir: Path) -> sqlite3.Connection:
    db_path = tmp_path / "lib.db"
    db.init_db(db_path)
    conn = db.connect(db_path)
    lib = tmp_path / "audio"
    lib.mkdir()
    shutil.copy2(fixtures_dir / "click128.wav", lib / "track.wav")
    scan(conn, [lib])
    return conn


def _recording(conn: sqlite3.Connection) -> queries.Track:  # type: ignore[name-defined]
    tracks = queries.list_tracks(conn)
    assert len(tracks) == 1
    return tracks[0]


def _add_asset(conn: sqlite3.Connection, recording_id: str, path: str, fmt: str, chash: str) -> str:
    import uuid

    asset_id = uuid.uuid4().hex
    conn.execute(
        """INSERT INTO asset(asset_id, recording_id, path, path_key, content_hash, size_bytes,
                mtime_ns, format, duration_ms, added_at, last_seen_at)
           VALUES (?,?,?,?,?,1000,1,?,30000,'2026-12-07T00:00:00Z','2026-12-07T00:00:00Z')""",
        (asset_id, recording_id, path, path, chash, fmt),
    )
    conn.commit()
    return asset_id


def test_swapping_the_file_preserves_analysis_and_cues(library: sqlite3.Connection) -> None:
    rec = _recording(library)
    queries.upsert_attribute(
        library,
        rec.recording_id,
        Attribute(name="bpm", value=128.0, provenance=Provenance.MEASURED, source="tempo:1.0.0",
                  confidence=0.99),
    )
    queries.replace_cues(
        library, rec.recording_id,
        [{"pos_s": 2.0, "bar": 1, "label": "bar 1", "kind": "cue", "confidence": 0.5}],
    )

    # A FLAC of the same music appears; the original WAV is deleted.
    flac = _add_asset(library, rec.recording_id, "/m/track.flac", "flac", "sha256:flac")
    queries.mark_missing(library, str(rec.path))

    after = _recording(library)
    assert after.recording_id == rec.recording_id, "identity must not change with the file"
    assert after.asset_id == flac
    assert after.format == "flac"

    attrs = queries.get_attributes(library, rec.recording_id)
    assert attrs["bpm"].value == pytest.approx(128.0)
    assert attrs["bpm"].provenance is Provenance.MEASURED
    assert queries.get_cues(library, rec.recording_id)[0]["pos_s"] == pytest.approx(2.0)


def test_the_deleted_path_does_not_resolve_to_a_ghost(library: sqlite3.Connection) -> None:
    rec = _recording(library)
    old_path = str(rec.path)
    _add_asset(library, rec.recording_id, "/m/track.flac", "flac", "sha256:flac")
    queries.mark_missing(library, old_path)

    assert queries.find_by_path(library, old_path) is None
    assert queries.find_by_path(library, "/m/track.flac") is not None


def test_history_is_kept_not_overwritten(library: sqlite3.Connection) -> None:
    rec = _recording(library)
    _add_asset(library, rec.recording_id, "/m/track.flac", "flac", "sha256:flac")
    queries.mark_missing(library, str(rec.path))

    assets = queries.list_assets(library, rec.recording_id)
    assert len(assets) == 2
    assert {a["format"] for a in assets} == {"wav", "flac"}
    assert sum(1 for a in assets if a["missing_since"] is not None) == 1


def test_two_live_assets_cannot_claim_one_path(library: sqlite3.Connection) -> None:
    rec = _recording(library)
    with pytest.raises(sqlite3.IntegrityError):
        _add_asset(library, rec.recording_id, str(rec.path), "wav", "sha256:other")


def test_measurement_records_the_bytes_it_measured(library: sqlite3.Connection) -> None:
    rec = _recording(library)
    queries.upsert_attribute(
        library,
        rec.recording_id,
        Attribute(name="bpm", value=128.0, provenance=Provenance.MEASURED, source="tempo:1.0.0"),
    )
    row = library.execute(
        "SELECT input_fingerprint, analyzer, analyzer_version FROM attribute "
        "WHERE recording_id = ? AND name = 'bpm'",
        (rec.recording_id,),
    ).fetchone()
    assert row["input_fingerprint"] == rec.content_hash
    assert row["analyzer"] == "tempo"
    assert row["analyzer_version"] == "1.0.0"


def test_a_second_opinion_coexists_instead_of_overwriting(library: sqlite3.Connection) -> None:
    rec = _recording(library)
    queries.upsert_attribute(
        library, rec.recording_id,
        Attribute(name="bpm", value=128.0, provenance=Provenance.MEASURED, source="tempo:1.0.0",
                  confidence=0.7),
    )
    queries.upsert_attribute(
        library, rec.recording_id,
        Attribute(name="bpm", value=129.0, provenance=Provenance.MEASURED,
                  source="key:1.0.0:chroma_profile", confidence=0.95),
    )
    observations = queries.get_all_observations(library, rec.recording_id, "bpm")
    assert len(observations) == 2, "two different analyzers disagreeing must both be kept"
    assert {o["value"] for o in observations} == {128.0, 129.0}

    # resolution picks the more confident one, without deleting the other
    assert queries.get_attributes(library, rec.recording_id)["bpm"].value == 129.0


def test_reanalysis_by_the_same_analyzer_supersedes_and_keeps_the_old_row(
    library: sqlite3.Connection,
) -> None:
    rec = _recording(library)
    for value in (128.0, 128.5):
        queries.upsert_attribute(
            library, rec.recording_id,
            Attribute(name="bpm", value=value, provenance=Provenance.MEASURED,
                      source="tempo:1.0.0", confidence=0.9),
        )
    rows = library.execute(
        "SELECT value_json, superseded_by FROM attribute WHERE recording_id=? AND name='bpm'",
        (rec.recording_id,),
    ).fetchall()
    assert len(rows) == 2, "the superseded measurement is retained, not deleted"
    assert sum(1 for r in rows if r["superseded_by"] is None) == 1
    assert queries.get_attributes(library, rec.recording_id)["bpm"].value == 128.5


def test_measured_attribute_cannot_be_recorded_without_a_fingerprint(
    library: sqlite3.Connection,
) -> None:
    from djset.errors import ProvenanceMismatch

    rec = _recording(library)
    library.execute("UPDATE asset SET content_hash = NULL WHERE recording_id = ?", (rec.recording_id,))
    library.commit()
    with pytest.raises(ProvenanceMismatch):
        queries.upsert_attribute(
            library, rec.recording_id,
            Attribute(name="bpm", value=128.0, provenance=Provenance.MEASURED, source="tempo:1.0.0"),
        )
