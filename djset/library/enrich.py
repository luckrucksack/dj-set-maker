"""Enrich: ask every source, record every answer as a claim, and be honest about silence.

Each source is asked for the one thing it is actually good at, and nothing else:

======================  ==================================================  ==================
source                  what it contributes                                 trust
======================  ==================================================  ==================
MusicBrainz (by MBID)   canonical title/artist, ISRC, label, catalogue      high — it is an
                        number, release MBID, first release date            exact-ID lookup
Deezer (by text)        BPM, gain, ISRC, release date, disc/track position  medium — editorial
Discogs (by text)       style (the 400-style vocabulary), year, label,      medium — curated
                        catalogue number
Last.fm (by text)       folksonomy tags with weights, listeners/playcount   low — community
======================  ==================================================  ==================

Everything lands in ``claim`` with its source, its own confidence and the raw response in
``detail``, so a bad value can be traced to the exact answer that produced it. Nothing is
written to the audio; nothing is copied into the repo.

Resumability and idempotence come from ``source_run``: a (file, source) pair is asked once, and a
run that dies at file 4,100 re-asks nobody about the first 4,099. ``--force`` re-asks.

Failure policy: a source that fails three times in a row is switched off for the rest of the run
and the run continues with the others. The report says which source died and how many files it
never reached, so the next run picks them up. It is never recorded as "no data".
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Sequence

from djset.errors import NetworkError

from . import catalog, deezer, discogs, lastfm_tags, musicbrainz
from .net import PoliteHTTP

__all__ = ["EnrichReport", "enrich", "SOURCES"]

SOURCES = ("musicbrainz", "deezer", "discogs", "lastfm")

#: Three failures in a row and the source is done for this run. Enough to ride out one flaky
#: response, few enough that a dead host costs 3 seconds, not 6,500 requests.
FAILURE_BUDGET = 3


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(slots=True)
class EnrichReport:
    files: int = 0
    claims: int = 0
    per_source: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    disabled: dict[str, str] = field(default_factory=dict)
    requests: int = 0
    cache_hits: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "files": self.files,
            "claims": self.claims,
            "per_source": self.per_source,
            "skipped": self.skipped,
            "disabled": self.disabled,
            "requests": self.requests,
            "cache_hits": self.cache_hits,
            "errors": self.errors,
        }


def _claim(
    conn: sqlite3.Connection,
    report: EnrichReport,
    file_id: str,
    *,
    field_name: str,
    value: Any,
    source: str,
    confidence: float | None,
    detail: Any,
    now: str,
) -> None:
    if value in (None, "", [], {}):
        return
    catalog.add_claim(
        conn, file_id=file_id, field=field_name, value=value, source=source,
        confidence=confidence, detail=detail, fetched_at=now,
    )
    report.claims += 1


def _lookup_fields(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    """The best known text for a file: claims first, then the file's own tags."""
    best = catalog.best_claims(conn, str(row["file_id"]))
    out = {
        "title": best.get("title") or row["tag_title"],
        "artist": best.get("artist") or row["tag_artist"],
        "album": best.get("album") or row["tag_album"],
        "recording_mbid": best.get("recording_mbid"),
        "duration_s": row["duration_s"],
    }
    identity = conn.execute(
        "SELECT recording_mbid FROM identity WHERE file_id = ?", (row["file_id"],)
    ).fetchone()
    if identity is not None and identity["recording_mbid"]:
        out["recording_mbid"] = identity["recording_mbid"]
    return out


