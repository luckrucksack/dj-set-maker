"""Walk a tree and record what is in it, without touching it.

The source library is the one thing in this project that cannot be regenerated, and it lives on
a drive that may be read-only, may unmount mid-run, and may be bigger than the free space on
this Mac. So ``scan`` is built around three rules:

1. **Open for reading, never for writing.** No rename, no retag, no sidecar next to the audio.
   Everything learned goes into the catalog in ``~/.local/share/djset/library/``.
2. **Classify with ffprobe, not by extension.** An ``.mp3`` that is really an M4A, a ``.wma``
   with no extension, a ``.flac`` with an ID3 header — ffprobe says what the container and codec
   actually are, and the catalog records both. Extension is recorded only as what the filename
   claims.
3. **Decode, don't trust the header.** A truncated MP3 has a perfectly valid first frame and a
   duration that lies. The only way to know is to decode the whole thing and listen to ffmpeg
   complain: ``ffmpeg -v error -i file -f null -`` writes nothing and reports every broken frame.
   That is the corrupt/truncated flag, and it is a measurement, not a guess.

Resumability: a file whose size and mtime are unchanged and whose decode check already ran is
skipped. ``--recheck`` forces the decode pass again. A second scan of an unchanged tree costs a
stat per file.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from djset.ingest.probe import content_hash
import logging

from . import catalog, tags
from .paths import LibraryPaths

__all__ = ["ScanReport", "scan", "ffprobe", "decode_check", "AUDIO_EXTS"]

logger = logging.getLogger(__name__)

#: What the filename may claim. ffprobe has the final word; this only decides what to ask it
#: about, so a stray ``.jpg`` costs one extension check rather than a subprocess.
AUDIO_EXTS: frozenset[str] = frozenset(
    {
        ".mp3", ".m4a", ".mp4", ".aac", ".flac", ".wav", ".aiff", ".aif", ".aifc",
        ".ogg", ".oga", ".opus", ".wma", ".ape", ".wv", ".mpc", ".m4b", ".alac",
        ".dsf", ".dff", ".shn", ".caf", ".au", ".mid", ".midi",
    }
)

_FFPROBE = shutil.which("ffprobe") or "ffprobe"
_FFMPEG = shutil.which("ffmpeg") or "ffmpeg"


@dataclass(slots=True)
class ScanReport:
    root: str
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    non_audio: int = 0
    unreadable: int = 0
    decode_failed: int = 0
    missing: int = 0
    bytes_hashed: int = 0
    warnings: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "root": self.root,
            "added": self.added,
            "updated": self.updated,
            "unchanged": self.unchanged,
            "non_audio": self.non_audio,
            "unreadable": self.unreadable,
            "decode_failed": self.decode_failed,
            "missing": self.missing,
            "bytes_hashed": self.bytes_hashed,
            "warnings": self.warnings,
            "errors": self.errors,
        }


def ffprobe(path: Path) -> dict[str, Any] | None:
    """Container and first audio stream, or ``None`` if ffprobe cannot see audio in it."""
    proc = subprocess.run(
        [
            _FFPROBE, "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", "-i", str(path),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    streams = data.get("streams") or []
    audio = next(
        (s for s in streams if s.get("codec_type") == "audio"),
        None,
    )
    if audio is None:
        return None
    fmt = data.get("format") or {}

    def _float(value: Any) -> float | None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _int(value: Any) -> int | None:
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None

    duration = _float(fmt.get("duration")) or _float(audio.get("duration"))
    bitrate = _int(audio.get("bit_rate")) or _int(fmt.get("bit_rate"))
    return {
        "container": (fmt.get("format_name") or "").split(",")[0] or None,
        "codec": audio.get("codec_name"),
        "sample_rate": _int(audio.get("sample_rate")),
        "channels": _int(audio.get("channels")),
        "bitrate_kbps": (bitrate // 1000) if bitrate else None,
        "duration_s": duration,
        "audio_streams": sum(1 for s in streams if s.get("codec_type") == "audio"),
    }


def decode_check(
    path: Path, declared_s: float | None = None
) -> tuple[bool, str | None, float | None]:
    """Decode the whole file to nothing. Returns (ok, complaint, decoded_seconds).

    Two signals, because one is not enough:

    * **ffmpeg's own complaints.** ``-xerror`` stops at the first error; any stderr output at
      ``-v error`` is a failure. This catches garbage, a wrong container, a missing header.
    * **How much audio actually came out.** A truncated MP3 is the case ffmpeg does *not*
      complain about: the Xing header still claims ten seconds, the first frames decode
      cleanly, and the decoder simply runs out of file. Measured on a fixture truncated to
      20,000 bytes: declared 10.00 s, decoded 1.20 s, stderr empty, exit 0. So the decoded
      length is compared with the declared one and a shortfall beyond
      ``max(1.0 s, 1 %)`` is a truncation. The percentage covers a VBR header that guesses
      duration badly; the floor covers a 20-second clip where 1 % is 0.2 s.

    ``-progress pipe:1`` is how the decoded length is read without a second decode: ffmpeg
    writes ``out_time_us`` to stdout as it goes, and the last one is the end of the audio.
    """
    try:
        proc = subprocess.run(
            [
                _FFMPEG, "-hide_banner", "-v", "error", "-xerror",
                "-progress", "pipe:1", "-nostats",
                "-i", str(path), "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            timeout=900,
        )
    except subprocess.TimeoutExpired:
        return False, "decode timed out after 900 s", None

    decoded_s: float | None = None
    for line in reversed((proc.stdout or "").splitlines()):
        if line.startswith("out_time_us="):
            try:
                decoded_s = int(line.split("=", 1)[1]) / 1_000_000.0
            except ValueError:
                decoded_s = None
            break

    message = (proc.stderr or "").strip()
    if proc.returncode != 0 or message:
        first = message.splitlines()[0] if message else f"exit {proc.returncode}"
        return False, first[:300], decoded_s
    if declared_s and decoded_s is not None:
        tolerance = max(1.0, 0.01 * float(declared_s))
        if decoded_s + tolerance < float(declared_s):
            return (
                False,
                f"truncated: decoded {decoded_s:.2f} s of a declared {declared_s:.2f} s",
                decoded_s,
            )
    return True, None, decoded_s


def _audio_candidates(root: Path, *, follow_symlinks: bool = False):
    """Yield (path, stat) for files that claim to be audio, skipping hidden dirs."""
    stack = [root]
    while stack:
        directory = stack.pop()
        try:
            entries = list(os.scandir(directory))
        except OSError as exc:
            logger.warning("cannot list %s: %s", directory, exc)
            continue
        for entry in entries:
            name = entry.name
            if name.startswith("."):
                continue
            try:
                if entry.is_dir(follow_symlinks=follow_symlinks):
                    if name in ("__MACOSX", "$RECYCLE.BIN", "System Volume Information"):
                        continue
                    stack.append(Path(entry.path))
                    continue
                if not entry.is_file(follow_symlinks=follow_symlinks):
                    continue
                if Path(name).suffix.lower() not in AUDIO_EXTS:
                    continue
                stat = entry.stat(follow_symlinks=follow_symlinks)
            except OSError:
                continue
            yield Path(entry.path), stat


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _scan_one(
    path: Path,
    stat: os.stat_result,
    *,
    root: Path,
    recheck: bool,
    decode: bool,
    existing: sqlite3.Row | None,
) -> dict[str, Any]:
    """Everything known about one file, as a catalog row. Pure: no database access."""
    now = _now()
    row: dict[str, Any] = {
        "path": str(path),
        "path_key": catalog.path_key(path),
        "root": str(root),
        "volume": str(stat.st_dev),
        "size_bytes": int(stat.st_size),
        "mtime_ns": int(stat.st_mtime_ns),
        "ext": path.suffix.lower().lstrip(".") or None,
        "last_seen_at": now,
        "missing_at": None,
        "first_seen_at": (existing["first_seen_at"] if existing is not None else now),
    }

    unchanged = (
        existing is not None
        and int(existing["size_bytes"]) == int(stat.st_size)
        and int(existing["mtime_ns"]) == int(stat.st_mtime_ns)
        and existing["content_hash"] is not None
        and existing["probe_ok"]
        and (not decode or existing["decode_ok"] is not None)
        and not recheck
    )
    if unchanged:
        return {**row, "__unchanged__": True, "__decode_failed__": False}

    row["content_hash"] = content_hash(path)
    probed = ffprobe(path)
    if probed is None:
        row.update(
            probe_ok=0,
            probe_error="ffprobe found no audio stream",
            container=None, codec=None, sample_rate=None, channels=None,
            bitrate_kbps=None, duration_s=None,
        )
    else:
        row.update(probe_ok=1, probe_error=None, **probed)
        row.pop("audio_streams", None)

    raw = tags.read_tags(path)
    canon = tags.canonical(raw)
    row.update(
        raw_tags=tags.tags_json(raw),
        tag_title=canon.get("title"),
        tag_artist=canon.get("artist"),
        tag_album=canon.get("album"),
        tag_albumartist=canon.get("albumartist"),
        tag_year=canon.get("year"),
        tag_date=canon.get("date"),
        tag_track=canon.get("track"),
        tag_disc=canon.get("disc"),
        tag_genre=canon.get("genre"),
        tag_comment=canon.get("comment"),
        tag_isrc=canon.get("isrc"),
        tag_compilation=canon.get("compilation"),
    )

    if decode:
        ok, message, decoded_s = decode_check(path, row.get("duration_s"))
        row["decode_ok"] = 1 if ok else 0
        row["decode_error"] = message
        if decoded_s is not None and row.get("duration_s") is None:
            # A container with no declared duration (a raw ADTS stream, some WAVs) still has
            # a measured one, and the catalog should carry it.
            row["duration_s"] = decoded_s
    else:
        row["decode_ok"] = None
        row["decode_error"] = None

    row["__unchanged__"] = False
    row["__decode_failed__"] = row["decode_ok"] == 0
    return row


def scan(
    conn: sqlite3.Connection,
    root: Path | str,
    *,
    recheck: bool = False,
    decode: bool = True,
    jobs: int = 4,
    follow_symlinks: bool = False,
    limit: int | None = None,
    progress: Any = None,
) -> ScanReport:
    """Index every audio file under ``root``. Read-only on the source."""
    root_path = Path(root).expanduser()
    if not root_path.exists():
        from djset.errors import LibraryError

        raise LibraryError(f"scan root does not exist: {root_path}")
    if not root_path.is_dir():
        from djset.errors import LibraryError

        raise LibraryError(f"scan root is not a directory: {root_path}")
    absolute_root = root_path if root_path.is_absolute() else root_path.resolve()
    report = ScanReport(root=str(absolute_root))

    candidates = list(_audio_candidates(absolute_root, follow_symlinks=follow_symlinks))
    candidates.sort(key=lambda pair: str(pair[0]))
    if limit is not None:
        candidates = candidates[:limit]
    seen_keys: set[str] = set()

    existing_by_key: dict[str, sqlite3.Row] = {
        row["path_key"]: row
        for row in conn.execute(
            "SELECT * FROM file WHERE root = ?", (str(absolute_root),)
        ).fetchall()
    }

    def work(pair: tuple[Path, os.stat_result]) -> dict[str, Any] | None:
        path, stat = pair
        # sqlite3 connections are main-thread objects; the worker only does I/O and decoding,
        # and hands back a row for the main thread to write.
        existing = existing_by_key.get(catalog.path_key(path))
        try:
            return _scan_one(
                path, stat, root=absolute_root, recheck=recheck, decode=decode,
                existing=existing,
            )
        except OSError as exc:
            return {"__error__": f"{path}: {exc}", "path": str(path)}

    workers = max(1, min(jobs, 16))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for index, row in enumerate(pool.map(work, candidates), start=1):
            if row is None:
                continue
            if "__error__" in row:
                report.unreadable += 1
                report.errors.append({"code": "unreadable", "message": row["__error__"]})
                continue
            unchanged = row.pop("__unchanged__", False)
            decode_failed = row.pop("__decode_failed__", False)
            seen_keys.add(row["path_key"])
            if unchanged:
                conn.execute(
                    "UPDATE file SET last_seen_at = ?, missing_at = NULL WHERE path_key = ?",
                    (row["last_seen_at"], row["path_key"]),
                )
                report.unchanged += 1
            else:
                existing_id = conn.execute(
                    "SELECT file_id FROM file WHERE path_key = ?", (row["path_key"],)
                ).fetchone()
                row["file_id"] = (
                    str(existing_id["file_id"]) if existing_id else uuid.uuid4().hex
                )
                if existing_id is None:
                    report.added += 1
                else:
                    report.updated += 1
                report.bytes_hashed += int(row["size_bytes"])
                catalog.upsert_file(conn, row)
                if not row.get("probe_ok"):
                    report.warnings.append(
                        {"code": "probe-failed", "message": row.get("probe_error"),
                         "path": row["path"]}
                    )
                if decode_failed:
                    report.decode_failed += 1
                    report.warnings.append(
                        {"code": "decode-failed",
                         "message": row.get("decode_error"), "path": row["path"]}
                    )
            if index % 100 == 0:
                conn.commit()
                if progress is not None:
                    progress(index, len(candidates))
    conn.commit()

    # Anything previously found under this root and not seen this time is missing, not deleted.
    # The row keeps its identity, its claims and its sidecar: a drive that is merely unplugged
    # must not cost the metadata, and a file that comes back must not be re-identified.
    if limit is None:
        for row in conn.execute(
            "SELECT path_key, path FROM file WHERE root = ? AND missing_at IS NULL",
            (str(absolute_root),),
        ).fetchall():
            if row["path_key"] not in seen_keys:
                conn.execute(
                    "UPDATE file SET missing_at = ? WHERE path_key = ?",
                    (_now(), row["path_key"]),
                )
                report.missing += 1
        conn.commit()

    return report
