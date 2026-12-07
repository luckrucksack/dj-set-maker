"""v1 -> v2 migration: every row survives, nothing is invented.

The gate is not "the migration ran". It is "the count going in equals the count coming
out, for every table, and each migrated row still means what it meant".
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from djset.store import db, queries

SCHEMA_V1 = Path(__file__).resolve().parents[2] / "djset" / "store" / "schema_v1.sql"

T = "2026-01-01T00:00:00Z"


@pytest.fixture()
def v1_db(tmp_path: Path) -> sqlite3.Connection:
    """A v1 database with three tracks, mixed provenance, runs, cues and licences."""
    conn = db.connect(tmp_path / "v1.db")
    conn.executescript(SCHEMA_V1.read_text(encoding="utf-8"))
    conn.execute("INSERT INTO schema_meta(key, value) VALUES('schema_version', '1')")

    tracks = [
        ("trk-a", "/m/a.wav", "sha256:aaa", 30.0, "wav"),
        ("trk-b", "/m/b.mp3", "sha256:bbb", 45.5, "mp3"),
        ("trk-c", "/m/c.flac", None, 12.25, "flac"),  # never hashed
    ]
    for tid, path, chash, dur, fmt in tracks:
        conn.execute(
            """INSERT INTO track(track_id, path, content_hash, format, duration_s,
                    sample_rate, channels, bitrate_kbps, size_bytes, mtime_ns, added_at, updated_at)
               VALUES (?,?,?,?,?,44100,2,320,1000,1,?,?)""",
            (tid, path, chash, fmt, dur, T, T),
        )

    # One ok run, one errored run.
    for rid, tid, an, status in [
        ("run-1", "trk-a", "tempo", "ok"),
        ("run-2", "trk-b", "key", "error"),
    ]:
        conn.execute(
            """INSERT INTO analysis_run(run_id, track_id, analyzer, analyzer_version, params_hash,
                    params_json, status, error_code, error_message, started_at, finished_at,
                    duration_ms, output_json)
               VALUES (?,?,?,'1.0.0','h1','{}',?,?,?,?,?,10,'{}')""",
            (rid, tid, an, status, None if status == "ok" else "decode-error", None, T, T),
        )

    attrs = [
        # measured, has a hash -> stays measured
        ("trk-a", "bpm", '{"value": 128.0}', "measured", "tempo:1.0.0", 0.98, "run-1"),
        # measured, NO hash -> must be demoted to inferred/disputed
        ("trk-c", "key", '{"value": "8A"}', "measured", "key:1.0.0:chroma_profile", 0.5, None),
        # lookup -> stays lookup
        ("trk-b", "bpm", '{"value": 124.0}', "lookup", "tag:TBPM", None, None),
    ]
    for tid, name, vj, prov, src, conf, run_id in attrs:
        conn.execute(
            """INSERT INTO track_attribute(track_id, name, value_json, provenance, source,
                    confidence, run_id, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (tid, name, vj, prov, src, conf, run_id, T),
        )

    conn.executemany(
        """INSERT INTO cue(track_id, idx, pos_s, bar, label, kind, confidence)
           VALUES (?,?,?,?,?,?,?)""",
        [("trk-a", 0, 2.5, 2, "bar 2", "cue", 0.4), ("trk-a", 1, 16.0, 9, "drop", "drop", 0.9)],
    )
    conn.execute(
        "INSERT INTO library_stats(name, n, mean, stdev, computed_at) VALUES('lufs', 12, -14.2, 1.8, ?)",
        (T,),
    )
    conn.execute(
        """INSERT INTO model_licence(model_id, clause, accepted_at, accepted_by)
           VALUES('skey', 'non-commercial research only', ?, 'chris')""",
        (T,),
    )
    conn.commit()
    return conn


def test_migration_conserves_every_row(v1_db: sqlite3.Connection) -> None:
    result = db.migrate_v1_to_v2(v1_db)

    assert result["migrated"] is True
    counts = result["counts"]
    assert counts["recordings"] == 3
    assert counts["assets"] == 3
    assert counts["evidence"] == 3
    assert counts["runs"] == 2
    assert counts["attributes"] == 3
    assert counts["cues"] == 2
    assert counts["library_stats"] == 1
    assert counts["model_licences"] == 1

    # and the database agrees with the report
    assert v1_db.execute("SELECT COUNT(*) FROM recording").fetchone()[0] == 3
    assert v1_db.execute("SELECT COUNT(*) FROM asset").fetchone()[0] == 3
    assert v1_db.execute("SELECT COUNT(*) FROM attribute").fetchone()[0] == 3
    assert v1_db.execute("SELECT COUNT(*) FROM cue").fetchone()[0] == 2
    assert v1_db.execute("SELECT COUNT(*) FROM analysis_run").fetchone()[0] == 2


