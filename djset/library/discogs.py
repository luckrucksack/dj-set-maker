"""Discogs: the crate-digger's taxonomy, behind a token.

Discogs is where "style" lives. MusicBrainz has genres and folksonomy tags; Discogs has 400+
curated *styles* (Exotica, Lounge, Space-Age, Easy Listening, Bossanova) with release-level
years and label/catalogue numbers, which is exactly the vocabulary a crate for 1960s lounge
needs.

Two hard facts:

* **It needs a token.** Unauthenticated search is throttled to 25 requests/minute and returns
  a 401 for some endpoints; an authenticated token gets 60/minute. Set ``DJSET_DISCOGS_TOKEN``.
  Without one, ``enrich`` skips Discogs and says so — it does not silently return nothing.
* **The API is for non-commercial use**, which is the honest description of this project:
  a personal library, not a product. That is a licence line, not a legal opinion.

Style is stored as a claim with source ``discogs``, so it competes with MusicBrainz tags in
``v_best_claim`` instead of overwriting them.
"""

from __future__ import annotations

import os
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from .net import PoliteHTTP

__all__ = ["DiscogsRelease", "token_from_env", "search"]

API = "https://api.discogs.com"


@dataclass(frozen=True, slots=True)
class DiscogsRelease:
    release_id: int
    title: str | None
    year: int | None
    styles: tuple[str, ...] = ()
    genres: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    catalog_numbers: tuple[str, ...] = ()
    country: str | None = None
    formats: tuple[str, ...] = field(default_factory=tuple)


def token_from_env() -> str | None:
    return os.environ.get("DJSET_DISCOGS_TOKEN") or None


def _ints(values: Any) -> tuple[str, ...]:
    return tuple(str(v) for v in values or () if v)


def search(
    http: PoliteHTTP,
    *,
    artist: str | None,
    title: str | None,
    token: str,
    limit: int = 5,
) -> list[DiscogsRelease]:
    """Release search by artist and/or track title. Empty list is a legitimate answer."""
    if not (artist or title):
        return []
    params: dict[str, str] = {
        "type": "release",
        "token": token,
        "per_page": str(limit),
    }
    if artist:
        params["artist"] = artist
    if title:
        params["track"] = title
    url = f"{API}/database/search?" + urllib.parse.urlencode(params)
    payload = http.get_json(url, ttl_days=90) or {}
    out: list[DiscogsRelease] = []
    for item in payload.get("results") or []:
        year = item.get("year")
        out.append(
            DiscogsRelease(
                release_id=int(item.get("id") or 0),
                title=item.get("title"),
                year=int(year) if isinstance(year, (int, str)) and str(year).isdigit() else None,
                styles=tuple(item.get("style") or ()),
                genres=tuple(item.get("genre") or ()),
                labels=tuple(item.get("label") or ()),
                catalog_numbers=_ints(item.get("catno")),
                country=item.get("country") or None,
                formats=tuple(
                    f.get("name") for f in item.get("format") or () if f.get("name")
                ),
            )
        )
    return out
