"""Tags: read everything the file carries, and write the few fields DJ software needs.

**No tag library is imported.** ``mutagen`` ships GPL v2, and this repository is MIT with a
standing rule against importing GPL code — a rule the old ``djset/ingest/probe.py`` was quietly
breaking. So both directions go through the two programs the project already depends on:

* **reading** is ``ffprobe -show_format -show_streams`` (subprocess, LGPL). It reports ID3 frames,
  Vorbis comments and MP4 atoms under their own names, which is exactly what an archive wants:
  a tag nobody has mapped yet still lands in the catalog and the sidecar.
* **writing** is ``ffmpeg -map 0 -c copy -metadata …`` (subprocess, LGPL). ``-c copy`` never
  re-encodes: measured here, the audio stream's MD5 is identical before and after a metadata
  rewrite in MP3, FLAC and M4A. Hand-rolling ID3 frames would be a second implementation of a
  format with three incompatible versions; ffmpeg already has one.

The one loss, stated rather than hidden: ffprobe collapses repeated values to one per key, so a
file with three ARTIST values reports the last. That is a smaller cost than a GPL dependency, and
the raw set is still stored whole in the catalog.

Writing is deliberately narrow and always to a **copy**. ``place`` copies or hardlinks into the
canonical tree first; :func:`write_identity_tags` then rewrites that copy. The source library is
opened read-only and is never the target of a write — the same rule ``djset/surgery`` follows for
audio. Writing is also optional: a hardlinked copy and its source are the same inode, so
``place --link`` refuses to retag unless the link is broken into a real copy first.

What survives into DJ software
------------------------------
Rekordbox, Traktor, Serato and Mixxx all read the format-native tag blocks. MusicBrainz IDs have
a de-facto convention that every one of those tools ignores but Picard, beets and every future
importer understand:

* ID3v2.4 (MP3, AIFF): ``TXXX:MusicBrainz Track Id`` / ``Album Id`` / ``Artist Id`` /
  ``Release Group Id``, ``TXXX:Acoustid Id``
* Vorbis comments (FLAC, Ogg, Opus): ``MUSICBRAINZ_TRACKID``, ``MUSICBRAINZ_ALBUMID``,
  ``MUSICBRAINZ_ARTISTID``, ``MUSICBRAINZ_RELEASEGROUPID``, ``ACOUSTID_ID``
* MP4/M4A: freeform atoms, written with ``-movflags use_metadata_tags`` so nothing is dropped
  silently — without that flag ffmpeg discards unknown keys, which is how a tag write can look
  successful and store nothing

ReplayGain 2.0 is a *tag*, not a render: ``REPLAYGAIN_TRACK_GAIN`` (dB, to -18 LUFS) and
``REPLAYGAIN_TRACK_PEAK`` (linear). Both writers below use the spelling foobar2000 and Mixxx
agree on, and every write is read back and checked before it is called a success.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

__all__ = [
    "read_tags",
    "canonical",
    "write_identity_tags",
    "write_replaygain_tags",
    "TAG_FIELDS",
]

_FFPROBE = shutil.which("ffprobe") or "ffprobe"
_FFMPEG = shutil.which("ffmpeg") or "ffmpeg"

#: Canonical field -> the tag keys that carry it, most specific first. Used by
#: :func:`canonical`; keys are matched case-insensitively.
TAG_FIELDS: dict[str, tuple[str, ...]] = {
    "title": ("TIT2", "TITLE", "\xa9nam", "INAM"),
    "artist": ("TPE1", "ARTIST", "\xa9ART", "IART"),
    "album": ("TALB", "ALBUM", "\xa9alb", "IPRD"),
    # ffprobe reports ID3 frames it knows under friendly names (title, track, disc, date) and
    # only the ones it does not under their raw ids (TKEY, TBPM), so both spellings are listed.
    "albumartist": ("TPE2", "ALBUM_ARTIST", "ALBUMARTIST", "ALBUM ARTIST", "aART"),
    "year": ("TDRC", "DATE", "YEAR", "\xa9day", "ICRD"),
    "track": ("TRCK", "TRACK", "TRACKNUMBER", "trkn"),
    "disc": ("TPOS", "DISC", "DISCNUMBER", "disk"),
    "genre": ("TCON", "GENRE", "\xa9gen", "IGNR"),
    "isrc": ("TSRC", "ISRC"),
    "bpm": ("TBPM", "BPM", "tmpo"),
    "key": ("TKEY", "KEY", "INITIALKEY"),
    "label": ("TPUB", "LABEL", "ORGANIZATION", "PUBLISHER"),
    "catalog_number": ("CATALOGNUMBER", "CATALOG #", "CATALOGNO"),
    "composer": ("TCOM", "COMPOSER", "\xa9wrt", "IMUS"),
    "comment": ("COMM", "COMMENT", "\xa9cmt", "ICMT"),
    "compilation": ("TCMP", "COMPILATION", "cpil"),
    "mbid_recording": (
        "MUSICBRAINZ_TRACKID", "MUSICBRAINZ RECORDING ID", "MUSICBRAINZ TRACK ID",
    ),
    "mbid_release": ("MUSICBRAINZ_ALBUMID", "MUSICBRAINZ ALBUM ID"),
    "mbid_artist": ("MUSICBRAINZ_ARTISTID", "MUSICBRAINZ ARTIST ID"),
    "mbid_release_group": (
        "MUSICBRAINZ_RELEASEGROUPID", "MUSICBRAINZ RELEASE GROUP ID",
    ),
    "acoustid": ("ACOUSTID_ID", "ACOUSTID ID"),
    "acoustid_fingerprint": ("ACOUSTID_FINGERPRINT", "ACOUSTID FINGERPRINT"),
    "replaygain_gain": ("REPLAYGAIN_TRACK_GAIN",),
    "replaygain_peak": ("REPLAYGAIN_TRACK_PEAK",),
}

#: Fields written back, spelled the way each container's own readers expect them. One table per
#: container family so a writer cannot drift from the reader above; the reader accepts all three
#: spellings, so a file tagged by Picard, by this module or by foobar2000 all resolve the same.
_FIELDS: dict[str, dict[str, str]] = {
    "id3": {
        "mbid_recording": "MusicBrainz Track Id",
        "mbid_release": "MusicBrainz Album Id",
        "mbid_artist": "MusicBrainz Artist Id",
        "mbid_release_group": "MusicBrainz Release Group Id",
        "acoustid": "Acoustid Id",
        "acoustid_fingerprint": "Acoustid Fingerprint",
        "year": "date",
        "bpm": "TBPM",
        "key": "TKEY",
        "label": "label",
        "catalog_number": "CATALOGNUMBER",
    },
    "vorbis": {
        "mbid_recording": "MUSICBRAINZ_TRACKID",
        "mbid_release": "MUSICBRAINZ_ALBUMID",
        "mbid_artist": "MUSICBRAINZ_ARTISTID",
        "mbid_release_group": "MUSICBRAINZ_RELEASEGROUPID",
        "acoustid": "ACOUSTID_ID",
        "acoustid_fingerprint": "ACOUSTID_FINGERPRINT",
        "year": "DATE",
        "bpm": "BPM",
        "key": "KEY",
        "label": "LABEL",
        "catalog_number": "CATALOGNUMBER",
    },
    "mp4": {
        "mbid_recording": "MusicBrainz Track Id",
        "mbid_release": "MusicBrainz Album Id",
        "mbid_artist": "MusicBrainz Artist Id",
        "mbid_release_group": "MusicBrainz Release Group Id",
        "acoustid": "Acoustid Id",
        "acoustid_fingerprint": "Acoustid Fingerprint",
        "year": "date",
        "bpm": "TBPM",
        "key": "TKEY",
        "label": "label",
        "catalog_number": "CATALOGNUMBER",
    },
}

_VORBIS_EXT = frozenset({".flac", ".ogg", ".oga", ".opus", ".spx"})
_MP4_EXT = frozenset({".m4a", ".mp4", ".m4b", ".aac", ".alac"})
_ID3_EXT = frozenset({".mp3", ".aiff", ".aif", ".wav", ".wave"})

#: ffprobe reports container plumbing alongside the tags; it is not metadata about the music.
_NOISE = frozenset({
    "encoder", "major_brand", "minor_version", "compatible_brands", "creation_time",
    "handler_name", "vendor_id", "media_type", "language",
})


def _family(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in _VORBIS_EXT:
        return "vorbis"
    if suffix in _MP4_EXT:
        return "mp4"
    if suffix in _ID3_EXT:
        return "id3"
    return "id3"


def _ffprobe_json(path: Path) -> dict[str, Any] | None:
    try:
        proc = subprocess.run(
            [
                _FFPROBE, "-v", "error", "-print_format", "json",
                "-show_format", "-show_streams", "-i", str(path),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def read_tags(path: Path) -> dict[str, list[str]]:
    """Every tag in the file as ``{key: [values]}``. Empty dict, never an exception.

    A file that cannot be parsed is not a reason to stop a 6,500-file scan: the probe step has
    already recorded whether the audio decodes, and a tag block nobody can read is reported as
    no tags. Callers that care read ``file.probe_ok``.
    """
    payload = _ffprobe_json(Path(path))
    if payload is None:
        return {}
    found: dict[str, str] = {}
    fmt = payload.get("format") or {}
    for key, value in (fmt.get("tags") or {}).items():
        if str(key).lower() in _NOISE or value is None:
            continue
        found[str(key)] = str(value)
    # Some containers keep a tag on the stream rather than the format (MP4 freeform atoms,
    # Vorbis on a per-stream basis). Format wins; the stream fills the gaps.
    for stream in payload.get("streams") or []:
        for key, value in (stream.get("tags") or {}).items():
            if str(key).lower() in _NOISE or value is None:
                continue
            found.setdefault(str(key), str(value))
    return {key: [value] for key, value in found.items()}


def canonical(raw: dict[str, list[str]]) -> dict[str, str]:
    """Map a raw tag set onto :data:`TAG_FIELDS`, first non-empty wins.

    Three lookups per key, because three conventions exist in the wild: the key itself
    (``TKEY``), the part after the *first* colon (``TXXX:MusicBrainz Track Id``), and the part
    after the *last* colon (``----:com.apple.iTunes:MusicBrainz Track Id``).
    """
    lookup: dict[str, str] = {}
    for key, values in raw.items():
        if not values:
            continue
        upper = key.upper()
        lookup.setdefault(upper, values[0])
        if ":" in key:
            lookup.setdefault(key.split(":", 1)[1].strip().upper(), values[0])
            lookup.setdefault(key.rsplit(":", 1)[1].strip().upper(), values[0])

    out: dict[str, str] = {}
    for field, candidates in TAG_FIELDS.items():
        for candidate in candidates:
            value = lookup.get(candidate.upper())
            if value:
                out[field] = value.strip()
                break
    return out


def _run_metadata_write(path: Path, values: dict[str, str]) -> None:
    """Rewrite tags in place with ``ffmpeg -c copy``, then prove the values landed.

    The write goes to a sibling temp file and is moved over the original only after ffmpeg
    succeeds, so an interrupted write cannot leave a half-tagged file. The audio stream is
    copied, not decoded — verified in the test suite by hashing the stream before and after.
    """
    family = _family(path)
    tmp = path.with_name(f".{path.stem}.djset-tags{path.suffix}")
    args = [_FFMPEG, "-v", "error", "-y", "-i", str(path), "-map", "0", "-c", "copy"]
    if family == "mp4":
        # Without this ffmpeg silently drops every key it does not have a native atom for.
        args += ["-movflags", "use_metadata_tags"]
    elif family == "id3":
        args += ["-id3v2_version", "4"]
    for key, value in values.items():
        args += ["-metadata", f"{key}={value}"]
    args.append(str(tmp))
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=900)
        if proc.returncode != 0:
            first = (proc.stderr or "").strip().splitlines()
            raise ValueError(
                f"ffmpeg could not write tags to {path}: {first[0] if first else 'no output'}"
            )
        # Verify the *temp* file, before it is moved over the original: a write that silently
        # dropped a key must leave the library exactly as it was.
        written = read_tags(tmp)
        lookup = {key.upper(): vals[0] for key, vals in written.items() if vals}
        missing = [key for key, value in values.items() if lookup.get(key.upper()) != value]
        if missing:
            # The M4A failure mode without use_metadata_tags, or an ID3 frame ffmpeg will not
            # write. Fail loudly instead of reporting a tag that is not there.
            raise ValueError(f"tags did not survive the write to {path}: {missing}")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def write_identity_tags(
    path: Path,
    *,
    mbid_recording: str | None = None,
    mbid_release: str | None = None,
    mbid_artist: str | None = None,
    mbid_release_group: str | None = None,
    acoustid: str | None = None,
    acoustid_fingerprint: str | None = None,
    year: str | None = None,
    bpm: float | None = None,
    key: str | None = None,
    label: str | None = None,
    catalog_number: str | None = None,
) -> list[str]:
    """Write identity tags into ``path``. Returns the fields actually written.

    The caller owns the file: this function does not copy, does not check for a hardlink, and
    does not touch the source library. ``place`` guarantees all three before it calls here.
    """
    target = Path(path)
    spelling = _FIELDS[_family(target)]
    values: dict[str, str] = {}
    fields = {
        "mbid_recording": mbid_recording,
        "mbid_release": mbid_release,
        "mbid_artist": mbid_artist,
        "mbid_release_group": mbid_release_group,
        "acoustid": acoustid,
        "acoustid_fingerprint": acoustid_fingerprint,
        "label": label,
        "catalog_number": catalog_number,
    }
    for field, value in fields.items():
        if value:
            values[spelling[field]] = str(value)
    if year:
        values[spelling["year"]] = str(year)
    if bpm is not None:
        values[spelling["bpm"]] = f"{bpm:.0f}"
    if key:
        values[spelling["key"]] = str(key)
    if not values:
        return []
    _run_metadata_write(target, values)
    return list(values)


def write_replaygain_tags(
    path: Path,
    *,
    gain_db: float,
    peak: float,
    range_db: float | None = None,
    album_gain_db: float | None = None,
    album_peak: float | None = None,
) -> list[str]:
    """Write ReplayGain 2.0 tags into ``path``, spelled as foobar2000 and Mixxx expect."""
    values = {
        "REPLAYGAIN_TRACK_GAIN": f"{gain_db:+.2f} dB",
        "REPLAYGAIN_TRACK_PEAK": f"{peak:.6f}",
    }
    if range_db is not None:
        values["REPLAYGAIN_TRACK_RANGE"] = f"{range_db:.2f} dB"
    if album_gain_db is not None:
        values["REPLAYGAIN_ALBUM_GAIN"] = f"{album_gain_db:+.2f} dB"
    if album_peak is not None:
        values["REPLAYGAIN_ALBUM_PEAK"] = f"{album_peak:.6f}"
    _run_metadata_write(Path(path), values)
    return list(values)


def tags_json(raw: dict[str, list[str]]) -> str:
    return json.dumps(raw, ensure_ascii=False, sort_keys=True)
