"""Rekordbox XML: the one interchange format that survives leaving this project.

Rekordbox, Traktor (via its own import), Engine DJ, Serato and Mixxx all read or convert
``rekordbox.xml``. It is the closest thing the DJ world has to a lingua franca, and it costs
nothing to emit: a document with a ``COLLECTION`` of tracks and ``PLAYLISTS`` of references.

The parts that matter, and the parts that are traps:

* ``Location`` is a ``file://localhost`` URL with percent-encoding, not a filesystem path. A
  space in ``Space-Age Bachelor Pad Music`` must be ``%20`` or the track imports as missing.
* ``Tonality`` is a *Camelot* code (``8A``, ``11B``) — rekordbox's own key field takes that
  notation directly, and Camelot is what this repo's sequencer already reasons in.
* ``AverageBpm`` must be a decimal string; ``TotalTime`` is integer seconds; ``Kind`` is a
  human label ("MP3 File"), and rekordbox uses it to decide the decoder.
* ``DiscNumber``/``TrackNumber`` are what make multi-disc albums land in order, so they are
  written from the catalog even when the filename already carries them.
* Playlists reference ``TrackID`` via ``<TRACK Key="…"/>``; a playlist entry that names a
  TrackID absent from the collection is silently dropped on import.

Everything rekordbox does not have a field for — MusicBrainz IDs, ISRC — goes in ``Comments`` as
``key=value`` pairs, which is the conventional place for extra data and survives a round trip.
"""

from __future__ import annotations

import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from .place import PlaceOp

__all__ = ["write_xml", "KIND_LABELS"]

KIND_LABELS: dict[str, str] = {
    "mp3": "MP3 File",
    "m4a": "M4A File",
    "mp4": "M4A File",
    "aac": "AAC File",
    "flac": "FLAC File",
    "wav": "WAV File",
    "aiff": "AIFF File",
    "aif": "AIFF File",
    "ogg": "OGG File",
    "opus": "OGG File",
    "wma": "WMA File",
}


def _location(path: str) -> str:
    """A file URL rekordbox can resolve, with every byte a URL can carry escaped."""
    absolute = Path(path).expanduser()
    if not absolute.is_absolute():
        absolute = absolute.resolve()
    return "file://localhost" + urllib.parse.quote(str(absolute), safe="/")


def _comments(op: PlaceOp) -> str:
    parts: list[str] = []
    if op.recording_mbid:
        parts.append(f"musicbrainz_trackid={op.recording_mbid}")
    if op.release_mbid:
        parts.append(f"musicbrainz_albumid={op.release_mbid}")
    if op.isrc:
        parts.append(f"isrc={op.isrc}")
    return "; ".join(parts)


def write_xml(
    ops: Sequence[PlaceOp],
    path: Path | str,
    *,
    crates: dict[str, list[int]] | None = None,
    product: str = "djset",
    version: str = "0.1.0",
) -> Path:
    """Write a rekordbox.xml for these placed tracks. Returns the path written.

    ``crates`` maps a playlist name to the indices (into ``ops``) it contains; the caller owns
    the crate definitions so the XML and the .m3u8 files cannot disagree about what is in
    "Exotica".
    """
    root = ET.Element("DJ_PLAYLISTS", {"Version": "1.0.0"})
    ET.SubElement(root, "PRODUCT", {"Name": product, "Version": version, "Company": "djset"})
    collection = ET.SubElement(root, "COLLECTION", {"Entries": str(len(ops))})
    added = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    for index, op in enumerate(ops, start=1):
        ext = Path(op.target).suffix.lower().lstrip(".")
        ET.SubElement(
            collection,
            "TRACK",
            {
                "TrackID": str(index),
                "Name": op.title or Path(op.target).stem,
                "Artist": op.artist or "",
                "Composer": "",
                "Album": op.album or "",
                "Grouping": "",
                "Genre": op.genre or "",
                "Kind": KIND_LABELS.get(ext, "Audio File"),
                "Size": str(op.bytes),
                "TotalTime": str(int(round(op.duration_s or 0))),
                "DiscNumber": str(op.disc or 1),
                "TrackNumber": str(op.track or 0),
                "Year": "" if op.year in (None, "0000") else str(op.year),
                "AverageBpm": f"{op.bpm:.2f}" if op.bpm else "",
                "DateAdded": added,
                "BitRate": str(op.bitrate_kbps or ""),
                "SampleRate": str(op.sample_rate or ""),
                "Comments": _comments(op),
                "PlayCount": "0",
                "Rating": "0",
                "Location": _location(op.target),
                "Remixer": "",
                # Camelot, not "A minor": rekordbox's own key field takes Camelot directly, and
                # Camelot is the notation the sequencer already reasons in.
                "Tonality": op.camelot or op.key or "",
                "Label": "",
            },
        )

    playlists = ET.SubElement(root, "PLAYLISTS")
    nodes = crates or {"all": list(range(len(ops)))}
    root_node = ET.SubElement(
        playlists, "NODE", {"Type": "0", "Name": "ROOT", "Count": str(len(nodes))}
    )
    for name, indices in nodes.items():
        node = ET.SubElement(
            root_node,
            "NODE",
            {"Name": name, "Type": "1", "KeyType": "0", "Entries": str(len(indices))},
        )
        for idx in indices:
            ET.SubElement(node, "TRACK", {"Key": str(idx + 1)})

    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    tree.write(target, encoding="UTF-8", xml_declaration=True)
    return target
