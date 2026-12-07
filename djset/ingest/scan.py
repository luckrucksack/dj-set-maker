from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import sqlite3
import uuid

from djset.errors import DecodeError
from djset.ingest.probe import SUPPORTED_EXTS, probe_file
from djset.store import db
from djset.store.queries import find_by_hash, find_by_path, insert_track, update_track
from djset.types import Track


@dataclass(slots=True)
class ScanResult:
    added: int = 0
    updated: int = 0
    skipped: int = 0
    unsupported: int = 0
    tracks: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)


def _should_skip_parts(parts: tuple[str, ...]) -> bool:
    return any(part.startswith(".") or part == "__pycache__" for part in parts)


def _collect_files(paths: list[Path], recursive: bool) -> list[Path]:
    collected: list[Path] = []
    for raw_path in paths:
        root = Path(raw_path)
        if root.is_dir():
            iterator = root.rglob("*") if recursive else root.iterdir()
            for candidate in iterator:
                rel_parts = candidate.relative_to(root).parts
                if _should_skip_parts(rel_parts):
                    continue
                if candidate.is_file():
                    collected.append(candidate)
        elif root.is_file():
            if root.name.startswith(".") or "__pycache__" in root.parts:
                continue
            collected.append(root)
        else:
            raise FileNotFoundError(f"Path does not exist: {root}")
    collected.sort(key=str)
    return collected


def _check_duplicate_hash(
    conn: sqlite3.Connection,
    content_hash: str,
    track_id: str,
    resolved_path: Path,
    warnings: list[dict],
) -> None:
    for other in find_by_hash(conn, content_hash):
        if other.track_id != track_id and other.path != resolved_path:
            warnings.append(
                {
                    "code": "duplicate-audio",
                    "message": f"{resolved_path} duplicates {other.track_id}",
                    "track_id": track_id,
                }
            )
            break


def scan(
    conn: sqlite3.Connection,
    paths: list[Path],
    recursive: bool = True,
) -> ScanResult:
    """Walk paths, probe supported audio files, and upsert track rows."""
    result = ScanResult()
    files = _collect_files(paths, recursive=recursive)

    for file_path in files:
        if file_path.suffix.lower() not in SUPPORTED_EXTS:
            result.unsupported += 1
            continue

        resolved = file_path.resolve()
        existing = find_by_path(conn, str(resolved))
        if existing is not None:
            stat = resolved.stat()
            if (
                existing.size_bytes == stat.st_size
                and existing.mtime_ns == stat.st_mtime_ns
            ):
                result.skipped += 1
                result.tracks.append(
                    {
                        "track_id": existing.track_id,
                        "path": str(resolved),
                        "status": "skipped",
                    }
                )
                continue

        try:
            probed = probe_file(resolved)
        except DecodeError as exc:
            result.unsupported += 1
            result.warnings.append(
                {
                    "code": "decode-error",
                    "message": str(exc),
                    "track_id": None,
                }
            )
            continue

        now = db.utcnow()
        if existing is None:
            track_id = uuid.uuid4().hex
            _check_duplicate_hash(
                conn, probed.content_hash, track_id, resolved, result.warnings
            )
            track = Track(
                track_id=track_id,
                path=resolved,
                content_hash=probed.content_hash,
                format=probed.format,
                duration_s=probed.duration_s,
                sample_rate=probed.sample_rate,
                channels=probed.channels,
                bitrate_kbps=probed.bitrate_kbps,
                size_bytes=probed.size_bytes,
                mtime_ns=probed.mtime_ns,
                added_at=now,
                updated_at=now,
            )
            insert_track(conn, track)
            result.added += 1
            status = "added"
        else:
            track_id = existing.track_id
            _check_duplicate_hash(
                conn, probed.content_hash, track_id, resolved, result.warnings
            )
            track = Track(
                track_id=track_id,
                path=resolved,
                content_hash=probed.content_hash,
                format=probed.format,
                duration_s=probed.duration_s,
                sample_rate=probed.sample_rate,
                channels=probed.channels,
                bitrate_kbps=probed.bitrate_kbps,
                size_bytes=probed.size_bytes,
                mtime_ns=probed.mtime_ns,
                added_at=existing.added_at,
                updated_at=now,
            )
            update_track(conn, track)
            result.updated += 1
            status = "updated"

        result.tracks.append(
            {
                "track_id": track_id,
                "path": str(resolved),
                "status": status,
            }
        )

    return result
