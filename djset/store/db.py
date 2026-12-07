from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from djset.errors import SchemaVersionMismatch

SCHEMA_PATH: Path = Path(__file__).with_name("schema.sql")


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
    """Initialize the database schema and record schema_version='1'."""
    conn = connect(path)
    try:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT OR IGNORE INTO schema_meta (key, value) VALUES (?, ?)",
            ("schema_version", "1"),
        )
        conn.commit()
    finally:
        conn.close()


def check_schema(conn: sqlite3.Connection) -> int:
    """Verify schema_version is '1' and return it as an integer."""
    table = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'schema_meta'"
    ).fetchone()
    if table is None:
        raise SchemaVersionMismatch("Missing schema_meta table")

    row = conn.execute(
        "SELECT value FROM schema_meta WHERE key = 'schema_version'"
    ).fetchone()
    if row is None:
        raise SchemaVersionMismatch("Missing schema_version in schema_meta")
    if row["value"] != "1":
        raise SchemaVersionMismatch(
            f"Unsupported schema_version {row['value']!r}; expected '1'"
        )
    return int(row["value"])