def enrich(
    conn: sqlite3.Connection,
    *,
    http: PoliteHTTP | None = None,
    sources: Sequence[str] = SOURCES,
    limit: int | None = None,
    force: bool = False,
    lastfm_transport: Any = None,
    progress: Callable[[int, int], None] | None = None,
    rows: Iterable[sqlite3.Row] | None = None,
) -> EnrichReport:
    report = EnrichReport()
    unknown = [s for s in sources if s not in SOURCES]
    if unknown:
        raise ValueError(f"unknown enrichment source(s): {unknown}")

    if rows is None:
        rows = catalog.iter_files(conn, where="missing_at IS NULL AND probe_ok = 1")
    pending = list(rows)
    if limit is not None:
        pending = pending[:limit]

    failures: dict[str, int] = {s: 0 for s in sources}
    enabled: dict[str, bool] = {s: True for s in sources}
    token = discogs.token_from_env()
    if "discogs" in sources and not token:
        # A source that needs a credential it does not have is disabled up front, and said so.
        enabled["discogs"] = False
        report.disabled["discogs"] = "no DJSET_DISCOGS_TOKEN in the environment"

    for index, row in enumerate(pending, start=1):
        file_id = str(row["file_id"])
        report.files += 1
        fields = _lookup_fields(conn, row)
        now = _now()

        for source in sources:
            if not enabled[source]:
                report.skipped[source] = report.skipped.get(source, 0) + 1
                continue
            if not force and catalog.source_ran(conn, file_id, source):
                report.skipped[source] = report.skipped.get(source, 0) + 1
                continue
            try:
                got = _run_source(
                    conn, report, source, file_id=file_id, fields=fields, http=http,
                    token=token, lastfm_transport=lastfm_transport, now=now,
                )
            except NetworkError as exc:
                failures[source] += 1
                report.errors.append({"source": source, "path": row["path"],
                                      "message": str(exc)})
                if failures[source] >= FAILURE_BUDGET:
                    enabled[source] = False
                    report.disabled[source] = (
                        f"{FAILURE_BUDGET} consecutive failures; last: {exc}"
                    )
                continue
            failures[source] = 0
            catalog.mark_source_run(
                conn, file_id, source, ok=got, ran_at=now,
                note=None if got else "no answer",
            )
            if got:
                report.per_source[source] = report.per_source.get(source, 0) + 1
        conn.commit()
        if progress is not None and (index % 25 == 0 or index == len(pending)):
            progress(index, len(pending))

    if http is not None:
        report.requests = http.requests
        report.cache_hits = http.cache_hits
    return report


