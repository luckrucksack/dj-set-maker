"""Last.fm tags, through the transport this repo already owns.

``djset.lastfm`` solved the awkward part months ago: Last.fm gates API-key creation behind a paid
Pro subscription, so the only working transport is the keyless community proxy, and the store
already has Chris's 44,036 plays in it. Rather than a second HTTP stack, this module reuses
:class:`djset.lastfm.transport.ProxyTransport` and only adds the two read methods the catalog
wants — ``track.getInfo`` for tags and listeners, ``track.getSimilar`` for the "sounds like"
graph.

Last.fm tags are *folksonomy*: "exotica", "space age pop", "easy listening", "lounge" come with
weights and misspellings. They are stored with source ``lastfm`` and low confidence, where they
can inform a crate without ever outranking a Discogs style or a MusicBrainz tag.

Personal data rule, unchanged: nothing here is written into the repo. The tag cache is the
catalog's own ``net_cache``; the listening history stays where W12 put it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from djset.errors import LastfmError

from ..lastfm.transport import ProxyTransport, Transport

__all__ = ["LastfmTags", "track_info", "similar"]


@dataclass(frozen=True, slots=True)
class LastfmTags:
    tags: tuple[tuple[str, int], ...]
    listeners: int | None
    playcount: int | None
    mbid: str | None
    duration_s: float | None


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def track_info(
    artist: str, title: str, *, transport: Transport | None = None
) -> LastfmTags | None:
    """``track.getInfo`` — tags with weights, plus the crowd's playcount.

    A track Last.fm has never heard of answers error 6 ("Track not found"), which is an answer,
    not a failure: it returns ``None``. Anything else raises, so a proxy outage cannot be
    mistaken for a track nobody has scrobbled.
    """
    chosen = transport or ProxyTransport()
    try:
        payload = chosen.call(
            "track.getInfo", {"artist": artist, "track": title, "autocorrect": "1"}
        )
    except LastfmError as exc:
        if "6" in str(exc) or "not found" in str(exc).lower():
            return None
        raise
    track = payload.get("track") or {}
    tags = ((track.get("toptags") or {}).get("tag")) or []
    return LastfmTags(
        tags=tuple(
            (str(t.get("name")), _int(t.get("count")) or 0)
            for t in tags
            if t.get("name")
        ),
        listeners=_int(track.get("listeners")),
        playcount=_int(track.get("playcount")),
        mbid=track.get("mbid") or None,
        duration_s=(
            float(track["duration"]) / 1000.0 if track.get("duration") else None
        ),
    )


def similar(
    artist: str, title: str, *, limit: int = 20, transport: Transport | None = None
) -> list[tuple[str, str, float]]:
    """``track.getSimilar`` — (artist, title, match) pairs, best first."""
    chosen = transport or ProxyTransport()
    payload = chosen.call(
        "track.getSimilar",
        {"artist": artist, "track": title, "limit": str(limit), "autocorrect": "1"},
    )
    items = ((payload.get("similartracks") or {}).get("track")) or []
    out: list[tuple[str, str, float]] = []
    for item in items:
        name = item.get("name")
        artist_name = (item.get("artist") or {}).get("name")
        if not name or not artist_name:
            continue
        try:
            match = float(item.get("match") or 0.0)
        except (TypeError, ValueError):
            match = 0.0
        out.append((artist_name, name, match))
    return out
