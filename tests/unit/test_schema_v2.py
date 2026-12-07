"""Schema v2 invariants — the structural guarantees, proven by execution.

These do not touch db.py or queries.py; they load schema.sql into a throwaway
in-memory database and assert the properties the data-model revision exists to provide.
If any of these fail, the revision is cosmetic and the schema is wrong.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

SCHEMA = Path(__file__).resolve().parents[2] / "djset" / "store" / "schema.sql"
NOW = "2026-12-07T00:00:00Z"


@pytest.fixture()
def db() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA.read_text())
    con.execute(
        "insert into recording(recording_id, title, created_at, updated_at) values('r1','T',?,?)",
        (NOW, NOW),
    )
    return con


def _attr(con, aid, value, provenance, source, analyzer, conf, verification="unverified"):
    con.execute(
        """insert into attribute(attr_id, recording_id, name, value_json, provenance,
                source_immediate, analyzer, analyzer_version, confidence, measured_at,
                input_fingerprint, verification_status)
           values(?,?,'key',?,?,?,?,'1.0.0',?,?,'sha256:1',?)""",
        (aid, "r1", value, provenance, source, analyzer, conf, NOW, verification),
    )


def _asset(con, aid, path, chash):
    con.execute(
        """insert into asset(asset_id, recording_id, path, path_key, content_hash,
                size_bytes, mtime_ns, added_at, last_seen_at)
           values(?,?,?,?,?,1,1,?,?)""",
        (aid, "r1", path, path, chash, NOW, NOW),
    )


# --- 1. competing evidence is representable, and all of it survives -------------


def test_four_competing_key_observations_all_retained(db):
    """The exact case the old PRIMARY KEY (track_id, name) made unrepresentable."""
    _attr(db, "o1", "8A", "measured", "skey:1.0.0", "skey", 0.65)
    _attr(db, "o2", "9A", "measured", "key:1.0.0:chord_profile", "key", 0.94)
    _attr(db, "o3", "8A", "lookup", "tag:TKEY", "mixtag", None)
    _attr(db, "o4", "9A", "measured", "human:chris", "human", None, "human_verified")

    assert db.execute("select count(*) from attribute where name='key'").fetchone()[0] == 4
    assert sorted(r[0] for r in db.execute("select value_json from attribute where name='key'")) == [
        "8A",
        "8A",
        "9A",
        "9A",
    ]


def test_human_verification_outranks_higher_confidence_measurement(db):
    _attr(db, "o2", "9A", "measured", "key:1.0.0:chord_profile", "key", 0.94)
    _attr(db, "o4", "9A", "measured", "human:chris", "human", None, "human_verified")
    _attr(db, "o5", "8A", "measured", "skey:1.0.0", "skey", 0.99)
    winner = db.execute(
        "select attr_id from v_attribute_resolved where name='key'"
    ).fetchall()
    assert winner == [("o4",)], "a 0.99 measurement must not outrank a human confirmation"


def test_resolution_returns_exactly_one_row_per_attribute(db):
    _attr(db, "o1", "8A", "measured", "skey:1.0.0", "skey", 0.65)
    _attr(db, "o2", "9A", "measured", "key:1.0.0:chord_profile", "key", 0.94)
    rows = db.execute("select attr_id from v_attribute_resolved where name='key'").fetchall()
    assert len(rows) == 1
    assert rows[0][0] == "o2"  # higher confidence wins at equal verification


def test_supersession_retains_the_old_row(db):
    _attr(db, "old", "8A", "measured", "skey:0.9.0", "skey", 0.6)
    _attr(db, "new", "9A", "measured", "skey:1.0.0", "skey", 0.9)
    db.execute("update attribute set superseded_by='new' where attr_id='old'")
    assert db.execute("select count(*) from attribute").fetchone()[0] == 2
    assert db.execute("select attr_id from v_attribute_resolved").fetchall() == [("new",)]


# --- 2. a measurement must be able to name its own basis ------------------------


def test_measured_attribute_requires_analyzer_and_input_fingerprint(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            """insert into attribute(attr_id, recording_id, name, value_json, provenance,
                    source_immediate, measured_at)
               values('x','r1','bpm','128','measured','skey:1.0.0',?)""",
            (NOW,),
        )


def test_unknown_provenance_is_rejected(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            """insert into attribute(attr_id, recording_id, name, value_json, provenance,
                    source_immediate, measured_at)
               values('x','r1','bpm','128','estimated','x',?)""",
            (NOW,),
        )


def test_section_scope_requires_bounds(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            """insert into attribute(attr_id, recording_id, name, scope, value_json,
                    provenance, source_immediate, measured_at)
               values('x','r1','key','section','8A','measured','x',?)""",
            (NOW,),
        )


# --- 3. the file is not the identity -------------------------------------------


def test_two_assets_may_share_a_path_across_a_move(db):
    _asset(db, "a1", "/m/x.flac", "sha256:1")
    db.execute("update asset set missing_since=? where asset_id='a1'", (NOW,))
    _asset(db, "a2", "/m/x.flac", "sha256:2")
    rows = db.execute("select asset_id, missing_since is not null from asset order by asset_id").fetchall()
    assert rows == [("a1", 1), ("a2", 0)]


def test_only_one_live_asset_per_path(db):
    _asset(db, "a1", "/m/x.flac", "sha256:1")
    with pytest.raises(sqlite3.IntegrityError):
        _asset(db, "a2", "/m/x.flac", "sha256:2")


def test_many_assets_one_recording_and_cues_survive_a_swap(db):
    _asset(db, "a1", "/m/x.mp3", "sha256:mp3")
    _asset(db, "a2", "/m/x.flac", "sha256:flac")
    db.execute(
        """insert into cue(cue_id, recording_id, asset_id, kind, position_ms, source, created_at)
           values('k','r1','a1','drop',120000,'x',?)""",
        (NOW,),
    )
    db.execute("delete from asset where asset_id='a1'")  # the mp3 is deleted
    assert db.execute("select count(*) from cue where recording_id='r1'").fetchone()[0] == 1
    assert db.execute("select count(*) from asset where recording_id='r1'").fetchone()[0] == 1


# --- 4. mix projects cannot reference a transition that skips a track ----------


def test_transition_must_join_adjacent_tracks(db):
    db.execute(
        "insert into mix_project(project_id,name,order_json,created_at,updated_at) values('p1','P','[]',?,?)",
        (NOW, NOW),
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            """insert into mix_transition(transition_id,project_id,from_index,to_index,
                    start_bar,length_bars,duration_bars,kind,params_json,created_at)
               values('t','p1',0,2,1,8,8,'beat_blend','{}',?)""",
            (NOW,),
        )
    db.execute(
        """insert into mix_transition(transition_id,project_id,from_index,to_index,
                start_bar,length_bars,duration_bars,kind,params_json,created_at)
           values('t2','p1',0,1,1,8,8,'beat_blend','{}',?)""",
        (NOW,),
    )
    assert db.execute("select count(*) from mix_transition").fetchone()[0] == 1