def _run_source(
    conn: sqlite3.Connection,
    report: EnrichReport,
    source: str,
    *,
    file_id: str,
    fields: dict[str, Any],
    http: PoliteHTTP | None,
    token: str | None,
    lastfm_transport: Any,
    now: str,
) -> bool:
    """Ask one source about one file. Returns True if it answered with something usable."""
    if source == "musicbrainz":
        mbid = fields.get("recording_mbid")
        if not mbid or http is None:
            return False
        cand = musicbrainz.lookup_recording(http, str(mbid))
        if cand is None:
            return False
        year = (cand.first_release_date or "")[:4] or None
        _claim(conn, report, file_id, field_name="title", value=cand.title,
               source="musicbrainz", confidence=1.0, detail=None, now=now)
        _claim(conn, report, file_id, field_name="artist", value=cand.artist,
               source="musicbrainz", confidence=1.0, detail=None, now=now)
        _claim(conn, report, file_id, field_name="year", value=year,
               source="musicbrainz", confidence=0.9,
               detail={"first_release_date": cand.first_release_date}, now=now)
        _claim(conn, report, file_id, field_name="release_mbid", value=cand.release_mbid,
               source="musicbrainz", confidence=0.9, detail=None, now=now)
        _claim(conn, report, file_id, field_name="release_title", value=cand.release_title,
               source="musicbrainz", confidence=0.9, detail=None, now=now)
        _claim(conn, report, file_id, field_name="label", value=cand.label,
               source="musicbrainz", confidence=0.8, detail=None, now=now)
        _claim(conn, report, file_id, field_name="catalog_number", value=cand.catalog_number,
               source="musicbrainz", confidence=0.8, detail=None, now=now)
        if cand.isrcs:
            _claim(conn, report, file_id, field_name="isrc", value=cand.isrcs[0],
                   source="musicbrainz", confidence=0.9, detail=cand.isrcs, now=now)
        if cand.tags:
            top = sorted(cand.tags.items(), key=lambda kv: kv[1], reverse=True)[:8]
            _claim(conn, report, file_id, field_name="mb_tags", value=top,
                   source="musicbrainz", confidence=0.5, detail=cand.tags, now=now)
        return True

    if source == "deezer":
        if http is None or not fields.get("title"):
            return False
        results = deezer.search(
            http, artist=fields.get("artist"), title=str(fields["title"]), limit=5
        )
        if not results:
            return False
        pick = _pick_deezer(results, fields.get("duration_s"))
        if pick is None:
            return False
        detail = {"deezer_id": pick.track_id, "album": pick.album,
                  "duration_s": pick.duration_s}
        _claim(conn, report, file_id, field_name="bpm", value=pick.bpm,
               source="deezer", confidence=0.6, detail=detail, now=now)
        _claim(conn, report, file_id, field_name="isrc", value=pick.isrc,
               source="deezer", confidence=0.6, detail=detail, now=now)
        _claim(conn, report, file_id, field_name="album", value=pick.album,
               source="deezer", confidence=0.5, detail=detail, now=now)
        _claim(conn, report, file_id, field_name="year",
               value=(pick.release_date or "")[:4] or None,
               source="deezer", confidence=0.5, detail=detail, now=now)
        _claim(conn, report, file_id, field_name="track_position", value=pick.track_position,
               source="deezer", confidence=0.4, detail=detail, now=now)
        _claim(conn, report, file_id, field_name="disc_number", value=pick.disk_number,
               source="deezer", confidence=0.4, detail=detail, now=now)
        return True

    if source == "discogs":
        if http is None or not token:
            return False
        releases = discogs.search(
            http, artist=fields.get("artist"), title=fields.get("title"),
            token=token, limit=5,
        )
        if not releases:
            return False
        best = releases[0]
        detail = {"discogs_id": best.release_id, "formats": list(best.formats)}
        if best.styles:
            _claim(conn, report, file_id, field_name="style", value=list(best.styles),
                   source="discogs", confidence=0.7, detail=detail, now=now)
        _claim(conn, report, file_id, field_name="year", value=best.year,
               source="discogs", confidence=0.7, detail=detail, now=now)
        _claim(conn, report, file_id, field_name="label",
               value=(best.labels[0] if best.labels else None),
               source="discogs", confidence=0.6, detail=detail, now=now)
        _claim(conn, report, file_id, field_name="catalog_number",
               value=(best.catalog_numbers[0] if best.catalog_numbers else None),
               source="discogs", confidence=0.6, detail=detail, now=now)
        return True

    if source == "lastfm":
        if not (fields.get("artist") and fields.get("title")):
            return False
        info = lastfm_tags.track_info(
            str(fields["artist"]), str(fields["title"]), transport=lastfm_transport
        )
        if info is None:
            return False
        if info.tags:
            _claim(conn, report, file_id, field_name="lastfm_tags",
                   value=json.dumps(list(info.tags), ensure_ascii=False),
                   source="lastfm", confidence=0.4,
                   detail={"listeners": info.listeners, "playcount": info.playcount},
                   now=now)
        return True

    raise ValueError(f"unknown enrichment source: {source}")


def _pick_deezer(
    results: list[deezer.DeezerTrack], duration_s: Any
) -> deezer.DeezerTrack | None:
    """Prefer a result whose duration is close to the file's; else the first.

    Deezer's search returns covers and karaoke versions above the real track often enough that
    "first result" is a coin toss. Duration within 4 s is the cheapest discriminator there is,
    and when nothing is close the first result is still better than nothing — but its claims
    carry confidence 0.6, not 0.9, so it never outranks an exact-ID lookup.
    """
    if not results:
        return None
    if duration_s:
        try:
            want = float(duration_s)
        except (TypeError, ValueError):
            return results[0]
        close = [r for r in results if r.duration_s and abs(r.duration_s - want) <= 4.0]
        if close:
            return close[0]
    return results[0]
