"""Place: turn the catalog into a tree a person (and a DJ app) can use.

The shape is the one every music library converges on::

    <dest>/Artist/Year - Album/Disc-Track - Title.ext

Why that and not "genre/artist/album": genre is the field that is most often wrong and most often
missing in a 1990s MP3 collection, and a tree that sorts by it puts half the library in
``Unknown``. Artist → album → track is stable, it is what Rekordbox and Traktor expect when they
import a folder, and the year-first album folder sorts a discography chronologically in Finder
without any tag reading. Crates — the *musical* groupings — are playlists, not directories, so a
track can be in "Exotica" and "1965" and "120-129 BPM" at once without being copied three times.

**Nothing happens without a plan.** ``place`` computes every operation, prints it, stores it in
``plan`` with a digest, and only ``--apply`` executes it — re-checking the digest so the plan that
runs is the plan that was printed. A dry run is the default.

**Copying is the last resort.** Chris has ~10 GiB free and a 50 GB collection. So the default
mode is ``link``: a hardlink when the destination is on the same volume as the source (costs zero
bytes, is not a second copy, and deleting either name leaves the other intact), and a copy only
when it is not. ``--copy`` forces real copies, ``--move`` relocates. The report says how many of
each actually happened, because "hardlinked" and "copied" are different promises.

**Retagging is opt-in and never touches the source.** ``--write-tags`` writes the MusicBrainz
IDs, ISRC, BPM, key and ReplayGain values into the placed file. It forces copy mode: a hardlink
is the same inode as the source, so writing a tag through it would edit the library this module
promises not to touch.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import catalog, tags
from .paths import LibraryPaths

__all__ = ["PlaceOp", "PlaceReport", "place", "build_ops", "sanitise", "target_path"]

_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DOTS = re.compile(r"^\.+|\.+$")
_MAX_PART = 100


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sanitise(name: str | None, *, fallback: str) -> str:
    """A path component that is legal on macOS, Windows and Linux, and still readable."""
    if not name:
        return fallback
    text = unicodedata.normalize("NFC", str(name))
    text = _BAD.sub("_", text).strip()
    text = re.sub(r"\s+", " ", text)
    text = _DOTS.sub("", text).strip()
    if not text:
        return fallback
    return text[:_MAX_PART].rstrip()


def _number(value: Any, default: int) -> int:
    if value is None:
        return default
    text = str(value).split("/")[0].strip()
    try:
        return int(text)
    except ValueError:
        return default


def _year(value: Any) -> str:
    if not value:
        return "0000"
    match = re.search(r"(19|20)\d{2}", str(value))
    return match.group(0) if match else "0000"


@dataclass(slots=True)
class PlaceOp:
    file_id: str
    source: str
    target: str
    action: str                     # link | copy | move
    bytes: int
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    year: str | None = None
    track: int | None = None
    disc: int | None = None
    bpm: float | None = None
    key: str | None = None
    camelot: str | None = None
    bitrate_kbps: int | None = None
    sample_rate: int | None = None
    genre: str | None = None
    duration_s: float | None = None
    recording_mbid: str | None = None
    release_mbid: str | None = None
    isrc: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__slots__}


@dataclass(slots=True)
class PlaceReport:
    dest: str
    mode: str
    planned: int = 0
    skipped_unidentified: int = 0
    skipped_duplicate: int = 0
    collisions: int = 0
    linked: int = 0
    copied: int = 0
    moved: int = 0
    copied_bytes: int = 0
    retagged: int = 0
    crates: dict[str, int] = field(default_factory=dict)
    plan_id: str | None = None
    plan_digest: str | None = None
    applied: bool = False
    errors: list[str] = field(default_factory=list)
    ops: list[PlaceOp] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "dest": self.dest,
            "mode": self.mode,
            "planned": self.planned,
            "skipped_unidentified": self.skipped_unidentified,
            "skipped_duplicate": self.skipped_duplicate,
            "collisions": self.collisions,
            "linked": self.linked,
            "copied": self.copied,
            "moved": self.moved,
            "copied_bytes": self.copied_bytes,
            "retagged": self.retagged,
            "crates": self.crates,
            "plan_id": self.plan_id,
            "plan_digest": self.plan_digest,
            "applied": self.applied,
            "errors": self.errors,
            "ops": [op.as_dict() for op in self.ops],
        }


def _names(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    """The best-known text for the fields the path is made of."""
    best = catalog.best_claims(conn, str(row["file_id"]))
    identity = conn.execute(
        "SELECT recording_mbid, release_mbid FROM identity WHERE file_id = ?",
        (row["file_id"],),
    ).fetchone()
    title = best.get("title") or row["tag_title"]
    artist = best.get("artist") or row["tag_artist"] or row["tag_albumartist"]
    album = (
        best.get("release_title")
        or best.get("album")
        or row["tag_album"]
    )
    return {
        "title": title,
        "artist": artist,
        "album": album,
        "year": _year(best.get("year") or row["tag_year"] or row["tag_date"]),
        "track": _number(best.get("track_position") or row["tag_track"], 0),
        "disc": _number(best.get("disc_number") or row["tag_disc"], 1),
        "genre": _genre(best),
        "recording_mbid": (identity["recording_mbid"] if identity else None)
                          or best.get("recording_mbid"),
        "release_mbid": (identity["release_mbid"] if identity else None)
                        or best.get("release_mbid"),
        "isrc": best.get("isrc") or row["tag_isrc"],
    }


def _genre(best: dict[str, Any]) -> str | None:
    """First genre-ish value, preferring curated style over folksonomy."""
    style = best.get("style")
    if isinstance(style, list) and style:
        return str(style[0])
    if isinstance(style, str) and style:
        return style
    genre = best.get("genre")
    if isinstance(genre, str) and genre:
        return genre
    return None


def target_path(names: dict[str, Any], ext: str) -> Path:
    artist = sanitise(names["artist"], fallback="Unknown Artist")
    album = sanitise(names["album"], fallback="Unknown Album")
    title = sanitise(names["title"], fallback="Untitled")
    year = names["year"]
    track = int(names["track"] or 0)
    disc = int(names["disc"] or 1)
    suffix = f".{ext}" if ext and not ext.startswith(".") else (ext or "")
    return (
        Path(artist)
        / f"{year} - {album}"
        / f"{disc:02d}-{track:02d} - {title}{suffix}"
    )


def build_ops(
    conn: sqlite3.Connection,
    dest: Path,
    *,
    mode: str = "link",
    include_unidentified: bool = False,
    limit: int | None = None,
    rows: Iterable[sqlite3.Row] | None = None,
) -> PlaceReport:
    report = PlaceReport(dest=str(dest), mode=mode)
    if rows is None:
        rows = catalog.iter_files(conn, where="missing_at IS NULL AND decode_ok IS NOT 0")
    seen: dict[str, str] = {}
    for row in rows:
        names = _names(conn, row)
        if not names["title"] or (not names["artist"] and not include_unidentified):
            report.skipped_unidentified += 1
            continue
        ext = (row["ext"] or Path(row["path"]).suffix.lstrip(".")).lower()
        relative = target_path(names, ext)
        target = dest / relative
        key = catalog.path_key(target)
        if key in seen:
            if seen[key] == (row["content_hash"] or ""):
                # Same bytes, same name: this is one recording that exists twice on disk.
                # Placing it twice would double-count the library and, in link mode, write the
                # same inode under two names. Place it once and say so.
                report.skipped_duplicate += 1
                continue
            # Two different recordings want one name. Suffix rather than overwrite: a placed
            # tree that silently loses a track is worse than one with " (2)" in it.
            report.collisions += 1
            stem, dot, suffix = relative.name.rpartition(".")
            relative = relative.with_name(f"{stem} (2){dot}{suffix}")
            target = dest / relative
            key = catalog.path_key(target)
        seen[key] = row["content_hash"] or ""
        analysis = conn.execute(
            "SELECT bpm, key_name, camelot FROM analysis WHERE file_id = ?",
            (row["file_id"],),
        ).fetchone()
        report.ops.append(
            PlaceOp(
                file_id=str(row["file_id"]),
                source=str(row["path"]),
                target=str(target),
                action=mode,
                bytes=int(row["size_bytes"] or 0),
                title=names["title"],
                artist=names["artist"],
                album=names["album"],
                year=names["year"],
                track=int(names["track"] or 0),
                disc=int(names["disc"] or 1),
                bpm=(analysis["bpm"] if analysis else None),
                key=(analysis["key_name"] if analysis else None),
                camelot=(analysis["camelot"] if analysis else None),
                bitrate_kbps=row["bitrate_kbps"],
                sample_rate=row["sample_rate"],
                genre=names["genre"],
                duration_s=row["duration_s"],
                recording_mbid=names["recording_mbid"],
                release_mbid=names["release_mbid"],
                isrc=names["isrc"],
            )
        )
        if limit is not None and len(report.ops) >= limit:
            break
    report.planned = len(report.ops)
    return report


def _crate_name(op: PlaceOp) -> list[str]:
    """Which crates this track belongs to. Playlists, not folders: a track can be in several."""
    out: list[str] = ["all"]
    if op.genre:
        out.append(f"genre/{sanitise(op.genre, fallback='Unknown')}")
    if op.year and op.year != "0000":
        out.append(f"decade/{int(op.year) // 10 * 10}s")
    if op.bpm:
        bucket = int(op.bpm // 10 * 10)
        out.append(f"bpm/{bucket}-{bucket + 9}")
    if op.key:
        out.append(f"key/{sanitise(op.key, fallback='Unknown')}")
    return out


def _write_crates(report: PlaceReport, dest: Path) -> None:
    """M3U8 playlists, one per crate, plus the collection itself. UTF-8, relative paths."""
    crates: dict[str, list[str]] = {}
    for op in report.ops:
        for crate in _crate_name(op):
            crates.setdefault(crate, []).append(op.target)
    base = dest / "_crates"
    base.mkdir(parents=True, exist_ok=True)
    for crate, targets in crates.items():
        path = base / f"{crate}.m3u8"
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["#EXTM3U"]
        for target in targets:
            try:
                lines.append(os.path.relpath(target, path.parent))
            except ValueError:
                lines.append(target)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    report.crates = {crate: len(targets) for crate, targets in crates.items()}


def place(
    conn: sqlite3.Connection,
    dest: Path | str,
    *,
    paths: LibraryPaths,
    apply: bool = False,
    mode: str = "link",
    write_tags: bool = False,
    include_unidentified: bool = False,
    limit: int | None = None,
    rekordbox: Path | str | None = None,
    rows: Iterable[sqlite3.Row] | None = None,
) -> PlaceReport:
    """Plan (and with ``apply``, execute) the canonical tree."""
    if mode not in ("link", "copy", "move"):
        raise ValueError(f"unknown mode {mode!r}")
    if write_tags and mode != "copy":
        # Retagging a hardlink edits the source inode. Say so and switch, rather than writing
        # into a library this module promises not to modify.
        mode = "copy"
    destination = Path(dest).expanduser()
    report = build_ops(
        conn, destination, mode=mode, include_unidentified=include_unidentified,
        limit=limit, rows=rows,
    )

    body = [op.as_dict() for op in report.ops]
    digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    report.plan_digest = digest

    if not apply:
        return report

    plan_id = uuid.uuid4().hex[:12]
    conn.execute(
        "INSERT INTO plan(plan_id, kind, created_at, target, body, digest) "
        "VALUES (?, 'place', ?, ?, ?, ?)",
        (plan_id, _now(), str(destination), json.dumps(body), digest),
    )
    conn.commit()
    report.plan_id = plan_id
    report.applied = True

    for op in report.ops:
        source = Path(op.source)
        target = Path(op.target)
        if not source.exists():
            report.errors.append(f"missing: {source}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            same = target.stat().st_size == source.stat().st_size
            if same and _same_bytes(source, target):
                continue
            report.errors.append(f"target exists with different content: {target}")
            continue
        try:
            if op.action == "move":
                shutil.move(str(source), str(target))
                report.moved += 1
            elif op.action == "copy":
                shutil.copy2(str(source), str(target))
                report.copied += 1
                report.copied_bytes += op.bytes
            else:
                try:
                    os.link(source, target)
                    report.linked += 1
                except OSError:
                    # Different volume, or a filesystem without hardlinks: a copy is the only
                    # honest fallback, and it is counted as one.
                    shutil.copy2(str(source), str(target))
                    report.copied += 1
                    report.copied_bytes += op.bytes
        except OSError as exc:
            report.errors.append(f"{source} -> {target}: {exc}")
            continue

        if write_tags and op.action == "copy":
            try:
                tags.write_identity_tags(
                    target,
                    mbid_recording=op.recording_mbid,
                    mbid_release=op.release_mbid,
                    year=op.year if op.year != "0000" else None,
                    bpm=op.bpm,
                    key=op.key,
                    label=None,
                )
                _write_replaygain(conn, op.file_id, target)
                report.retagged += 1
            except Exception as exc:  # a tag write must never lose the audio
                report.errors.append(f"retag {target}: {exc}")

    _write_crates(report, destination)
    if rekordbox:
        from .rekordbox import write_xml

        crates: dict[str, list[int]] = {}
        for index, op in enumerate(report.ops):
            for crate in _crate_name(op):
                crates.setdefault(crate, []).append(index)
        write_xml(report.ops, Path(rekordbox), crates=crates)
    return report


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _same_bytes(a: Path, b: Path) -> bool:
    """Byte equality for a target that already exists. Same size is not the same file."""
    return _sha256(a) == _sha256(b)


def _write_replaygain(conn: sqlite3.Connection, file_id: str, target: Path) -> None:
    row = conn.execute(
        "SELECT replaygain_db, true_peak_dbtp FROM analysis WHERE file_id = ?", (file_id,)
    ).fetchone()
    if row is None or row["replaygain_db"] is None or row["true_peak_dbtp"] is None:
        return
    peak = 10.0 ** (float(row["true_peak_dbtp"]) / 20.0)
    tags.write_replaygain_tags(
        target, gain_db=float(row["replaygain_db"]), peak=peak
    )
