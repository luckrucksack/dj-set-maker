"""Last.fm's JSON, flattened into one record shape.

The API returns two shapes for the same idea. A scrobble is
``{"artist": {"#text": …}, "album": {"#text": …}, "name": …, "date": {"uts": …}, "url": …,
"image": [4 blobs]}``; a loved track is the same minus the album and with a nested artist
object that has ``name`` instead of ``#text``. Neither difference is interesting downstream,
and the image blobs are ~800 bytes of CDN URLs per play — 35 MB of nothing across a full
history — so they are dropped here rather than stored and filtered forever after.

One shape, five fields: ``artist, track, album, uts, url``. ``uts`` is the sort key and half
the dedupe key, so it is an int, not the string the API sends.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from djset.errors import LastfmError

__all__ = ["Scrobble", "loved_from_payload", "recent_from_payload", "page_attr"]


@dataclass(frozen=True, slots=True, order=True)
class Scrobble:
    """One play. Ordered by ``(uts, artist, track)`` so a batch sorts without a key function."""

    uts: int
    artist: str
    track: str
    album: str = ""
    url: str = ""

    @property
    def key(self) -> tuple[str, str, int]:
        """The dedupe key, exactly as specified: artist, track, timestamp."""
        return (self.artist, self.track, self.uts)

    def to_json(self) -> dict[str, Any]:
        return {
            "artist": self.artist,
            "track": self.track,
            "album": self.album,
            "uts": self.uts,
            "url": self.url,
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "Scrobble":
        return cls(
            uts=int(raw["uts"]),
            artist=str(raw["artist"]),
            track=str(raw["track"]),
            album=str(raw.get("album", "")),
            url=str(raw.get("url", "")),
        )


def _text(node: Any) -> str:
    """Last.fm's ``#text`` / ``name`` pair, either of which may be missing."""
    if isinstance(node, dict):
        for field in ("#text", "name"):
            value = node.get(field)
            if value:
                return str(value)
        return ""
    return str(node) if node else ""


def page_attr(payload: dict[str, Any], section: str) -> dict[str, str]:
    """The ``@attr`` block for a section, or a loud failure.

    Pagination is driven entirely by ``totalPages``. If it is missing the honest reading is
    "I do not know how many pages there are", not "one page will do" — a sync that silently
    stops after page 1 would write a plausible-looking partial history.
    """
    block = payload.get(section)
    if not isinstance(block, dict):
        raise LastfmError(f"payload has no {section!r} section: {list(payload)}")
    attr = block.get("@attr")
    if not isinstance(attr, dict) or "totalPages" not in attr:
        raise LastfmError(f"{section!r} has no @attr.totalPages; cannot paginate safely")
    return {str(k): str(v) for k, v in attr.items()}


def _tracks(block: dict[str, Any]) -> list[dict[str, Any]]:
    """A section's track list. Last.fm sends an object instead of a list for exactly one hit."""
    raw = block.get("track")
    if raw is None:
        return []
    if isinstance(raw, dict):
        return [raw]
    return [t for t in raw if isinstance(t, dict)]


def recent_from_payload(payload: dict[str, Any]) -> list[Scrobble]:
    """Normalize ``user.getRecentTracks``.

    A track carrying ``@attr.nowplaying`` has no ``date``: it is playing now, not played.
    It is skipped rather than stamped with the current time, which would invent a scrobble
    that Last.fm may later record at a different second and that dedupe could not remove.
    """
    out: list[Scrobble] = []
    for raw in _tracks(payload["recenttracks"]):
        date = raw.get("date")
        if not isinstance(date, dict) or "uts" not in date:
            continue
        out.append(
            Scrobble(
                uts=int(date["uts"]),
                artist=_text(raw.get("artist")),
                track=str(raw.get("name") or ""),
                album=_text(raw.get("album")),
                url=str(raw.get("url") or ""),
            )
        )
    return out


def loved_from_payload(payload: dict[str, Any]) -> list[Scrobble]:
    """Normalize ``user.getLovedTracks``. No album is sent, so album stays empty."""
    out: list[Scrobble] = []
    for raw in _tracks(payload["lovedtracks"]):
        date = raw.get("date")
        uts = int(date["uts"]) if isinstance(date, dict) and "uts" in date else 0
        out.append(
            Scrobble(
                uts=uts,
                artist=_text(raw.get("artist")),
                track=str(raw.get("name") or ""),
                album="",
                url=str(raw.get("url") or ""),
            )
        )
    return out
