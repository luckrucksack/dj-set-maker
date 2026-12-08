"""The collection module: index, identify, enrich, analyze, dedupe, place.

This is deliberately separate from ``djset.store``. The production store holds *renders* — tracks
the sequencer chose, with a schema that changes when the renderer changes. The library holds
*everything Chris owns*, including the 4,000 tracks no render will ever touch, plus five external
metadata sources whose answer shapes are not ours to version. Coupling the two would mean a
MusicBrainz field rename forcing a migration on the render database, and a render bug blocking a
scan. They share ``djset.analyze`` and ``djset.decode``; they share no tables.

The pipeline, in order, each step resumable and idempotent::

    scan      walk a tree, classify by ffprobe, sha256, full decode check, fingerprint
    identify  fingerprint → AcoustID → MusicBrainz, with a quarantine list instead of guesses
    enrich    MusicBrainz / Deezer / Discogs / Last.fm → claims, cached and rate-limited
    analyze   the repo's own BPM/key/energy detectors + LUFS/true-peak/LRA/DR/onset profile
    dedupe    exact + same-recording groups, ranked keep, reversible trash move
    place     canonical tree + crates + rekordbox.xml, plan first, link not copy

Personal data never enters the repo: the catalog, the sidecars, the HTTP cache and the trash all
live under ``DJSET_LIBRARY_HOME`` (default ``~/.local/share/djset/library``).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from . import (
    acoustid,
    analyze,
    catalog,
    dedupe,
    deezer,
    discogs,
    enrich,
    identify,
    lastfm_tags,
    musicbrainz,
    net,
    paths,
    place,
    rekordbox,
    scan,
    sidecar,
    tags,
)

__all__ = [
    "acoustid",
    "analyze",
    "catalog",
    "dedupe",
    "deezer",
    "discogs",
    "enrich",
    "identify",
    "lastfm_tags",
    "musicbrainz",
    "net",
    "paths",
    "place",
    "rekordbox",
    "scan",
    "sidecar",
    "tags",
    "status",
]

_PIPELINE = ("scan", "identify", "enrich", "analyze")


def status(conn: sqlite3.Connection, home: Path | None = None) -> dict[str, Any]:
    """A truthful snapshot of what has actually been done, per stage."""
    files = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(size_bytes), 0) AS b FROM file "
        "WHERE missing_at IS NULL"
    ).fetchone()
    missing = conn.execute(
        "SELECT COUNT(*) AS n FROM file WHERE missing_at IS NOT NULL"
    ).fetchone()["n"]
    probed = conn.execute(
        "SELECT COUNT(*) AS n FROM file WHERE missing_at IS NULL AND probe_ok = 1"
    ).fetchone()["n"]
    decoded = conn.execute(
        "SELECT COUNT(*) AS n FROM file WHERE missing_at IS NULL AND decode_ok = 1"
    ).fetchone()["n"]
    corrupt = conn.execute(
        "SELECT COUNT(*) AS n FROM file WHERE missing_at IS NULL AND decode_ok = 0"
    ).fetchone()["n"]
    prints = conn.execute(
        "SELECT COUNT(*) AS n FROM file WHERE missing_at IS NULL AND fp_value IS NOT NULL"
    ).fetchone()["n"]
    states = {
        row["state"]: row["n"]
        for row in conn.execute(
            "SELECT i.state, COUNT(*) AS n FROM identity i JOIN file f USING(file_id) "
            "WHERE f.missing_at IS NULL GROUP BY i.state ORDER BY i.state"
        )
    }
    analyzed = conn.execute(
        "SELECT COUNT(*) AS n FROM analysis a JOIN file f USING(file_id) "
        "WHERE f.missing_at IS NULL"
    ).fetchone()["n"]
    with_bpm = conn.execute(
        "SELECT COUNT(*) AS n FROM analysis WHERE bpm IS NOT NULL"
    ).fetchone()["n"]
    with_key = conn.execute(
        "SELECT COUNT(*) AS n FROM analysis WHERE camelot IS NOT NULL"
    ).fetchone()["n"]
    claims = conn.execute("SELECT COUNT(*) AS n FROM claim").fetchone()["n"]
    claim_fields = {
        row["field"]: row["n"]
        for row in conn.execute(
            "SELECT field, COUNT(*) AS n FROM claim GROUP BY field ORDER BY n DESC LIMIT 20"
        )
    }
    sources = {
        row["source"]: row["n"]
        for row in conn.execute(
            "SELECT source, COUNT(*) AS n FROM source_run GROUP BY source ORDER BY source"
        )
    }
    plans = conn.execute("SELECT COUNT(*) AS n FROM plan").fetchone()["n"]
    return {
        "home": str(home) if home else None,
        "files": files["n"],
        "bytes": files["b"],
        "missing": missing,
        "probed": probed,
        "decoded": decoded,
        "corrupt": corrupt,
        "fingerprinted": prints,
        "identity": states,
        "analyzed": analyzed,
        "with_bpm": with_bpm,
        "with_key": with_key,
        "claims": claims,
        "claim_fields": claim_fields,
        "source_runs": sources,
        "plans": plans,
        "stages": {
            "scan": files["n"],
            "fingerprint": prints,
            "identify": sum(
                v for k, v in states.items() if k in ("resolved", "ambiguous", "unidentified")
            ),
            "analyze": analyzed,
        },
    }