def test_ids_are_reused_so_nothing_dangles(v1_db: sqlite3.Connection) -> None:
    db.migrate_v1_to_v2(v1_db)
    ids = {r[0] for r in v1_db.execute("SELECT recording_id FROM recording")}
    assert ids == {"trk-a", "trk-b", "trk-c"}
    # a v1 cue still points at the same recording it always did
    assert v1_db.execute("SELECT recording_id FROM cue ORDER BY position_ms").fetchall()[0][0] == "trk-a"


def test_measured_without_fingerprint_is_demoted_not_faked(v1_db: sqlite3.Connection) -> None:
    result = db.migrate_v1_to_v2(v1_db)
    assert result["counts"]["attributes_demoted"] == 1

    row = v1_db.execute(
        "SELECT provenance, verification_status, input_fingerprint FROM attribute "
        "WHERE recording_id='trk-c'"
    ).fetchone()
    assert row["provenance"] == "inferred"
    assert row["verification_status"] == "disputed"
    assert row["input_fingerprint"] is None

    # the one that *could* name its input stays a measurement
    kept = v1_db.execute(
        "SELECT provenance, input_fingerprint FROM attribute WHERE recording_id='trk-a'"
    ).fetchone()
    assert kept["provenance"] == "measured"
    assert kept["input_fingerprint"] == "sha256:aaa"


def test_v1_tables_are_renamed_not_dropped(v1_db: sqlite3.Connection) -> None:
    db.migrate_v1_to_v2(v1_db)
    for legacy in ("legacy_track", "legacy_track_attribute", "legacy_analysis_run", "legacy_cue"):
        exists = v1_db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (legacy,)
        ).fetchone()
        assert exists, f"{legacy} must survive as the audit trail"
    assert v1_db.execute("SELECT COUNT(*) FROM legacy_track").fetchone()[0] == 3


def test_cues_convert_to_milliseconds(v1_db: sqlite3.Connection) -> None:
    db.migrate_v1_to_v2(v1_db)
    rows = v1_db.execute("SELECT position_ms, bar, kind FROM cue ORDER BY position_ms").fetchall()
    assert [r["position_ms"] for r in rows] == [2500, 16000]
    assert rows[1]["kind"] == "drop"


def test_schema_version_becomes_two(v1_db: sqlite3.Connection) -> None:
    db.migrate_v1_to_v2(v1_db)
    assert db.check_schema(v1_db) == 2


def test_migration_is_idempotent(v1_db: sqlite3.Connection) -> None:
    db.migrate_v1_to_v2(v1_db)
    before = {
        t: v1_db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        for t in ("recording", "asset", "attribute", "cue", "analysis_run")
    }
    second = db.migrate_v1_to_v2(v1_db)
    assert second["migrated"] is False
    assert second["reason"] == "already-v2"
    after = {
        t: v1_db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        for t in ("recording", "asset", "attribute", "cue", "analysis_run")
    }
    assert after == before


def test_migrated_library_works_with_the_new_queries(v1_db: sqlite3.Connection) -> None:
    db.migrate_v1_to_v2(v1_db)

    tracks = queries.list_tracks(v1_db)
    assert len(tracks) == 3
    assert {t.recording_id for t in tracks} == {"trk-a", "trk-b", "trk-c"}

    # the old path still finds the recording, and now reports its asset
    found = queries.find_by_path(v1_db, "/m/a.wav")
    assert found is not None and found.recording_id == "trk-a"
    assert found.asset_id is not None

    # resolution works on migrated data, and the demoted row does not masquerade as measured
    attrs = queries.get_attributes(v1_db, "trk-c")
    assert attrs["key"].provenance.value == "inferred"
    assert attrs["key"].verification_status == "disputed"

    assert queries.get_cues(v1_db, "trk-a")[0]["pos_s"] == 2.5
    assert queries.db_info(v1_db)["schema_version"] == 2


def test_migration_preserves_competing_evidence_capacity(v1_db: sqlite3.Connection) -> None:
    """After migration the table can hold a second opinion, which v1 structurally could not."""
    db.migrate_v1_to_v2(v1_db)
    second_opinion = {
        "attr_id": "new",
        "recording_id": "trk-a",
        "name": "bpm",
        "value_json": '{"value": 128.4}',
        "provenance": "measured",
        "source_immediate": "key:1.0.0:chroma_profile",
        "analyzer": "key",
        "analyzer_version": "1.0.0",
        "input_fingerprint": "sha256:aaa",
        "measured_at": T,
        "verification_status": "unverified",
        "scope": "recording",
    }
    v1_db.execute(
        """INSERT INTO attribute(attr_id, recording_id, name, value_json, provenance,
                source_immediate, analyzer, analyzer_version, input_fingerprint, measured_at,
                verification_status, scope)
           VALUES(:attr_id,:recording_id,:name,:value_json,:provenance,:source_immediate,
                  :analyzer,:analyzer_version,:input_fingerprint,:measured_at,
                  :verification_status,:scope)""",
        second_opinion,
    )
    live = v1_db.execute(
        "SELECT COUNT(*) FROM attribute WHERE recording_id='trk-a' AND name='bpm' "
        "AND superseded_by IS NULL"
    ).fetchone()[0]
    assert live == 2, "both opinions must be able to coexist after migration"
