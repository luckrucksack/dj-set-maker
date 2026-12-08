"""Fetch: turn the acquisition list into audio, one preview at a time.

The list says what he played. This module goes and gets a 30-second preview of it, from the iTunes
Search API (keyless, no token), and writes it under the library home with a sidecar that records
exactly which acquisition row it answers and how the match was decided.

Three rules, and they are all about not lying later:

**Nothing is accepted because it was the top hit.** :func:`djset.library.itunes.decide` scores the
artist and the title separately and refuses a title-only match as a probable cover. A wrong cover in
the library is worse than a gap in it, so ambiguous rows are *named in the report* and left without
audio.

**Provenance survives the file.** Each preview gets a sidecar with the acquisition row (rank, artist,
track, plays, loved), the iTunes ids, the scores, and the runners-up. The sidecar deliberately says
``itunes-preview`` and a duration, not "this is the track": whether a 30-second source is a source or
a sample is Chris's call, and the schema does not pre-empt it.

**Resumable and polite.** Searches go through the shared :class:`~djset.library.net.PoliteHTTP`
cache (90 days) and its per-host rate limit; previews themselves are not cached in ``net_cache``
because that column is text, so the file on disk is the cache. A row whose sidecar already says
``accepted`` is not fetched again, and the same preview URL is never written twice.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from ..errors import LibraryError, NetworkError
from . import catalog, itunes
from .acquire import Entry
from .net import PoliteHTTP
from .paths import LibraryPaths

__all__ = ["FetchReport", "MIN_FREE_BYTES", "PruneReport", "fetch", "previews_dir",
           "prune_previews", "safe_name"]

_SCHEMA = 1

#: Disk is the binding constraint, not time. 186 previews measured at ~0.92 MB each means the whole
#: 6,513-row list is ~6.0 GB, on a machine that had 9.3 GiB free with 819 MB of render WAVs already
#: on it. So the fetch refuses to run itself out of space: below this floor it stops *before* the
#: next download, leaving a consistent directory and a report that says why. A half-written m4a is
#: worse than a missing one, and a missing one costs one request to get back.
MIN_FREE_BYTES = int(3.5 * 1024**3)
_UNSAFE = re.compile(r"[^A-Za-z0-9 ._&'()-]+")
_SUFFIXES = (".m4a", ".mp3", ".aac", ".m4v", ".mp4")


def _free(free_bytes: Callable[[], int] | None, directory: Path) -> int:
    """Free bytes on the volume the previews live on. Injectable so the floor can be tested."""
    if free_bytes is not None:
        return int(free_bytes())
    probe = directory if directory.exists() else directory.parent
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return int(shutil.disk_usage(probe).free)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def previews_dir(lib: LibraryPaths) -> Path:
    return lib.home / "previews"


def safe_name(text: str, *, limit: int = 60) -> str:
    """A filename that survives APFS, SMB and a shell, and still reads like the track."""
    cleaned = _UNSAFE.sub(" ", text.replace("/", " ").replace(":", " "))
    return " ".join(cleaned.split())[:limit].strip(" .") or "unknown"


def _extension(url: str) -> str:
    path = url.split("?")[0].lower()
    for suffix in _SUFFIXES:
        if path.endswith(suffix):
            return suffix
    return ".m4a"


def _sidecar_paths(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(directory.glob("*.json"))


def _load_sidecars(directory: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in _sidecar_paths(directory):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            payload["_sidecar"] = str(path)
            out.append(payload)
    return out


@dataclass(slots=True)
class FetchReport:
    considered: int = 0
    fetched: int = 0
    ambiguous: int = 0
    not_found: int = 0
    no_preview: int = 0
    duplicates: int = 0
    already: int = 0
    refetched: int = 0
    known: int = 0
    stopped_for_disk: bool = False
    remaining: int = 0
    free_bytes: int = 0
    skipped_owned: int = 0
    bytes_written: int = 0
    requests: int = 0
    cache_hits: int = 0
    dry_run: bool = False
    ambiguous_rows: list[dict[str, Any]] = field(default_factory=list)
    not_found_rows: list[dict[str, Any]] = field(default_factory=list)
    no_preview_rows: list[dict[str, Any]] = field(default_factory=list)
    fetched_rows: list[dict[str, Any]] = field(default_factory=list)
    directory: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "considered": self.considered,
            "fetched": self.fetched,
            "ambiguous": self.ambiguous,
            "not_found": self.not_found,
            "no_preview": self.no_preview,
            "duplicates": self.duplicates,
            "already": self.already,
            "refetched": self.refetched,
            "known": self.known,
            "stopped_for_disk": self.stopped_for_disk,
            "remaining": self.remaining,
            "free_bytes": self.free_bytes,
            "skipped_owned": self.skipped_owned,
            "bytes_written": self.bytes_written,
            "requests": self.requests,
            "cache_hits": self.cache_hits,
            "dry_run": self.dry_run,
            "directory": self.directory,
            "ambiguous_rows": self.ambiguous_rows,
            "not_found_rows": self.not_found_rows,
            "no_preview_rows": self.no_preview_rows,
            "fetched_rows": self.fetched_rows,
        }


def _decide(
    http: PoliteHTTP, entry: Entry
) -> tuple[itunes.Decision, int]:
    """Ask up to two readings; return the best decision and how many searches it cost."""
    best: itunes.Decision | None = None
    searches = 0
    for artist, track in itunes.queries(entry.artist, entry.track):
        raws = itunes.search(http, artist, track)
        searches += 1
        decision = itunes.decide(entry.artist, entry.track, raws)
        if decision.accepted:
            return decision, searches
        if best is None or _strength(decision) > _strength(best):
            best = decision
    return best or itunes.Decision("not_found", "no query could be built"), searches


def _strength(decision: itunes.Decision) -> float:
    return decision.chosen.score if decision.chosen is not None else -1.0


def _write_sidecar(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def fetch(
    entries: Sequence[Entry],
    lib: LibraryPaths,
    http: PoliteHTTP,
    *,
    top: int = 200,
    dry_run: bool = False,
    min_free_bytes: int = MIN_FREE_BYTES,
    free_bytes: Callable[[], int] | None = None,
    retry_known: bool = False,
    conn: sqlite3.Connection | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> FetchReport:
    """Fetch previews for the first ``top`` rows that do not already have one."""
    report = FetchReport(dry_run=dry_run)
    directory = previews_dir(lib)
    report.directory = str(directory)
    existing = _load_sidecars(directory)

    by_row: dict[tuple[str, str], dict[str, Any]] = {}
    by_url: dict[str, str] = {}
    for sidecar in existing:
        row = sidecar.get("acquisition") or {}
        key = (str(row.get("artist") or ""), str(row.get("track") or ""))
        if key != ("", ""):
            by_row[key] = sidecar
        url = str(sidecar.get("preview_url") or "")
        name = (sidecar.get("file") or {}).get("name")
        # Only a preview that is still on disk can answer another row. A pruned file's sidecar
        # still names the URL, and treating that as "we already have it" would leave the row with
        # a pointer to nothing.
        if url and name and (directory / str(name)).is_file():
            by_url[url] = str(name)

    known = catalog.fetch_outcomes(conn) if conn is not None else {}
    queue = [entry for entry in entries if not entry.in_library][:top]
    report.considered = len(queue)

    for index, entry in enumerate(queue, start=1):
        key = (entry.artist, entry.track)
        previous = by_row.get(key)
        if previous is not None and previous.get("state") in ("accepted", "duplicate"):
            # Match on the acquisition row, not on a filename guess: the sidecar's ``acquisition``
            # block *is* the row. Skipping requires the audio to still exist, because previews are
            # disposable — a pruned file is re-derivable and the honest answer is to fetch it
            # again, not to claim a file that is not there.
            recorded = (previous.get("file") or {}).get("name")
            if recorded and (directory / str(recorded)).is_file():
                report.already += 1
                if progress is not None and (index % 10 == 0 or index == len(queue)):
                    progress(index, len(queue))
                continue
            report.refetched += 1

        prior = known.get(key)
        if prior is not None and not retry_known and prior["state"] in (
            "not_found", "no_preview", "ambiguous"
        ):
            # A durable miss: iTunes said no, and saying no again tomorrow costs the same request
            # and produces the same answer. The row stays visible in the report as a fact about
            # the collection; ``--retry-known`` is the deliberate way to ask again.
            report.known += 1
            if progress is not None and (index % 10 == 0 or index == len(queue)):
                progress(index, len(queue))
            continue

        decision, _ = _decide(http, entry)
        row_meta = {
            "rank": index,
            "artist": entry.artist,
            "track": entry.track,
            "plays": entry.plays,
            "loved": entry.loved,
        }

        if not decision.accepted:
            state = (
                decision.state
                if decision.state in ("ambiguous", "no_preview")
                else "not_found"
            )
            if state == "no_preview":
                report.no_preview += 1
                report.no_preview_rows.append(
                    {"artist": entry.artist, "track": entry.track, "reason": decision.reason}
                )
            elif state == "ambiguous":
                report.ambiguous += 1
                report.ambiguous_rows.append(
                    {
                        "artist": entry.artist,
                        "track": entry.track,
                        "reason": decision.reason,
                        "candidates": [c.evidence() for c in decision.runners_up][:5]
                        or ([decision.chosen.evidence()] if decision.chosen else []),
                    }
                )
            else:
                report.not_found += 1
                report.not_found_rows.append(
                    {"artist": entry.artist, "track": entry.track, "reason": decision.reason}
                )
            if not dry_run:
                directory.mkdir(parents=True, exist_ok=True)
                stem = f"{safe_name(entry.artist)} - {safe_name(entry.track)}"
                _write_sidecar(
                    directory / f"{stem}.json",
                    {
                        "schema": _SCHEMA,
                        "state": state,
                        "source": "itunes-preview",
                        "checked_at": _now(),
                        "acquisition": row_meta,
                        "reason": decision.reason,
                        "match": decision.chosen.evidence() if decision.chosen else None,
                        "runners_up": [c.evidence() for c in decision.runners_up],
                    },
                )
            if progress is not None and (index % 10 == 0 or index == len(queue)):
                progress(index, len(queue))
            continue

        chosen = decision.chosen
        assert chosen is not None
        if chosen.preview_url in by_url:
            report.duplicates += 1
            if not dry_run:
                directory.mkdir(parents=True, exist_ok=True)
                stem = f"{safe_name(entry.artist)} - {safe_name(entry.track)}"
                _write_sidecar(
                    directory / f"{stem}.json",
                    {
                        "schema": _SCHEMA,
                        "state": "duplicate",
                        "source": "itunes-preview",
                        "checked_at": _now(),
                        "acquisition": row_meta,
                        "reason": f"the same preview already answers another row: "
                        f"{by_url[chosen.preview_url]}",
                        "preview_url": chosen.preview_url,
                        "file": {"name": by_url[chosen.preview_url]},
                        "match": chosen.evidence(),
                    },
                )
            if progress is not None and (index % 10 == 0 or index == len(queue)):
                progress(index, len(queue))
            continue

        digest = hashlib.sha1(chosen.preview_url.encode("utf-8")).hexdigest()[:8]
        stem = f"{safe_name(entry.artist)} - {safe_name(entry.track)} [{digest}]"
        filename = stem + _extension(chosen.preview_url)
        report.fetched += 1
        report.fetched_rows.append(
            {
                "artist": entry.artist,
                "track": entry.track,
                "file": filename,
                "score": round(chosen.score, 4),
                "itunes_artist": chosen.artist,
                "itunes_track": chosen.track,
            }
        )
        if dry_run:
            by_url[chosen.preview_url] = filename
            if progress is not None and (index % 10 == 0 or index == len(queue)):
                progress(index, len(queue))
            continue

        free = _free(free_bytes, directory)
        report.free_bytes = free
        if free < min_free_bytes:
            # Stop before the write, not during it. Nothing is half-written, the sidecars already
            # on disk stay consistent, and re-running later resumes at this row.
            report.stopped_for_disk = True
            report.remaining = len(queue) - index + 1
            report.fetched -= 1
            report.fetched_rows.pop()
            break

        directory.mkdir(parents=True, exist_ok=True)
        status, body = http.get_bytes(chosen.preview_url)
        if status != 200 or not body:
            raise NetworkError(
                f"iTunes answered {status} for a preview of {entry.artist} — {entry.track}"
            )
        target = directory / filename
        tmp = target.with_suffix(target.suffix + ".part")
        tmp.write_bytes(body)
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
        if conn is not None and not dry_run:
            # The audio is on disk again. If a row was stamped missing for this exact path, the
            # stamp is now false and would hide a file that exists from every read that trusts it.
            from . import verify as verify_mod

            verify_mod.clear_missing(lib, [target], conn=conn)
        report.bytes_written += len(body)
        by_url[chosen.preview_url] = filename
        _write_sidecar(
            directory / f"{stem}.json",
            {
                "schema": _SCHEMA,
                "state": "accepted",
                "source": "itunes-preview",
                "fetched_at": _now(),
                "acquisition": row_meta,
                "preview_url": chosen.preview_url,
                "duration_s": chosen.preview_seconds,
                "match": chosen.evidence(),
                "runners_up": [c.evidence() for c in decision.runners_up],
                "file": {
                    "name": filename,
                    "bytes": len(body),
                    "sha256": hashlib.sha256(body).hexdigest(),
                },
            },
        )
        if progress is not None and (index % 10 == 0 or index == len(queue)):
            progress(index, len(queue))

    if conn is not None and not dry_run:
        # Record what iTunes said, including the refusals: a delisted track must not be re-asked
        # six thousand times, and the gap has to be visible as a fact about the collection.
        at = _now()
        for row in report.fetched_rows:
            catalog.record_fetch(conn, artist=row["artist"], track=row["track"],
                                 state="accepted", file_name=row["file"], at=at)
        for row in report.ambiguous_rows:
            catalog.record_fetch(conn, artist=row["artist"], track=row["track"],
                                 state="ambiguous", reason=row["reason"],
                                 detail=row.get("candidates"), at=at)
        for row in report.no_preview_rows:
            catalog.record_fetch(conn, artist=row["artist"], track=row["track"],
                                 state="no_preview", reason=row["reason"], at=at)
        for row in report.not_found_rows:
            catalog.record_fetch(conn, artist=row["artist"], track=row["track"],
                                 state="not_found", reason=row["reason"], at=at)

    if not report.free_bytes:
        report.free_bytes = _free(free_bytes, directory)
    report.requests = http.requests
    report.cache_hits = http.cache_hits
    return report


PRUNE_HOLD_NAME = ".prune-hold.json"


def prune_hold(lib: LibraryPaths) -> dict[str, Any] | None:
    """Return the standing hold on this preview directory, if one is in force.

    A preview is disposable *after* whatever needs it has finished reading it, not before, and
    only the workstream that is reading it knows when that is. So the hold is a file rather than
    a memory: a directory that another process depends on cannot be emptied by someone who did
    not know they existed. Lifting it is deleting the file, which is the one act that should be
    deliberate.
    """
    path = previews_dir(lib) / PRUNE_HOLD_NAME
    if not path.is_file():
        return None
    try:
        held = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {"path": str(path), "reason": "unreadable hold file"}
    if not isinstance(held, dict):
        return {"path": str(path), "reason": "unreadable hold file"}
    held.setdefault("path", str(path))
    return held


@dataclass(slots=True)
class PruneReport:
    """What a prune removed, and what it deliberately left alone."""

    files: int = 0
    bytes: int = 0
    sidecars: int = 0
    unaccounted: list[str] = field(default_factory=list)
    dry_run: bool = False
    directory: str = ""
    held: dict[str, Any] | None = None
    marked: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "files": self.files,
            "bytes": self.bytes,
            "sidecars": self.sidecars,
            "unaccounted": self.unaccounted,
            "dry_run": self.dry_run,
            "directory": self.directory,
            "held": self.held,
            "marked": self.marked,
        }


def prune_previews(
    lib: LibraryPaths,
    *,
    dry_run: bool = False,
    conn: sqlite3.Connection | None = None,
) -> PruneReport:
    """Delete preview audio, keep every sidecar.

    Previews are disposable by design: they are re-derivable from iTunes at any time, and the
    durable artifacts are the sidecars (what matched, how confident, which acquisition row), the
    catalog rows, the features and the acquisition list. None of those live in the audio file.

    Only audio that a sidecar names is deleted — a file with no sidecar is unaccounted for and is
    reported rather than removed, because a prune must never be able to delete something it cannot
    explain. Nothing here touches ``~/Music/djset-mashups/renders.json``: that is a slot-name
    registry for renders, and deleting render audio must not delete its entries.
    """
    directory = previews_dir(lib)
    hold = prune_hold(lib)
    if hold is not None and not dry_run:
        reason = hold.get("reason") or "no reason given"
        who = hold.get("held_by") or "another process"
        raise LibraryError(
            f"prune refused: {who} has a hold on {directory} ({reason}). "
            f"A preview is disposable once its loops and metadata are durable, not while "
            f"something is still reading it. Lift the hold with: rm {hold['path']}"
        )
    report = PruneReport(dry_run=dry_run, directory=str(directory), held=hold)
    named: set[str] = set()
    counted: set[str] = set()
    deleted: list[Path] = []
    for sidecar in _load_sidecars(directory):
        report.sidecars += 1
        name = (sidecar.get("file") or {}).get("name")
        if not name:
            continue
        named.add(str(name))
        target = directory / str(name)
        if not target.is_file() or str(target) in counted:
            # Two sidecars can name one file when a row was re-decided under a new sidecar key.
            # Counting it twice would overstate what a prune frees, and a number that is not
            # what it says is worse than no number.
            continue
        counted.add(str(target))
        size = target.stat().st_size
        report.files += 1
        report.bytes += size
        if not dry_run:
            target.unlink()
            deleted.append(target)
    if directory.is_dir():
        for path in sorted(directory.iterdir()):
            if path.suffix.lower() in _SUFFIXES and path.name not in named:
                report.unaccounted.append(path.name)
    if not dry_run and deleted:
        # The store changes with the disk, in the same operation. A prune that deletes files and
        # leaves rows looking healthy is the bug the reconcile exists to detect; marking here
        # means the detector has nothing to find on a healthy machine. Rows are stamped, never
        # removed: they are the evidence that the audio existed and was analysed.
        from . import verify as verify_mod

        report.marked = verify_mod.mark_missing(lib, deleted, conn=conn)
        if conn is not None:
            # The caller handed us its transaction; the mark is part of the prune, so it commits
            # with it rather than waiting for a caller that may never commit.
            conn.commit()
    return report
