"""MusicBrainz: the spine. Everything else is either a hint toward it or a decoration on it.

MusicBrainz is the only open database that gives us a *stable recording id* — the same ID for
the studio take whether the file is a 1994 CD rip or a 2011 remaster — plus ISRCs, the release
that carries a label and a catalogue number, and the release-group date that tells us what year
the music is from rather than what year the CD was pressed.

Two calls, two jobs:

* :func:`search_recording` — fuzzy text search. Used when there is no AcoustID answer, and as a
  cross-check when there is one. A search result carries a ``score`` (0-100) that is *its own
  guess*, not a probability; it is stored as confidence/100 and never treated as certainty.
* :func:`lookup_recording` — exact MBID lookup with ``inc=`` expansions. This is where label,
  catalogue number, ISRC and first release date actually come from; the search endpoint does not
  return them reliably.

The API needs no key, only a real User-Agent and ≤1 request/second (see ``net.RATE_LIMITS``).
"""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from .net import PoliteHTTP

__all__ = ["Candidate", "MB_BASE", "search_recording", "lookup_recording", "parse"]

MB_BASE = "https://musicbrainz.org/ws/2"

#: Search results below this are noise: MusicBrainz's scorer returns 60-70 for a title that
#: merely shares words. 85 is where a human would still say "probably that one".
SEARCH_FLOOR = 85


@dataclass(slots=True)
class Candidate:
    """One possible recording, normalised from whatever endpoint produced it."""

    mbid: str
    score: float                       # 0..1
    title: str | None = None
    artist: str | None = None
    artist_mbid: str | None = None
    length_ms: int | None = None
    isrcs: list[str] = field(default_factory=list)
    release_mbid: str | None = None
    release_title: str | None = None
    release_date: str | None = None
    release_group_mbid: str | None = None
    first_release_date: str | None = None
    label: str | None = None
    catalog_number: str | None = None
    country: str | None = None
    tags: dict[str, int] = field(default_factory=dict)
    source: str = "musicbrainz"
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def duration_s(self) -> float | None:
        return (self.length_ms / 1000.0) if self.length_ms else None


def _artist_credit(rec: dict[str, Any]) -> tuple[str | None, str | None]:
    credits = rec.get("artist-credit") or []
    if not credits:
        return None, None
    first = credits[0]
    name = first.get("name") or (first.get("artist") or {}).get("name")
    artist_id = (first.get("artist") or {}).get("id")
    if len(credits) > 1:
        joiner = credits[1].get("joinphrase", "")
        name = f"{name}{joiner}" if name else name
    return name, artist_id


def _release_fields(releases: list[dict[str, Any]]) -> dict[str, Any]:
    """Pick the release that best describes the *music*: earliest official release.

    A recording appears on dozens of releases. Taking the first one in the array means taking
    MusicBrainz's ordering, which is by release date only within the returned page. Sorting by
    date and preferring an album over a compilation gets the original release — the one whose
    label and catalogue number a person means when they say "the record".
    """
    if not releases:
        return {}
    ranked = sorted(
        releases,
        key=lambda r: (
            r.get("date") or "9999",
            0 if (r.get("release-group") or {}).get("primary-type") == "Album" else 1,
            0 if r.get("status") == "Official" else 1,
        ),
    )
    best = ranked[0]
    group = best.get("release-group") or {}
    label_info = (best.get("label-info") or [{}])[0]
    label = (label_info.get("label") or {}).get("name")
    return {
        "release_mbid": best.get("id"),
        "release_title": best.get("title"),
        "release_date": best.get("date"),
        "release_group_mbid": group.get("id"),
        "label": label,
        "catalog_number": label_info.get("catalog-number"),
        "country": best.get("country"),
    }


def parse(rec: dict[str, Any], *, score: float | None = None) -> Candidate:
    """Normalise one MusicBrainz recording object (search or lookup shape)."""
    artist, artist_mbid = _artist_credit(rec)
    releases = rec.get("releases") or []
    cand = Candidate(
        mbid=str(rec.get("id") or ""),
        score=float(score) if score is not None else float(rec.get("score") or 0) / 100.0,
        title=rec.get("title"),
        artist=artist,
        artist_mbid=artist_mbid,
        length_ms=rec.get("length"),
        isrcs=list(rec.get("isrcs") or []),
        first_release_date=rec.get("first-release-date"),
        tags={t["name"]: int(t.get("count") or 0) for t in (rec.get("tags") or [])
              if t.get("name")},
        raw=rec,
    )
    for key, value in _release_fields(releases).items():
        setattr(cand, key, value)
    if not cand.first_release_date and cand.release_date:
        cand.first_release_date = cand.release_date
    return cand


def search_recording(
    http: PoliteHTTP,
    *,
    artist: str | None,
    title: str,
    limit: int = 5,
) -> list[Candidate]:
    """Lucene-ish search on artist + title. Returns candidates sorted by score."""
    if not title:
        return []
    clauses = [f'recording:"{title}"']
    if artist:
        clauses.append(f'artist:"{artist}"')
    query = " AND ".join(clauses)
    url = (
        f"{MB_BASE}/recording?"
        + urllib.parse.urlencode({"query": query, "fmt": "json", "limit": str(limit)})
    )
    payload = http.get_json(url, ttl_days=90)
    recordings = (payload or {}).get("recordings") or []
    out = [parse(rec) for rec in recordings]
    out.sort(key=lambda c: c.score, reverse=True)
    return out


def lookup_recording(http: PoliteHTTP, mbid: str) -> Candidate | None:
    """Exact lookup with releases, labels, ISRCs, tags and first release date."""
    url = (
        f"{MB_BASE}/recording/{mbid}?"
        + urllib.parse.urlencode(
            {"inc": "isrcs+artist-credits+releases+release-groups+tags", "fmt": "json"}
        )
    )
    payload = http.get_json(url, ttl_days=180)
    if not payload:
        return None
    cand = parse(payload, score=1.0)
    # A lookup's releases are complete, so the earliest-release rule has something to work with.
    return cand
