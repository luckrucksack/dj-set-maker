"""Sidecar JSON: one small file per recording, keyed by content hash.

Why bother when there is a database? Because the database is a cache of network answers and
measurements, and the sidecar is the part that travels. Two uses:

* **Survives the catalog.** Delete ``catalog.db`` (or move the library home) and the sidecars
  still hold identity, claims and measurements for every track, keyed by the file's own sha256,
  so a rebuild is a re-read rather than a re-crawl of five networks.
* **Survives the file.** A renamed or re-filed track keeps its sidecar, because the key is the
  audio's hash, not its path.

The file is deliberately flat JSON with a stable schema version, no timestamps that change on
every write, and keys sorted — so ``diff`` between two sidecars is meaningful and a sidecar can
be committed to a *private* notes repo without a merge conflict every run.

It is written outside the repo (``~/.local/share/djset/library/sidecars``) by construction:
``LibraryPaths`` has no way to point inside a checkout, and the tests point it at ``tmp_path``.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import catalog
from .paths import LibraryPaths

__all__ = ["SIDECAR_SCHEMA", "build", "write", "write_many"]

SIDECAR_SCHEMA = 1


def _json(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in ("[", "{"):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def build(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    """Everything known about one file, as a dict."""
    file_id = str(row["file_id"])
    claims: dict[str, list[dict[str, Any]]] = {}
    for claim in conn.execute(
        "SELECT field, value, source, confidence, detail FROM claim WHERE file_id = ? "
        "ORDER BY field, source, value",
        (file_id,),
    ):
        claims.setdefault(claim["field"], []).append(
            {
                "value": _json(claim["value"]),
                "source": claim["source"],
                "confidence": claim["confidence"],
                "detail": _json(claim["detail"]) if claim["detail"] else None,
            }
        )
    identity = conn.execute(
        "SELECT * FROM identity WHERE file_id = ?", (file_id,)
    ).fetchone()
    analysis = conn.execute(
        "SELECT * FROM analysis WHERE file_id = ?", (file_id,)
    ).fetchone()
    return {
        "schema": SIDECAR_SCHEMA,
        "content_hash": row["content_hash"],
        "file": {
            "path": row["path"],
            "size_bytes": row["size_bytes"],
            "mtime_ns": row["mtime_ns"],
            "ext": row["ext"],
            "container": row["container"],
            "codec": row["codec"],
            "bitrate_kbps": row["bitrate_kbps"],
            "sample_rate": row["sample_rate"],
            "channels": row["channels"],
            "duration_s": row["duration_s"],
            "decode_ok": row["decode_ok"],
            "decode_error": row["decode_error"],
            "fingerprint": row["fp_value"],
            "fingerprint_duration_s": row["fp_duration_s"],
        },
        "identity": (
            {
                "state": identity["state"],
                "method": identity["method"],
                "recording_mbid": identity["recording_mbid"],
                "release_mbid": identity["release_mbid"],
                "artist_mbid": identity["artist_mbid"],
                "acoustid_id": identity["acoustid_id"],
                "confidence": identity["confidence"],
                "reason": identity["reason"],
            }
            if identity is not None
            else None
        ),
        "analysis": (
            {key: _json(analysis[key]) for key in analysis.keys() if key != "file_id"}
            if analysis is not None
            else None
        ),
        "claims": claims,
    }


def write(conn: sqlite3.Connection, paths: LibraryPaths, file_id: str) -> Path | None:
    row = conn.execute("SELECT * FROM file WHERE file_id = ?", (file_id,)).fetchone()
    if row is None or not row["content_hash"]:
        return None
    target = paths.sidecar(str(row["content_hash"]))
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = build(conn, row)
    target.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return target


def write_many(
    conn: sqlite3.Connection,
    paths: LibraryPaths,
    *,
    file_ids: Iterable[str] | None = None,
    limit: int | None = None,
) -> int:
    if file_ids is None:
        rows = conn.execute(
            "SELECT file_id FROM file WHERE content_hash IS NOT NULL ORDER BY path"
        ).fetchall()
        ids = [str(r["file_id"]) for r in rows]
    else:
        ids = list(file_ids)
    if limit is not None:
        ids = ids[:limit]
    written = 0
    for file_id in ids:
        if write(conn, paths, file_id) is not None:
            written += 1
    return written
