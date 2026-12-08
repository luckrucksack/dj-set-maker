"""Deezer: the free, keyless second opinion — and the only one that returns a BPM.

No key, no registration, ~50 requests per 5 s. What it adds to a MusicBrainz identity:

* ``bpm`` and ``gain`` on the track object. Deezer's BPM is editorial (they pay for it), so it
  is a real cross-check against a local detector — when the two disagree by more than a few
  BPM, the local answer is usually the half/double-time fold, which is worth knowing.
* ``release_date`` at track level, which is often more precise than a MusicBrainz release year.
* ``isrc`` and ``track_position``/``disk_number`` for the placing step.

The catch: search results frequently carry ``bpm: 0``. A zero is not a measurement and is
dropped rather than stored, so "Deezer says 0 BPM" can never enter the catalog.
"""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass
from typing import Any

from .net import PoliteHTTP

__all__ = ["DeezerTrack", "search", "track"]

API = "https://api.deezer.com"


@dataclass(frozen=True, slots=True)
class DeezerTrack:
    track_id: int
    title: str | None
    artist: str | None
    album: str | None
    isrc: str | None
    bpm: float | None
    gain: float | None
    duration_s: float | None
    release_date: str | None
    track_position: int | None
    disk_number: int | None
    album_id: int | None


def _parse(item: dict[str, Any]) -> DeezerTrack:
    bpm = item.get("bpm")
    gain = item.get("gain")
    return DeezerTrack(
        track_id=int(item.get("id") or 0),
        title=item.get("title"),
        artist=(item.get("artist") or {}).get("name"),
        album=(item.get("album") or {}).get("title"),
        isrc=item.get("isrc") or None,
        # 0 is Deezer's "unknown", not a tempo. Dropping it here is the only place that
        # distinction is made.
        bpm=float(bpm) if isinstance(bpm, (int, float)) and bpm > 0 else None,
        gain=float(gain) if isinstance(gain, (int, float)) and gain != 0 else None,
        duration_s=float(item["duration"]) if item.get("duration") else None,
        release_date=item.get("release_date") or None,
        track_position=item.get("track_position") or None,
        disk_number=item.get("disk_number") or None,
        album_id=(item.get("album") or {}).get("id"),
    )


def search(
    http: PoliteHTTP, *, artist: str | None, title: str, limit: int = 5
) -> list[DeezerTrack]:
    if not title:
        return []
    query = f'artist:"{artist}" track:"{title}"' if artist else f'track:"{title}"'
    url = f"{API}/search?" + urllib.parse.urlencode({"q": query, "limit": str(limit)})
    payload = http.get_json(url, ttl_days=30) or {}
    return [_parse(item) for item in payload.get("data") or []]


def track(http: PoliteHTTP, track_id: int) -> DeezerTrack | None:
    """Full track object — the only place ``bpm``/``gain`` are reliably populated."""
    payload = http.get_json(f"{API}/track/{track_id}", ttl_days=90)
    if not payload or payload.get("error"):
        return None
    return _parse(payload)
