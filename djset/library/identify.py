"""Identify: which recording is this file, and how sure are we?

The order is fixed and it matters:

1. **Fingerprint first, always.** ``fpcalc`` is local, free, needs no key, and is the one fact
   about a file that survives a rename, a re-encode and a wrong tag. Even when no lookup is
   possible the print is stored, so ``dedupe`` can group by recording and a later run with keys
   needs no re-decode.
2. **AcoustID if a key exists.** A fingerprint match at ≥0.90 against a known recording is the
   strongest evidence available and beats every string comparison.
3. **MusicBrainz text search otherwise.** Requires artist *and* title, from tags or — as a
   labelled last resort — from the filename.
4. **Never guess.** No confident match is ``quarantined`` with the reason; two equally good
   matches are ``ambiguous`` with both candidates recorded. Both land in the quarantine list the
   report prints, because a list of files that need a human is more useful than a catalog with
   400 invented MBIDs in it.

Every resolved answer is a ``claim``, not a column: the source, its confidence and the raw
response stay attached, so a wrong identification can be audited and superseded without
re-running the whole pass.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from ..errors import CredentialError, LibraryError
from . import acoustid, catalog, musicbrainz
from .net import PoliteHTTP

__all__ = ["IdentifyReport", "identify", "filename_guess", "ACCEPT"]

#: AcoustID error codes that mean "the credential is wrong", not "this file did not match".
#: 4 = invalid API key, 5 = invalid user key. See https://acoustid.org/webservice.
_CREDENTIAL_REFUSALS: frozenset[int] = frozenset({4, 5})

#: 21 ``user_key_required``: AcoustID starts requiring the ``user=`` parameter on lookups from
#: 2027-01-01. Today a missing user key is a warning and a fallback, not a failure — but a build
#: that never mentions it has a hard expiry date a month out, so it is counted and reported.
_USER_KEY_REQUIRED = 21

#: Acceptance thresholds. Numbers, not adjectives, and every one of them is a dial:
#: AcoustID's fingerprint score is a genuine similarity, so 0.90 is strict-but-fair; MusicBrainz's
#: search score is a word-overlap heuristic that happily returns 92 for the wrong artist, so the
#: duration gate does most of the real work there.
ACCEPT = {
    "acoustid_score": 0.90,
    "acoustid_tie": 0.02,        # two recordings this close are a coin toss → ambiguous
    "mb_score": 0.85,
    "mb_duration_s": 5.0,        # a different take of the same song is usually >5 s apart
}

_TRACK_PREFIX = re.compile(r"^\s*(?P<disc>\d{1,2})[-.](?P<track>\d{1,3})\s*[-.)]?\s+")
_TRACK_ONLY = re.compile(r"^\s*(?P<track>\d{1,3})\s*[-.)]\s+")


_JUNK_NAMES = {"unknown", "unknown artist", "unknown album", "various", "various artists",
               "no artist", "untitled", "track", "audio"}


def _plausible(text: str) -> bool:
    """Is this a name, or the absence of one dressed up as a name?"""
    folded = " ".join(text.strip().lower().split())
    return bool(folded) and folded not in _JUNK_NAMES and len(folded) > 1


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(slots=True)
class IdentifyReport:
    fingerprinted: int = 0
    no_fingerprint_tool: bool = False
    resolved: int = 0
    ambiguous: int = 0
    quarantined: int = 0
    unidentified: int = 0
    tags_resolved: int = 0
    acoustid_miss: int = 0
    skipped: int = 0
    no_acoustid_key: bool = False
    no_acoustid_user: bool = False
    acoustid_user_required: int = 0
    requests: int = 0
    cache_hits: int = 0
    quarantine: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "fingerprinted": self.fingerprinted,
            "no_fingerprint_tool": self.no_fingerprint_tool,
            "resolved": self.resolved,
            "ambiguous": self.ambiguous,
            "quarantined": self.quarantined,
            "unidentified": self.unidentified,
            "tags_resolved": self.tags_resolved,
            "acoustid_miss": self.acoustid_miss,
            "skipped": self.skipped,
            "no_acoustid_key": self.no_acoustid_key,
            "no_acoustid_user": self.no_acoustid_user,
            "acoustid_user_required": self.acoustid_user_required,
            "requests": self.requests,
            "cache_hits": self.cache_hits,
            "quarantine": self.quarantine,
        }


def filename_guess(path: Path) -> dict[str, str]:
    """Best-effort artist/title from a filename. A *claim*, never a fact.

    Handles the two shapes an old MP3 collection is actually made of::

        03 - Mucha Muchacha.mp3
        Esquivel - Mucha Muchacha.mp3
        01-03 - Mucha Muchacha.mp3

    Anything else yields nothing rather than a wrong answer: a guess that is wrong is worse than
    no guess, because it feeds a text search that will happily return the wrong recording.
    """
    stem = path.stem.strip()
    out: dict[str, str] = {}
    match = _TRACK_PREFIX.match(stem) or _TRACK_ONLY.match(stem)
    if match:
        if "disc" in match.groupdict() and match.group("disc"):
            out["disc"] = str(int(match.group("disc")))
        out["track"] = str(int(match.group("track")))
        stem = stem[match.end():].strip()
    if " - " in stem:
        left, _, right = stem.partition(" - ")
        if left.strip() and right.strip():
            out["artist"] = left.strip()
            out["title"] = right.strip()
            return out
    if stem:
        out["title"] = stem
    return out


def _text_of(row: sqlite3.Row, field_name: str, guessed: dict[str, str]) -> tuple[str | None, str]:
    """(value, source) — the tag if there is one, else the filename guess, else nothing."""
    tagged = row[f"tag_{field_name}"] if f"tag_{field_name}" in row.keys() else None
    if tagged:
        return str(tagged).strip(), "tag"
    if field_name in guessed:
        return guessed[field_name], "filename"
    return None, "none"


def _duration_gate(candidate_s: float | None, file_s: float | None) -> bool:
    if candidate_s is None or file_s is None:
        # An unknown duration is not evidence against; the score has to carry it alone.
        return True
    return abs(candidate_s - file_s) <= ACCEPT["mb_duration_s"]


def identify(
    conn: sqlite3.Connection,
    *,
    http: PoliteHTTP | None = None,
    limit: int | None = None,
    recheck: bool = False,
    recheck_all: bool = False,
    fingerprint: str = "when-needed",
    use_acoustid: bool = True,
    use_musicbrainz: bool = True,
    progress: Callable[[int, int], None] | None = None,
    rows: Iterable[sqlite3.Row] | None = None,
) -> IdentifyReport:
    """Fingerprint and resolve every file that has no identity yet."""
    report = IdentifyReport()
    fpcalc_available = acoustid.available()
    if not fpcalc_available:
        report.no_fingerprint_tool = True
    client_key, user_key = acoustid.keys()
    if use_acoustid and not client_key:
        report.no_acoustid_key = True
    if use_acoustid and client_key and not user_key:
        # Warn once, then carry on: lookups still answer today, and the run that needs the user
        # key is the one after 2027-01-01. Silence here would be a date bomb.
        report.no_acoustid_user = True

    if rows is None:
        where = "missing_at IS NULL AND probe_ok = 1 AND decode_ok IS NOT 0"
        if recheck_all:
            pass
        elif recheck:
            # Cheap revisit: only files that are still undecided or were left without an answer.
            # A resolved file is not re-fingerprinted, because the answer will not have changed
            # and the request would be paid again for nothing.
            where += (
                " AND (file_id NOT IN (SELECT file_id FROM identity)"
                " OR file_id IN (SELECT file_id FROM identity"
                " WHERE state IN ('unidentified','ambiguous')))"
            )
        else:
            where += (
                " AND file_id NOT IN (SELECT file_id FROM identity "
                "WHERE state IN ('resolved','ambiguous','unidentified'))"
            )
        rows = catalog.iter_files(conn, where=where)
    pending = list(rows)
    if limit is not None:
        pending = pending[:limit]

    for index, row in enumerate(pending, start=1):
        file_id = str(row["file_id"])
        path = Path(row["path"])
        if not path.exists():
            report.skipped += 1
            continue

        fp = None
        if row["fp_value"]:
            fp = acoustid.Fingerprint(
                duration_s=float(row["fp_duration_s"] or 0.0), value=str(row["fp_value"])
            )
        else:
            computed = acoustid.fpcalc(path) if fpcalc_available else None
            if computed is not None:
                conn.execute(
                    "UPDATE file SET fp_value = ?, fp_duration_s = ?, fp_at = ? "
                    "WHERE file_id = ?",
                    (computed.value, computed.duration_s, _now(), file_id),
                )
                report.fingerprinted += 1
                fp = computed

        guessed = filename_guess(path)
        artist, artist_source = _text_of(row, "artist", guessed)
        title, title_source = _text_of(row, "title", guessed)

        # Measured 2026-12-08: AcoustID covers 1 of 6 thirty-second previews, and it covers them
        # *because* they are short and faded. A file whose own tags already name the artist and the
        # track needs no fingerprint and no request — the fingerprint is the fallback for the
        # strays, the mixtapes and the ``Unknown Artist`` folders, which is exactly what it is
        # good at. ``--fingerprint always`` restores the old order.
        if (
            fingerprint == "when-needed"
            and artist and title
            and artist_source == "tags" and title_source == "tags"
            and _plausible(artist) and _plausible(title)
        ):
            catalog.set_identity(
                conn, file_id, state="resolved", method="tags", confidence=None,
                reason="artist and title from the file's own tags; no lookup needed",
                resolved_at=_now(),
            )
            catalog.add_claim(conn, file_id=file_id, field="artist", value=artist,
                              source="tag", confidence=1.0, fetched_at=_now())
            catalog.add_claim(conn, file_id=file_id, field="title", value=title,
                              source="tag", confidence=1.0, fetched_at=_now())
            report.resolved += 1
            report.tags_resolved += 1
            conn.commit()
            if progress is not None and (index % 25 == 0 or index == len(pending)):
                progress(index, len(pending))
            continue
        if artist and artist_source == "filename":
            catalog.add_claim(conn, file_id=file_id, field="artist", value=artist,
                              source="filename", confidence=0.3, fetched_at=_now())
        if title and title_source == "filename":
            catalog.add_claim(conn, file_id=file_id, field="title", value=title,
                              source="filename", confidence=0.3, fetched_at=_now())

        file_duration = float(row["duration_s"]) if row["duration_s"] else None
        outcome = _resolve(
            conn,
            http,
            file_id=file_id,
            fingerprint=fp,
            artist=artist,
            title=title,
            duration_s=file_duration,
            client_key=client_key if (use_acoustid and fingerprint != "never") else None,
            user_key=user_key,
            use_musicbrainz=use_musicbrainz,
            report=report,
        )
        if outcome["state"] == "resolved":
            report.resolved += 1
        elif outcome["state"] == "ambiguous":
            report.ambiguous += 1
            report.quarantine.append({"path": str(path), "reason": outcome["reason"],
                                      "candidates": outcome.get("candidates", [])})
        elif outcome["state"] == "quarantined":
            report.quarantined += 1
            report.quarantine.append({"path": str(path), "reason": outcome["reason"],
                                      "candidates": outcome.get("candidates", [])})
        else:
            report.unidentified += 1
            report.quarantine.append({"path": str(path), "reason": outcome["reason"]})
        conn.commit()

        if progress is not None and (index % 25 == 0 or index == len(pending)):
            progress(index, len(pending))

    if http is not None:
        report.requests = http.requests
        report.cache_hits = http.cache_hits
    return report


def _resolve(
    conn: sqlite3.Connection,
    http: PoliteHTTP | None,
    *,
    file_id: str,
    fingerprint: acoustid.Fingerprint | None,
    artist: str | None,
    title: str | None,
    duration_s: float | None,
    client_key: str | None,
    user_key: str | None,
    use_musicbrainz: bool,
    report: IdentifyReport,
) -> dict[str, Any]:
    now = _now()
    candidates: list[dict[str, Any]] = []
    looked_up = False

    # -- 1. fingerprint ---------------------------------------------------
    if (
        fingerprint is not None
        and client_key
        and http is not None
        and report.acoustid_user_required == 0
    ):
        looked_up = True
        try:
            hits = acoustid.lookup(
                http, fingerprint=fingerprint, client_key=client_key, user_key=user_key
            )
        except acoustid.LookupRefused as exc:
            # A refusal is not "unidentified": nothing was learned about this file. A wrong key
            # (AcoustID codes 4 and 5) would fail identically for every remaining file, so it
            # stops the run and names the variable; anything else is transient and also stops the
            # run, resumably. Either way nothing is stamped as a miss.
            if exc.code in _CREDENTIAL_REFUSALS:
                raise CredentialError(
                    f"AcoustID rejected the application key ({exc}). Fix DJSET_ACOUSTID_KEY and "
                    "run identify again — nothing has been recorded against any file."
                ) from exc
            if exc.code == _USER_KEY_REQUIRED:
                # Mandatory from 2027-01-01. Not a reason to stop a run or to call a file
                # unidentified: fingerprint matching is unavailable for the rest of this run,
                # tags and MusicBrainz are not. Fall through with no hits.
                report.acoustid_user_required += 1
                hits = []
            else:
                raise LibraryError(
                    f"identify stopped: {exc}. Nothing has been recorded against this file; "
                    "run identify again when the source is answering."
                ) from exc
        strong = [h for h in hits if h.score >= ACCEPT["acoustid_score"] and h.recording_mbid]
        candidates = [
            {"mbid": h.recording_mbid, "score": h.score, "title": h.title,
             "artist": h.artist, "method": "acoustid"}
            for h in hits[:5]
        ]
        if strong:
            top = strong[0]
            tied = {
                h.recording_mbid
                for h in strong
                if h.recording_mbid != top.recording_mbid
                and abs(h.score - top.score) < ACCEPT["acoustid_tie"]
            }
            if tied:
                reason = (
                    f"{len(tied) + 1} recordings match this fingerprint equally; "
                    "the print cannot separate them"
                )
                catalog.set_identity(
                    conn, file_id, state="ambiguous", method="acoustid",
                    acoustid_id=top.acoustid_id, confidence=top.score,
                    reason=reason,
                    detail=candidates, resolved_at=now,
                )
                return {"state": "ambiguous",
                        "reason": reason,
                        "candidates": candidates}
            _record_identity(
                conn, file_id, mbid=str(top.recording_mbid), method="acoustid",
                confidence=top.score, acoustid_id=top.acoustid_id,
                title=top.title, artist=top.artist, now=now,
            )
            return {"state": "resolved", "method": "acoustid"}

    # -- 2. text search ---------------------------------------------------
    if use_musicbrainz and http is not None and title:
        results = musicbrainz.search_recording(http, artist=artist, title=title, limit=5)
        candidates = [
            {"mbid": c.mbid, "score": c.score, "title": c.title, "artist": c.artist,
             "duration_s": c.duration_s, "method": "musicbrainz-text"}
            for c in results
        ]
        passing = [
            c for c in results
            if c.mbid and c.score >= ACCEPT["mb_score"]
            and _duration_gate(c.duration_s, duration_s)
        ]
        if len(passing) == 1:
            best = passing[0]
            _record_identity(
                conn, file_id, mbid=str(best.mbid), method="musicbrainz-text",
                confidence=best.score, title=best.title, artist=best.artist, now=now,
            )
            return {"state": "resolved", "method": "musicbrainz-text"}
        if len(passing) > 1:
            catalog.set_identity(
                conn, file_id, state="ambiguous", method="musicbrainz-text",
                confidence=passing[0].score,
                reason=f"{len(passing)} recordings pass score and duration",
                detail=candidates, resolved_at=now,
            )
            return {"state": "ambiguous",
                    "reason": "several recordings pass the score and duration gate",
                    "candidates": candidates}
        if results:
            catalog.set_identity(
                conn, file_id, state="quarantined", method="musicbrainz-text",
                confidence=results[0].score,
                reason="no result passed score + duration", detail=candidates,
                resolved_at=now,
            )
            return {"state": "quarantined",
                    "reason": "no search result passed the score and duration gate",
                    "candidates": candidates}

    # -- 3. nothing to go on ----------------------------------------------
    # A miss and a blank are different facts and the catalog keeps them apart. ``method='acoustid'``
    # means a fingerprint was taken, sent, and AcoustID had nothing — a statement about the index,
    # not about the file. ``method='none'`` means nothing was ever asked. Reading a miss as "this
    # file is junk" is the mistake this split exists to prevent, and ``--recheck`` can revisit the
    # first kind for one request each without re-fingerprinting.
    if looked_up:
        method = "acoustid"
        reason = (
            "AcoustID has no fingerprint match"
            + (f" ({len(candidates)} result(s), none at the acceptance score)" if candidates else
               " (no results)")
        )
    else:
        method = "none"
        if not title:
            reason = "no artist or title to search with"
        elif http is None:
            reason = "no lookup available: this run had no network client"
        elif artist is None:
            reason = "no artist, and no lookup answered"
        else:
            reason = "no confident match"
    if method == "acoustid":
        report.acoustid_miss += 1
    catalog.set_identity(
        conn, file_id, state="unidentified", method=method, reason=reason,
        detail=candidates or None, resolved_at=now,
    )
    return {"state": "unidentified", "reason": reason}


def _record_identity(
    conn: sqlite3.Connection,
    file_id: str,
    *,
    mbid: str,
    method: str,
    confidence: float,
    now: str,
    acoustid_id: str | None = None,
    title: str | None = None,
    artist: str | None = None,
) -> None:
    catalog.set_identity(
        conn, file_id, state="resolved", method=method, recording_mbid=mbid,
        acoustid_id=acoustid_id, confidence=confidence, resolved_at=now,
    )
    catalog.add_claim(
        conn, file_id=file_id, field="recording_mbid", value=mbid,
        source=method.split("-")[0], confidence=confidence, fetched_at=now,
    )
    if title:
        catalog.add_claim(conn, file_id=file_id, field="title", value=title,
                          source=method.split("-")[0], confidence=confidence,
                          fetched_at=now)
    if artist:
        catalog.add_claim(conn, file_id=file_id, field="artist", value=artist,
                          source=method.split("-")[0], confidence=confidence,
                          fetched_at=now)
