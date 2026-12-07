from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from djset.errors import InvalidProvenance, ProvenanceMismatch
from djset.store import queries
from djset.types import Attribute, Provenance, Track


def _insert_dummy_track(conn: sqlite3.Connection, track_id: str = "trk-1") -> str:
    queries.insert_track(
        conn,
        Track(track_id=track_id, path=Path(f"/tmp/{track_id}.wav")),
    )
    return track_id


def test_provenance_rejects_unknown(db_conn: sqlite3.Connection) -> None:
    """Test 1: inserting provenance='estimated' raises InvalidProvenance."""
    tid = _insert_dummy_track(db_conn)
    bad_attr = Attribute(
        name="bpm",
        value=120.0,
        provenance="estimated",  # type: ignore[arg-type]
        source="tempo:1.0.0",
    )
    with pytest.raises(InvalidProvenance):
        queries.upsert_attribute(db_conn, tid, bad_attr)

    with pytest.raises(sqlite3.IntegrityError):
        db_conn.execute(
            """
            INSERT INTO attribute
                (attr_id, recording_id, name, value_json, provenance, source_immediate,
                 confidence, measured_at)
            VALUES ('raw', ?, 'bpm', '{"value":120.0}', 'estimated', 'tempo:1.0.0',
                    NULL, '2026-01-01T00:00:00Z')
            """,
            (tid,),
        )


@pytest.mark.parametrize("model_name", ["skey", "beat_this", "chordia", "allin1"])
def test_provenance_inferred_cannot_cite_model(
    db_conn: sqlite3.Connection, model_name: str
) -> None:
    """Test 2: inferred attribute citing a measurement model raises ProvenanceMismatch."""
    tid = _insert_dummy_track(db_conn)
    bad_attr = Attribute(
        name="key",
        value={"tonic_pc": 0, "mode": "major", "name": "C major"},
        provenance=Provenance.INFERRED,
        source=f"{model_name}:1.0.0",
    )
    with pytest.raises(ProvenanceMismatch):
        queries.upsert_attribute(db_conn, tid, bad_attr)
