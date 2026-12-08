"""AcoustID: audio fingerprint → MusicBrainz recording, and the licence that shaped it.

Chromaprint's ``fpcalc`` computes the fingerprint **locally** and needs no network, no key and no
licence beyond the tool's own (LGPL-2.1-or-later, invoked as a subprocess — never imported, which
is what keeps this repo MIT). That half is always available, and the fingerprint is worth
storing even if nothing is ever looked up: two files with the same fingerprint are the same
recording regardless of bitrate or container, which is exactly what ``dedupe`` needs.

The lookup half has two moving parts, and both matter:

* **An application key** (``client=``) is required for every request. It is registered per
  application and, per the service's own documentation, must not be a key pasted from their
  examples. Set ``DJSET_ACOUSTID_KEY``.
* **A user key** (``user=``) becomes *mandatory for lookups on 2027-01-01* — the service's
  published schedule, error code 21 ``user_key_required``. It is not optional plumbing to add
  later; a run in January 2027 without one gets refused. Set ``DJSET_ACOUSTID_USER``.

Because of that, identification never *depends* on AcoustID. With no key, the same file is
identified by MusicBrainz text search from its tags, and the fingerprint stays in the catalog
waiting for a key. The confidence model says which answer came from where.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..errors import NetworkError
from .net import PoliteHTTP

__all__ = [
    "Fingerprint",
    "AcoustIDHit",
    "fpcalc",
    "keys",
    "fpcalc_raw",
    "similarity",
    "lookup",
    "ACOUSTID_URL",
]

ACOUSTID_URL = "https://api.acoustid.org/v2/lookup"

#: fpcalc is capped by default at 120 s of audio, which is plenty for identification and keeps
#: a 12-minute extended mix from costing 12 minutes of decode. The cap must be the same at
#: lookup time: AcoustID matches fingerprints of equal length, and a 120 s print of a track
#: whose stored print is 30 s will not match.
FPCALC_MAX_S = 120


@dataclass(frozen=True, slots=True)
class Fingerprint:
    duration_s: float
    value: str


@dataclass(frozen=True, slots=True)
class AcoustIDHit:
    acoustid_id: str
    score: float
    recording_mbid: str | None
    title: str | None
    artist: str | None
    release_group_mbid: str | None


def available() -> bool:
    """Is ``fpcalc`` on PATH? A fact about this machine, asked once per run."""
    return shutil.which("fpcalc") is not None


def fpcalc(path: Path, *, max_s: int = FPCALC_MAX_S) -> Fingerprint | None:
    """Chromaprint fingerprint via the ``fpcalc`` subprocess. ``None`` if unavailable.

    A missing ``fpcalc`` is a configuration fact, not a failure of the file: the caller records
    "no fingerprint tool" once and carries on with tags.
    """
    exe = shutil.which("fpcalc")
    if exe is None:
        return None
    try:
        proc = subprocess.run(
            [exe, "-json", "-length", str(max_s), str(path)],
            capture_output=True,
            text=True,
            timeout=300,
        )
    except subprocess.TimeoutExpired:
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    value = payload.get("fingerprint")
    duration = payload.get("duration")
    if not value or duration is None:
        return None
    return Fingerprint(duration_s=float(duration), value=str(value))


def fpcalc_raw(path: Path, *, max_s: int = FPCALC_MAX_S) -> list[int] | None:
    """The raw 32-bit Chromaprint words. ``None`` when fpcalc cannot read the file.

    The compressed string the API wants cannot be compared locally: one changed bit shifts every
    delta that follows it. The raw words can, and comparing them is what turns "same song at
    another bitrate" from a guess into a measurement — see :func:`similarity`.
    """
    exe = shutil.which("fpcalc")
    if exe is None:
        return None
    try:
        proc = subprocess.run(
            [exe, "-json", "-raw", "-length", str(max_s), str(path)],
            capture_output=True,
            text=True,
            timeout=300,
        )
    except subprocess.TimeoutExpired:
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    words = payload.get("fingerprint")
    if not isinstance(words, list) or not words:
        return None
    return [int(word) for word in words]


def similarity(left: list[int], right: list[int]) -> float:
    """Cosine similarity of two raw fingerprints' word counts, 0.0 .. 1.0.

    Counts rather than a set: a repetitive loop has few *distinct* words, so a set comparison
    would call two different drum-machine tracks identical. Measured on this machine, the same
    audio re-encoded 128 kbps → 96 kbps scores 0.995 and two unrelated tracks score 0.000, so
    0.90 separates them with room to spare.
    """
    if not left or not right:
        return 0.0
    counts_left: dict[int, int] = {}
    for word in left:
        counts_left[word] = counts_left.get(word, 0) + 1
    counts_right: dict[int, int] = {}
    for word in right:
        counts_right[word] = counts_right.get(word, 0) + 1
    dot = sum(count * counts_right.get(word, 0) for word, count in counts_left.items())
    if not dot:
        return 0.0
    norm_left = math.sqrt(sum(count * count for count in counts_left.values()))
    norm_right = math.sqrt(sum(count * count for count in counts_right.values()))
    if not norm_left or not norm_right:
        return 0.0
    return dot / (norm_left * norm_right)


def keys() -> tuple[str | None, str | None]:
    """(application key, user key): the environment first, then the 0600 file.

    Resolved through :mod:`djset.library.credentials` so a key survives the shell it was pasted
    into, and so neither value is ever written to the catalog or a cached URL.
    """
    from .credentials import acoustid_keys

    return acoustid_keys()


def lookup(
    http: PoliteHTTP,
    *,
    fingerprint: Fingerprint,
    client_key: str,
    user_key: str | None = None,
    meta: str = "recordings+releasegroups",
) -> list[AcoustIDHit]:
    """One AcoustID lookup. Returns every hit with a recording, best score first."""
    params: dict[str, str] = {
        "client": client_key,
        "format": "json",
        "meta": meta,
        "duration": str(int(round(fingerprint.duration_s))),
        "fingerprint": fingerprint.value,
    }
    if user_key:
        params["user"] = user_key
    url = ACOUSTID_URL + "?" + urllib.parse.urlencode(params)
    try:
        payload = http.get_json(url, ttl_days=365)
    except NetworkError as exc:
        # AcoustID answers a bad key with HTTP 400 and a JSON body, not with a 200 and
        # status=error. Translate it here so the caller sees "refused, code 4" instead of a
        # network failure, and so a wrong key is not retried against 6,500 files.
        if exc.status == 400 and exc.body:
            try:
                error = (json.loads(exc.body).get("error") or {})
            except (json.JSONDecodeError, AttributeError):
                error = {}
            if error.get("code") is not None:
                raise LookupRefused(
                    f"AcoustID refused the lookup: {error.get('code')} {error.get('message')}",
                    code=int(error["code"]),
                ) from exc
        raise
    if not payload:
        return []
    if payload.get("status") != "ok":
        error = payload.get("error") or {}
        raise LookupRefused(
            f"AcoustID refused the lookup: {error.get('code')} {error.get('message')}"
        )
    hits: list[AcoustIDHit] = []
    for result in payload.get("results") or []:
        recordings = result.get("recordings") or []
        if not recordings:
            continue
        # One AcoustID result can list several recordings (a compilation, a cover, a remaster).
        # Each is a separate candidate; the score is the fingerprint match, not the choice.
        for rec in recordings:
            artists = rec.get("artists") or []
            groups = rec.get("releasegroups") or []
            hits.append(
                AcoustIDHit(
                    acoustid_id=str(result.get("id") or ""),
                    score=float(result.get("score") or 0.0),
                    recording_mbid=rec.get("id"),
                    title=rec.get("title"),
                    artist=(artists[0].get("name") if artists else None),
                    release_group_mbid=(groups[0].get("id") if groups else None),
                )
            )
    hits.sort(key=lambda h: h.score, reverse=True)
    return hits


class LookupRefused(Exception):
    """AcoustID answered, and the answer was no. Callers decide whether that is fatal."""

    def __init__(self, message: str, *, code: int | None = None) -> None:
        self.code = code
        super().__init__(message)
