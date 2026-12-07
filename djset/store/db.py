from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3
import uuid

from djset.errors import SchemaVersionMismatch

SCHEMA_PATH: Path = Path(__file__).with_name("schema.sql")
SCHEMA_V1_PATH: Path = Path(__file__).with_name("schema_v1.sql")
SCHEMA_V2_PATH: Path = Path(__file__).with_name("schema_v2.sql")

SCHEMA_VERSION = 3
SUPPORTED_VERSIONS = (1, 2, 3)

# v1 tables, in the order they must be renamed (children first is not required: SQLite
# rewrites references on rename, so any order works, but this order reads naturally).
_V1_TABLES = (
    "cue",
    "track_attribute",
    "analysis_run",
    "track",
    "library_stats",
    "model_licence",
)


def utcnow() -> str:
    """Return the current UTC timestamp formatted as ISO-8601 seconds."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: Path) -> sqlite3.Connection:
    """Open a SQLite connection with row factory, foreign keys, and WAL mode."""
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(path: Path) -> None:
    """Initialize the v2 schema and record schema_version='2'."""
    conn = connect(path)
    try:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT OR IGNORE INTO schema_meta (key, value) VALUES (?, ?)",
            ("schema_version", str(SCHEMA_VERSION)),
        )
        conn.commit()
    finally:
        conn.close()


def detect_version(conn: sqlite3.Connection) -> int | None:
    """Return the recorded schema version, or None when there is no schema_meta."""
    table = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'schema_meta'"
    ).fetchone()
    if table is None:
        return None
    row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
    if row is None:
        return None
    try:
        return int(row["value"])
    except (TypeError, ValueError):
        raise SchemaVersionMismatch(f"Unreadable schema_version {row['value']!r}")


def check_schema(conn: sqlite3.Connection) -> int:
    """Verify the database is at a version this build understands and return it."""
    version = detect_version(conn)
    if version is None:
        raise SchemaVersionMismatch("Missing schema_meta / schema_version")
    if version not in SUPPORTED_VERSIONS:
        raise SchemaVersionMismatch(
            f"Unsupported schema_version {version!r}; this build understands "
            f"{SUPPORTED_VERSIONS}"
        )
    return version


# ---------------------------------------------------------------------------
# v1 -> v2 migration
# ---------------------------------------------------------------------------

_SOURCE_RE = re.compile(r"^(?P<analyzer>[a-z0-9_]+):(?P<version>[^:]+)(?::(?P<strategy>.+))?$")


def _split_source(source: str) -> tuple[str | None, str | None]:
    """Parse '<analyzer>:<version>[:<strategy>]' into its first two parts."""
    match = _SOURCE_RE.match(source or "")
    if match is None:
        return None, None
    return match.group("analyzer"), match.group("version")


def _v2_ddl_without_pragmas() -> str:
    text = SCHEMA_PATH.read_text(encoding="utf-8")
    return "\n".join(
        line for line in text.splitlines() if not line.strip().upper().startswith("PRAGMA")
    )


def migrate_v1_to_v2(conn: sqlite3.Connection) -> dict:
    """Convert a v1 database to v2 in one transaction, losing no row.

    Rules (SPEC §3.4):
      * v1 ids are reused as v2 ids (track_id -> recording_id, run_id, cue order preserved),
        so nothing that referenced a v1 row dangles.
      * v1 tables are RENAMED to legacy_*, never dropped. The audit trail is the point.
      * A v1 'measured' attribute that cannot name its input fingerprint is demoted to
        'inferred'/'disputed' rather than kept as a measurement it can no longer justify.
      * Every source row is counted in and counted out; a mismatch raises.
    """
    version = check_schema(conn)
    if version == 2:
        return {"migrated": False, "reason": "already-v2", "counts": {}}

    counts = {
        "recordings": 0,
        "assets": 0,
        "evidence": 0,
        "runs": 0,
        "attributes": 0,
        "attributes_demoted": 0,
        "cues": 0,
        "library_stats": 0,
        "model_licences": 0,
    }

    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        # 1. Preserve v1 verbatim under legacy_* names.
        for table in _V1_TABLES:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if exists:
                conn.execute(f"ALTER TABLE {table} RENAME TO legacy_{table}")

        # 2. Create the v2 tables in the same transaction.
        conn.executescript(_v2_ddl_without_pragmas())

        now = utcnow()

        # 3. tracks -> recording + asset + identity_evidence
        for row in conn.execute("SELECT * FROM legacy_track ORDER BY track_id").fetchall():
            rid = row["track_id"]
            stem = Path(row["path"]).stem
            conn.execute(
                """INSERT INTO recording(recording_id, title, duration_ms, identity_state,
                        created_at, updated_at)
                   VALUES (?, ?, ?, 'provisional', ?, ?)""",
                (
                    rid,
                    stem,
                    None if row["duration_s"] is None else round(row["duration_s"] * 1000),
                    row["added_at"] or now,
                    row["updated_at"] or now,
                ),
            )
            asset_id = uuid.uuid4().hex
            conn.execute(
                """INSERT INTO asset(asset_id, recording_id, path, path_key, content_hash,
                        size_bytes, mtime_ns, format, sample_rate, channels, bitrate_kbps,
                        duration_ms, added_at, last_seen_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    asset_id,
                    rid,
                    row["path"],
                    row["path"],
                    row["content_hash"],
                    row["size_bytes"] if row["size_bytes"] is not None else 0,
                    row["mtime_ns"] if row["mtime_ns"] is not None else 0,
                    row["format"],
                    row["sample_rate"],
                    row["channels"],
                    row["bitrate_kbps"],
                    None if row["duration_s"] is None else round(row["duration_s"] * 1000),
                    row["added_at"] or now,
                    row["updated_at"] or now,
                ),
            )
            conn.execute(
                """INSERT INTO identity_evidence(evidence_id, asset_id, recording_id, kind,
                        value, score, source, agrees, created_at)
                   VALUES (?,?,?,'text_match',?,NULL,'migration:v1',1,?)""",
                (uuid.uuid4().hex, asset_id, rid, stem, now),
            )
            counts["recordings"] += 1
            counts["assets"] += 1
            counts["evidence"] += 1

        # 4. analysis_run -> analysis_run (recording_id instead of track_id)
        for row in conn.execute("SELECT * FROM legacy_analysis_run ORDER BY run_id").fetchall():
            conn.execute(
                """INSERT INTO analysis_run(run_id, recording_id, analyzer, analyzer_version,
                        params_hash, params_json, status, error_code, error_message,
                        started_at, finished_at, duration_ms, output_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    row["run_id"],
                    row["track_id"],
                    row["analyzer"],
                    row["analyzer_version"],
                    row["params_hash"],
                    row["params_json"],
                    row["status"],
                    row["error_code"],
                    row["error_message"],
                    row["started_at"],
                    row["finished_at"],
                    row["duration_ms"],
                    row["output_json"],
                ),
            )
            counts["runs"] += 1

        # 5. track_attribute -> attribute (one row per observation, superseded_by NULL)
        hashes = {
            r["recording_id"]: r["content_hash"]
            for r in conn.execute(
                "SELECT recording_id, content_hash FROM asset WHERE recording_id IS NOT NULL"
            )
        }
        for row in conn.execute(
            "SELECT * FROM legacy_track_attribute ORDER BY track_id, name"
        ).fetchall():
            provenance = row["provenance"]
            fingerprint = hashes.get(row["track_id"])
            verification = "unverified"
            if provenance == "measured" and fingerprint is None:
                provenance = "inferred"
                verification = "disputed"
                counts["attributes_demoted"] += 1
            analyzer, analyzer_version = _split_source(row["source"])
            conn.execute(
                """INSERT INTO attribute(attr_id, recording_id, asset_id, name, scope,
                        value_json, provenance, source_immediate, source_original,
                        analyzer, analyzer_version, confidence, measured_at,
                        input_fingerprint, verification_status, superseded_by, run_id)
                   VALUES (?,?,NULL,?,'recording',?,?,?,'migration:v1',?,?,?,?,?,?,NULL,?)""",
                (
                    uuid.uuid4().hex,
                    row["track_id"],
                    row["name"],
                    row["value_json"],
                    provenance,
                    row["source"],
                    analyzer,
                    analyzer_version,
                    row["confidence"],
                    row["created_at"] or now,
                    fingerprint if provenance == "measured" else None,
                    verification,
                    row["run_id"],
                ),
            )
            counts["attributes"] += 1

        # 6. cue -> cue (recording-anchored, milliseconds, explicit source)
        for row in conn.execute("SELECT * FROM legacy_cue ORDER BY track_id, idx").fetchall():
            conn.execute(
                """INSERT INTO cue(cue_id, recording_id, asset_id, kind, position_ms, bar,
                        label, confidence, source, created_at)
                   VALUES (?,?,NULL,?,?,?,?,?,'migration:v1',?)""",
                (
                    uuid.uuid4().hex,
                    row["track_id"],
                    row["kind"],
                    round(row["pos_s"] * 1000),
                    row["bar"],
                    row["label"],
                    row["confidence"],
                    now,
                ),
            )
            counts["cues"] += 1

        # 7. library_stats and model_licence survive unchanged
        for row in conn.execute("SELECT * FROM legacy_library_stats").fetchall():
            conn.execute(
                """INSERT INTO library_stats(name, n, mean, stdev, computed_at)
                   VALUES (?,?,?,?,?)""",
                (row["name"], row["n"], row["mean"], row["stdev"], row["computed_at"]),
            )
            counts["library_stats"] += 1
        for row in conn.execute("SELECT * FROM legacy_model_licence").fetchall():
            conn.execute(
                """INSERT INTO model_licence(model_id, clause, accepted_at, accepted_by)
                   VALUES (?,?,?,?)""",
                (row["model_id"], row["clause"], row["accepted_at"], row["accepted_by"]),
            )
            counts["model_licences"] += 1

        # 8. Nothing may be lost: compare every source count to every copied count.
        _assert_conserved(conn, counts)

        conn.execute("UPDATE schema_meta SET value = ? WHERE key = 'schema_version'", ("2",))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")

    return {"migrated": True, "reason": "v1->v2", "counts": counts}


_PAIRS = {
    "recordings": "legacy_track",
    "assets": "legacy_track",
    "runs": "legacy_analysis_run",
    "attributes": "legacy_track_attribute",
    "cues": "legacy_cue",
    "library_stats": "legacy_library_stats",
    "model_licences": "legacy_model_licence",
}


# ---------------------------------------------------------------------------
# v2 -> v3 migration
# ---------------------------------------------------------------------------


def _ddl_for(table: str) -> str:
    """Pull one table's CREATE statement out of schema.sql.

    Reading the DDL from the schema file instead of copying it into this module is the whole
    point: a table rebuilt during a migration cannot drift from the table a fresh database
    gets, because both come from the same text.
    """
    text = SCHEMA_PATH.read_text(encoding="utf-8")
    pattern = re.compile(
        r"CREATE TABLE IF NOT EXISTS\s+" + re.escape(table) + r"\s*\(.*?\n\);",
        re.DOTALL,
    )
    match = pattern.search(text)
    if match is None:
        raise SchemaVersionMismatch(f"schema.sql has no CREATE TABLE for {table!r}")
    return match.group(0)


def _rebuild_table(conn: sqlite3.Connection, name: str) -> dict:
    """Recreate `name` from schema.sql, carrying every existing row across.

    Used when a CHECK constraint or a column set changes, which SQLite cannot ALTER. Rows
    are copied column-by-column over the intersection, so a column that did not exist in the
    old shape takes its DEFAULT and a column that no longer exists is dropped deliberately.
    """
    old = f"{name}_old"
    before = conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
    old_cols = {row[1] for row in conn.execute(f"PRAGMA table_info({name})")}
    conn.execute(f"ALTER TABLE {name} RENAME TO {old}")
    # The index keeps its name on the renamed table; drop it so the new one can take it.
    for (idx_name,) in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=? AND name NOT LIKE 'sqlite_%'",
        (old,),
    ).fetchall():
        conn.execute(f"DROP INDEX IF EXISTS {idx_name}")
    conn.executescript(_ddl_for(name))
    new_cols = {row[1] for row in conn.execute(f"PRAGMA table_info({name})")}
    shared = sorted(old_cols & new_cols)
    cols = ", ".join(shared)
    conn.execute(f"INSERT INTO {name} ({cols}) SELECT {cols} FROM {old}")
    conn.execute(f"DROP TABLE {old}")
    after = conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
    if after != before:
        raise SchemaVersionMismatch(f"Rebuilding {name} lost rows: {before} -> {after}")
    return {"rows": after}


def migrate_v2_to_v3(conn: sqlite3.Connection) -> dict:
    """Add the transition model, the keylock setting and the render measurements.

    Additive wherever SQLite allows it (ALTER TABLE ADD COLUMN), and a table rebuild only
    for mix_transition, whose CHECK constraint had to widen. Nothing is dropped and no row
    is rewritten except the ones that must be.
    """
    counts: dict[str, int] = {}
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        for table, column, ddl in (
            ("mix_project", "keylock", "TEXT NOT NULL DEFAULT 'repitch'"),
            ("mix_project", "transition_bars", "REAL"),
            ("render", "keylock", "TEXT"),
            ("render", "master_bpm", "REAL"),
            ("render", "analysis_json", "TEXT"),
        ):
            existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

        counts["mix_transition"] = _rebuild_table(conn, "mix_transition")["rows"]
        conn.execute(
            "UPDATE schema_meta SET value = ? WHERE key = 'schema_version'", ("3",)
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
    return {"migrated": True, "reason": "v2->v3", "counts": counts}


def migrate(conn: sqlite3.Connection) -> dict:
    """Bring any supported database up to SCHEMA_VERSION, chaining as needed."""
    version = detect_version(conn)
    if version is None:
        raise SchemaVersionMismatch("Missing schema_meta / schema_version")
    steps: list[dict] = []
    if version == 1:
        steps.append(migrate_v1_to_v2(conn))
        version = 2
    if version == 2:
        steps.append(migrate_v2_to_v3(conn))
        version = 3
    if version != SCHEMA_VERSION:
        raise SchemaVersionMismatch(f"Cannot migrate from version {version}")
    if not steps:
        return {"migrated": False, "reason": "already-current", "schema_version": version}
    merged: dict[str, int] = {}
    for step in steps:
        for key, value in step.get("counts", {}).items():
            merged[key] = value
    return {
        "migrated": True,
        "reason": "->".join(s["reason"] for s in steps),
        "schema_version": version,
        "counts": merged,
    }


def _assert_conserved(conn: sqlite3.Connection, counts: dict) -> None:
    for key, legacy_table in _PAIRS.items():
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (legacy_table,)
        ).fetchone()
        if not exists:
            continue
        expected = conn.execute(f"SELECT COUNT(*) FROM {legacy_table}").fetchone()[0]
        if expected != counts[key]:
            raise SchemaVersionMismatch(
                f"Migration lost rows: {legacy_table} has {expected}, copied {counts[key]}"
            )
