"""Verify: does a store still describe audio that exists?

Three SQLite files in this project answer questions about audio — the library catalog
(``catalog.db``), the preview store and the core DJ store — and every one of them records a
*path*. Nothing in the system reconciled those paths against the filesystem, so a preview
cache that was pruned left 170 catalog rows, 22 preview-store rows and a confident-looking
answer about a corpus that no longer existed. That is the failure Chris cares about most:
silent wrongness, where a caller cannot tell a healthy library from an empty one.

This module is the detector, and it deliberately only detects. It never deletes a row and it
never "fixes" a count: a row that names a file which is gone is *evidence* that the file
existed and was analysed, and the honest move is to mark it and say so, not to make the
number look clean. Marking is :func:`mark_missing`, which the prune calls so the store and the
filesystem change together.

A missing file whose sidecar survives is a re-fetch, not a loss: the sidecar names the
acquisition row (rank, artist, track, plays), the iTunes track id and the preview URL, so the
evidence outlives the audio and re-acquisition can match on it.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from .paths import LibraryPaths

__all__ = [
    "MissingAsset",
    "clear_missing",
    "StoreCheck",
    "VerifyReport",
    "mark_missing",
    "stores_for",
    "verify",
]


@dataclass(frozen=True, slots=True)
class StoreSpec:
    """One store to check: where it is, which column names the audio, which marks it stale."""

    label: str
    database: Path
    table: str
    path_column: str
    missing_column: str


@dataclass(slots=True)
class MissingAsset:
    """A row that names a file which is not there."""

    path: str
    marked: str | None = None
    sidecar: str | None = None
    artist: str | None = None
    track: str | None = None
    preview_url: str | None = None
    reacquired: bool = False

    @property
    def refetchable(self) -> bool:
        return bool(self.preview_url or (self.artist and self.track))

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "marked": self.marked,
            "sidecar": self.sidecar,
            "artist": self.artist,
            "track": self.track,
            "preview_url": self.preview_url,
            "refetchable": self.refetchable,
            "reacquired": self.reacquired,
        }


@dataclass(slots=True)
class StoreCheck:
    """What one store said, and whether the filesystem agreed."""

    label: str
    database: str
    table: str
    exists: bool = True
    rows: int = 0
    present: int = 0
    missing: list[MissingAsset] = field(default_factory=list)
    marked: int = 0
    unmarked: int = 0
    error: str | None = None

    @property
    def sidecar_evidence(self) -> int:
        return sum(1 for asset in self.missing if asset.sidecar)

    @property
    def reacquired(self) -> int:
        return sum(1 for asset in self.missing if asset.reacquired)

    def as_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "database": self.database,
            "table": self.table,
            "exists": self.exists,
            "rows": self.rows,
            "present": self.present,
            "missing": len(self.missing),
            "missing_unmarked": self.unmarked,
            "missing_marked": self.marked,
            "sidecar_evidence": self.sidecar_evidence,
            "reacquired": self.reacquired,
            "error": self.error,
            "assets": [asset.as_dict() for asset in self.missing],
        }


@dataclass(slots=True)
class VerifyReport:
    """Every store, in the order it was checked."""

    stores: list[StoreCheck] = field(default_factory=list)

    @property
    def rows(self) -> int:
        return sum(store.rows for store in self.stores)

    @property
    def missing(self) -> int:
        return sum(len(store.missing) for store in self.stores)

    @property
    def unmarked(self) -> int:
        return sum(store.unmarked for store in self.stores)

    @property
    def sidecar_evidence(self) -> int:
        return sum(store.sidecar_evidence for store in self.stores)

    @property
    def reacquired(self) -> int:
        return sum(store.reacquired for store in self.stores)

    @property
    def ok(self) -> bool:
        return self.missing == 0 and all(
            store.error is None for store in self.stores if store.exists
        )

    def missing_assets(self) -> list[MissingAsset]:
        return [asset for store in self.stores for asset in store.missing]

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "rows": self.rows,
            "missing": self.missing,
            "missing_unmarked": self.unmarked,
            "sidecar_evidence": self.sidecar_evidence,
            "reacquired": self.reacquired,
            "stores": [store.as_dict() for store in self.stores],
        }


def stores_for(lib: LibraryPaths, *, include_absent: bool = False) -> list[StoreSpec]:
    """The stores this machine actually has.

    ``library.db`` is the core DJ store and lives beside the library home, not inside it. It is
    included when it exists, because a preview directory and the core store can disagree and
    only a check that looks at both can say so.
    """
    specs = [
        StoreSpec("catalog", lib.catalog, "file", "path", "missing_at"),
        StoreSpec("previews-store", lib.home / "previews-store.db", "asset", "path", "missing_since"),
        StoreSpec("djset", lib.home.parent / "library.db", "asset", "path", "missing_since"),
    ]
    if include_absent:
        return specs
    return [spec for spec in specs if spec.database.is_file()]


def _sidecar_for(path: Path) -> Path | None:
    """The sidecar sits beside the audio with the same stem: ``X [hash].m4a`` → ``X [hash].json``."""
    candidate = path.with_suffix(".json")
    return candidate if candidate.is_file() else None


def _read_sidecar(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def present_pairs(lib: LibraryPaths) -> set[tuple[str, str]]:
    """Artist/track pairs whose audio is on disk right now, read from their own sidecars.

    A re-fetch lands under a new content hash, so it cannot overwrite the row that went stale.
    Matching pairs lets the report say the honest thing: this file is still gone, and the
    collection has the track anyway.
    """
    pairs: set[tuple[str, str]] = set()
    directory = lib.home / "previews"
    if not directory.is_dir():
        return pairs
    for sidecar in directory.glob("*.json"):
        doc = _read_sidecar(sidecar)
        name = (doc.get("file") or {}).get("name")
        if not name or not (directory / str(name)).is_file():
            continue
        acquisition = doc.get("acquisition") or {}
        artist, track = acquisition.get("artist"), acquisition.get("track")
        if artist and track:
            pairs.add((str(artist).casefold(), str(track).casefold()))
    return pairs


def check_store(spec: StoreSpec) -> StoreCheck:
    """Stat every path in one store. Read-only: no row is written, moved or deleted."""
    report = StoreCheck(label=spec.label, database=str(spec.database), table=spec.table)
    if not spec.database.is_file():
        # Not an error: a machine without the core DJ store is fine. It is only an error if a
        # store that exists cannot be read.
        report.exists = False
        return report
    try:
        # Read-only URI: a verify must not be able to create a file or take a write lock.
        conn = sqlite3.connect(f"file:{spec.database}?mode=ro", uri=True)
    except sqlite3.Error as exc:  # pragma: no cover - unreadable file
        report.error = f"cannot open: {exc}"
        return report
    try:
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                f"SELECT {spec.path_column} AS path, {spec.missing_column} AS marked "
                f"FROM {spec.table}"
            ).fetchall()
        except sqlite3.Error as exc:
            report.error = f"cannot read {spec.table}: {exc}"
            return report
    finally:
        conn.close()

    for row in rows:
        report.rows += 1
        raw = row["path"]
        if not raw:
            continue
        target = Path(str(raw)).expanduser()
        if target.is_file():
            report.present += 1
            continue
        marked = row["marked"]
        if marked:
            report.marked += 1
        else:
            report.unmarked += 1
        asset = MissingAsset(path=str(target), marked=str(marked) if marked else None)
        sidecar = _sidecar_for(target)
        if sidecar is not None:
            doc = _read_sidecar(sidecar)
            acquisition = doc.get("acquisition") or {}
            match = doc.get("match") or {}
            asset.sidecar = str(sidecar)
            asset.artist = acquisition.get("artist") or match.get("itunes_artist")
            asset.track = acquisition.get("track") or match.get("itunes_track")
            asset.preview_url = doc.get("preview_url")
        report.missing.append(asset)
    return report


def verify(
    lib: LibraryPaths | None = None,
    *,
    stores: Sequence[StoreSpec] | None = None,
    include_absent: bool = False,
) -> VerifyReport:
    """Check every store against the filesystem, and report what it found."""
    if lib is None:
        from .paths import paths

        lib = paths()
    specs = list(stores) if stores is not None else stores_for(lib, include_absent=include_absent)
    report = VerifyReport()
    for spec in specs:
        report.stores.append(check_store(spec))
    owned = present_pairs(lib)
    if owned:
        for asset in report.missing_assets():
            if asset.artist and asset.track:
                asset.reacquired = (asset.artist.casefold(), asset.track.casefold()) in owned
    return report


def clear_missing(
    lib: LibraryPaths,
    paths: Iterable[str | Path],
    *,
    stores: Sequence[StoreSpec] | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, int]:
    """Un-stamp rows whose audio is back on disk.

    The mirror of :func:`mark_missing`, and needed for the same reason: a re-fetch that lands on
    the same path makes "this file is gone" false, and a row that keeps saying so would be
    filtered out of every read that trusts the stamp. Only an existing file may clear a stamp.
    """
    from .catalog import path_key

    keys: list[str] = []
    for raw in paths:
        base = Path(raw).expanduser()
        if not base.is_file():
            continue
        forms = {str(base), str(base.resolve())}
        for form in list(forms):
            forms.add(form[len("/private"):] if form.startswith("/private/") else "/private" + form)
        for form in sorted(forms):
            key = path_key(form)
            if key not in keys:
                keys.append(key)
    if not keys:
        return {}
    specs = list(stores) if stores is not None else stores_for(lib)
    cleared: dict[str, int] = {}
    for spec in specs:
        owned = None
        if conn is not None and Path(spec.database).resolve() == Path(lib.catalog).resolve():
            target_conn = conn
        else:
            if not spec.database.is_file():
                continue
            try:
                owned = sqlite3.connect(spec.database)
            except sqlite3.Error:
                continue
            target_conn = owned
        try:
            placeholders = ",".join("?" for _ in keys)
            cursor = target_conn.execute(
                f"UPDATE {spec.table} SET {spec.missing_column} = NULL "
                f"WHERE path_key IN ({placeholders}) AND {spec.missing_column} IS NOT NULL",
                keys,
            )
            if owned is not None:
                owned.commit()
            if cursor.rowcount:
                cleared[spec.label] = cursor.rowcount
        except sqlite3.Error:
            if owned is not None:
                owned.rollback()
        finally:
            if owned is not None:
                owned.close()
    return cleared


def mark_missing(
    lib: LibraryPaths,
    paths: Iterable[str | Path],
    *,
    at: str | None = None,
    stores: Sequence[StoreSpec] | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, int]:
    """Stamp ``missing_at``/``missing_since`` on the rows that name these paths.

    Called by the prune, in the same breath as the unlink, so the store and the disk never
    disagree. The stamp is written once and never overwritten: when a file went missing is a
    fact about the first time it was noticed, not about the most recent check. Rows are marked,
    never deleted — they are the evidence that the audio existed and was analysed.
    """
    # Match on path_key, and on both the given and the resolved form of each path: macOS turns
    # /var into /private/var and a prune holds whichever form its directory listing produced,
    # while the store holds whichever form the scan saw. Comparing display strings loses rows
    # that are the same file.
    from .catalog import path_key

    keys: list[str] = []
    for raw in paths:
        base = Path(raw).expanduser()
        forms = {str(base), str(base.resolve())}
        # macOS keeps /var and /private/var as two spellings of one directory, and either side
        # can hold the resolved form: a glob gives /private/var, a scan of tmp_path gives /var.
        for form in list(forms):
            forms.add(form[len("/private"):] if form.startswith("/private/") else "/private" + form)
        for form in sorted(forms):
            key = path_key(form)
            if key not in keys:
                keys.append(key)
    if not keys:
        return {}
    stamp = at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    specs = list(stores) if stores is not None else stores_for(lib)
    marked: dict[str, int] = {}
    for spec in specs:
        # The caller may already hold a connection to one of these stores; use it so the mark
        # lands in the caller's transaction rather than a second writer's.
        owned = None
        if conn is not None and Path(spec.database).resolve() == Path(lib.catalog).resolve():
            target_conn = conn
        else:
            if not spec.database.is_file():
                continue
            try:
                owned = sqlite3.connect(spec.database)
            except sqlite3.Error:
                continue
            target_conn = owned
        try:
            placeholders = ",".join("?" for _ in keys)
            cursor = target_conn.execute(
                f"UPDATE {spec.table} SET {spec.missing_column} = ? "
                f"WHERE path_key IN ({placeholders}) AND {spec.missing_column} IS NULL",
                [stamp, *keys],
            )
            if owned is not None:
                owned.commit()
            if cursor.rowcount:
                marked[spec.label] = cursor.rowcount
        except sqlite3.Error:
            if owned is not None:
                owned.rollback()
        finally:
            if owned is not None:
                owned.close()
    return marked
