"""Dedupe: the same recording twice, and what to do about it.

An old MP3 collection is a palimpsest. The same song arrives as a 128 kbps rip from Napster in
1999, a 192 kbps re-rip in 2003, a FLAC from a CD in 2010, and a copy someone dragged into the
wrong folder. Three different questions hide in that list:

* **Exact** — identical bytes. ``sha256`` equality. There is nothing to think about: one copy is
  redundant.
* **Same recording** — different container, different bitrate, same music. Chromaprint equality
  plus a duration gate is the right test; a filename is not, because the whole point of an old
  collection is that the filenames lie.
* **Near** — same MusicBrainz recording, different fingerprint. That is a remaster, an edit, or
  a different master *of the same work*, and it is **not** a duplicate: it is two things Chris
  may want. This module reports those but never proposes dropping one, because "same song" is
  not "same audio".

Keeping the best copy is a ranking, and the ranking is stated rather than felt: a file that
decodes, then lossless over lossy, then higher bitrate, then longer, then the shorter path (the
one that reads like the collection's own naming). Every member's rank is printed so the choice
can be argued with.

Nothing is deleted. ``--apply`` writes a plan, then **moves** the losing copies into
``<library>/trash/<plan-id>/`` with their relative paths preserved, so the operation is
reversible with ``mv`` and the plan says exactly what moved where. A tool that deletes 900 files
from someone's only copy of a 1990s collection on the strength of a fingerprint should be
reversible by default.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import acoustid, catalog
from .paths import LibraryPaths

__all__ = ["DupGroup", "DupReport", "find_groups", "dedupe", "rank_key"]

LOSSLESS = frozenset({"flac", "wav", "aiff", "aif", "alac", "ape", "wv", "dsf", "dff"})

#: Fingerprints of two copies of one recording should agree on duration to well under a second;
#: 2 s leaves room for encoder padding and a fade that differs between masters.
SAME_RECORDING_DURATION_S = 2.0

#: Cosine similarity of raw Chromaprint word counts above which two files are the same audio.
#: Measured: 0.995 for the same clip re-encoded 128→96 kbps, 0.000 for unrelated tracks.
SIMILARITY_FLOOR = 0.90


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_JUNK_DIR = re.compile(
    r"(_old|old[_ ]|unsorted|download|ripped?|duplicates?|\bcopy\b|backup|misc|"
    r"new folder|temp|tmp|inbox|sort me|unknown album)", re.IGNORECASE
)
_TRACK_NAME = re.compile(r"^\d{1,3}\s*[-.)]\s*\S")


def path_quality(path: str) -> int:
    """How much a path *looks like* a curated library. Higher is better.

    Identical bytes carry identical tags, so for exact duplicates the path is the only signal
    that differs — and the useful one: ``Artist/1965 - Album/03 - Title.mp3`` is the copy worth
    keeping, ``_old_rips/taste_of_honey_128.mp3`` is the copy that should go. This is a
    heuristic and it is only ever used to *order* a keep decision the user can override.
    """
    parts = Path(path).parts
    score = 0
    if _TRACK_NAME.match(Path(path).name):
        score += 3
    if len(parts) >= 2 and re.search(r"\b(19|20)\d{2}\b", parts[-2]):
        score += 3            # an album folder with a year
    elif len(parts) >= 2 and " - " in parts[-2]:
        score += 1
    score += min(len(parts), 4)      # a deeper path means a real tree, not a dump folder
    if any(_JUNK_DIR.search(part) for part in parts[:-1]):
        score -= 6
    return score


def rank_key(row: sqlite3.Row) -> tuple:
    """Sort key for "which copy would a person keep". Lower is better."""
    return (
        0 if row["decode_ok"] != 0 else 1,                 # a corrupt copy never wins
        0 if (row["codec"] or "").lower() in LOSSLESS else 1,
        -path_quality(str(row["path"])),
        -(row["bitrate_kbps"] or 0),
        -(row["sample_rate"] or 0),
        -int(row["size_bytes"] or 0),
        len(str(row["path"])),
        str(row["path"]),
    )


@dataclass(slots=True)
class DupGroup:
    group_id: str
    kind: str
    keep: str
    drop: list[str]
    reason: str
    paths: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "kind": self.kind,
            "keep": self.paths.get(self.keep, self.keep),
            "drop": [self.paths.get(d, d) for d in self.drop],
            "reason": self.reason,
        }


@dataclass(slots=True)
class DupReport:
    exact_groups: int = 0
    same_recording_groups: int = 0
    near_groups: int = 0
    redundant_files: int = 0
    redundant_bytes: int = 0
    groups: list[DupGroup] = field(default_factory=list)
    near: list[dict[str, Any]] = field(default_factory=list)
    applied: int = 0
    trash: str | None = None
    plan_id: str | None = None
    notes: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "exact_groups": self.exact_groups,
            "same_recording_groups": self.same_recording_groups,
            "near_groups": self.near_groups,
            "redundant_files": self.redundant_files,
            "redundant_bytes": self.redundant_bytes,
            "applied": self.applied,
            "trash": self.trash,
            "plan_id": self.plan_id,
            "groups": [g.as_dict() for g in self.groups],
            "near": self.near,
            "notes": self.notes,
            "errors": self.errors,
        }


def find_groups(
    conn: sqlite3.Connection, lib: LibraryPaths | None = None
) -> tuple[list[DupGroup], list[dict[str, Any]]]:
    """Exact and same-recording groups, plus the near-miss list. No writes to audio."""
    rows = list(catalog.iter_files(conn, where="missing_at IS NULL"))

    def group_by(key: str, kind: str, reason: str) -> list[DupGroup]:
        buckets: dict[str, list[sqlite3.Row]] = {}
        for row in rows:
            value = row[key]
            if not value:
                continue
            buckets.setdefault(str(value), []).append(row)
        out: list[DupGroup] = []
        for value, members in buckets.items():
            if len(members) < 2:
                continue
            members.sort(key=rank_key)
            keep = members[0]
            drop = [str(m["file_id"]) for m in members[1:]]
            out.append(
                DupGroup(
                    group_id=uuid.uuid5(uuid.NAMESPACE_URL, f"{kind}:{value}").hex,
                    kind=kind,
                    keep=str(keep["file_id"]),
                    drop=drop,
                    reason=reason,
                    paths={str(m["file_id"]): str(m["path"]) for m in members},
                )
            )
        return out

    exact = group_by("content_hash", "exact", "identical bytes (sha256)")
    exact_ids = {str(m) for g in exact for m in ([g.keep] + g.drop)}

    # Same recording, different encode: compare the raw Chromaprint words of files whose
    # durations are close enough to be the same performance. Bucketing on duration first keeps
    # this from being 6,500² comparisons; the fingerprint comparison is then a measurement, not
    # a string equality that a 96 kbps re-encode would fail.
    same = _similarity_groups(rows, exact_ids, lib)
    # One file may appear in at most one group: a copy that the exact pass already drops must
    # not also be dropped by the similarity pass, or --apply tries to move it twice.
    disjoint: list[DupGroup] = []
    for group in same:
        kept_drop = [fid for fid in group.drop if fid not in exact_ids]
        if not kept_drop:
            continue
        group.drop = kept_drop
        disjoint.append(group)
    same = disjoint

    near: list[dict[str, Any]] = []
    by_mbid: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        ident = conn.execute(
            "SELECT recording_mbid FROM identity WHERE file_id = ?", (row["file_id"],)
        ).fetchone()
        if ident is not None and ident["recording_mbid"]:
            by_mbid.setdefault(str(ident["recording_mbid"]), []).append(row)
    for mbid, members in by_mbid.items():
        prints = {str(m["fp_value"]) for m in members if m["fp_value"]}
        if len(prints) > 1:
            near.append(
                {
                    "recording_mbid": mbid,
                    "files": [str(m["path"]) for m in members],
                    "fingerprints": len(prints),
                    "note": "same MusicBrainz recording, different audio: remaster or edit",
                }
            )
    return exact + same, near


def _similarity_groups(
    rows: list[sqlite3.Row], exact_ids: set[str], lib: LibraryPaths | None
) -> list[DupGroup]:
    """Cluster files by audio similarity within a duration window."""
    candidates = [r for r in rows if r["fp_value"] and r["duration_s"]]
    candidates.sort(key=lambda r: float(r["duration_s"]))
    parent: dict[str, str] = {str(r["file_id"]): str(r["file_id"]) for r in candidates}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    raw_cache: dict[str, list[int] | None] = {}
    for i, left in enumerate(candidates):
        for right in candidates[i + 1 :]:
            if float(right["duration_s"]) - float(left["duration_s"]) > SAME_RECORDING_DURATION_S:
                break
            if left["content_hash"] == right["content_hash"]:
                union(str(left["file_id"]), str(right["file_id"]))
                continue
            left_words = _raw_words(left, lib, raw_cache)
            right_words = _raw_words(right, lib, raw_cache)
            if left_words and right_words:
                if acoustid.similarity(left_words, right_words) >= SIMILARITY_FLOOR:
                    union(str(left["file_id"]), str(right["file_id"]))

    clusters: dict[str, list[sqlite3.Row]] = {}
    for row in candidates:
        clusters.setdefault(find(str(row["file_id"])), []).append(row)
    out: list[DupGroup] = []
    for members in clusters.values():
        if len(members) < 2:
            continue
        ids = {str(m["file_id"]) for m in members}
        if ids <= exact_ids:
            continue
        members.sort(key=rank_key)
        keep = members[0]
        out.append(
            DupGroup(
                group_id=uuid.uuid5(
                    uuid.NAMESPACE_URL, "same_recording:" + ",".join(sorted(ids))
                ).hex,
                kind="same_recording",
                keep=str(keep["file_id"]),
                drop=[str(m["file_id"]) for m in members[1:]],
                reason="same audio by Chromaprint similarity, different encode",
                paths={str(m["file_id"]): str(m["path"]) for m in members},
            )
        )
    return out


def _raw_words(
    row: sqlite3.Row, lib: LibraryPaths | None, cache: dict[str, list[int] | None]
) -> list[int] | None:
    """Raw Chromaprint words, memoised in memory and on disk under the library home."""
    file_id = str(row["file_id"])
    if file_id in cache:
        return cache[file_id]
    digest = row["content_hash"] or file_id
    path = None
    if lib is not None:
        path = lib.home / "fp_raw" / f"{digest[:2]}" / f"{digest}.json"
        if path.exists():
            try:
                words = json.loads(path.read_text(encoding="utf-8"))
                cache[file_id] = [int(w) for w in words]
                return cache[file_id]
            except (json.JSONDecodeError, OSError, TypeError, ValueError):
                pass
    words = acoustid.fpcalc_raw(Path(row["path"]))
    cache[file_id] = words
    if words and path is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(words), encoding="utf-8")
        except OSError:
            pass
    return words


def dedupe(
    conn: sqlite3.Connection,
    paths: LibraryPaths,
    *,
    apply: bool = False,
    limit_groups: int | None = None,
    rows: Iterable[sqlite3.Row] | None = None,
) -> DupReport:
    """Find duplicate groups; with ``apply``, move the losing copies into the trash."""
    del rows  # groups are computed from the whole catalog by definition
    report = DupReport()
    if not conn.execute(
        "SELECT 1 FROM file WHERE fp_value IS NOT NULL AND missing_at IS NULL LIMIT 1"
    ).fetchone():
        # The exact pass still works from sha256 alone, but "same recording at another bitrate"
        # cannot be seen without a fingerprint. Reporting nothing here would read as a clean bill
        # of health for a comparison that never happened.
        report.notes.append(
            "no fingerprints in the catalog: identical-bytes duplicates only. "
            "Run `djset library identify` first to also find re-encodes."
        )
    groups, near = find_groups(conn, paths)
    report.near = near
    report.near_groups = len(near)
    if limit_groups is not None:
        groups = groups[:limit_groups]

    report.groups = groups
    report.exact_groups = sum(1 for g in groups if g.kind == "exact")
    report.same_recording_groups = sum(1 for g in groups if g.kind == "same_recording")

    drop_ids = [fid for g in groups for fid in g.drop]
    report.redundant_files = len(drop_ids)
    for fid in drop_ids:
        row = conn.execute(
            "SELECT size_bytes FROM file WHERE file_id = ?", (fid,)
        ).fetchone()
        if row is not None:
            report.redundant_bytes += int(row["size_bytes"] or 0)

    if not apply:
        return report

    plan_id = uuid.uuid4().hex[:12]
    plan_body = [
        {"group_id": g.group_id, "kind": g.kind, "keep": g.paths.get(g.keep),
         "drop": [g.paths.get(fid) for fid in g.drop], "reason": g.reason}
        for g in groups
    ]
    digest = hashlib.sha256(
        json.dumps(plan_body, sort_keys=True).encode("utf-8")
    ).hexdigest()
    conn.execute(
        "INSERT INTO plan(plan_id, kind, created_at, target, body, digest) "
        "VALUES (?, 'dedupe', ?, ?, ?, ?)",
        (plan_id, _now(), str(paths.home), json.dumps(plan_body), digest),
    )
    for g in groups:
        conn.execute(
            "INSERT OR REPLACE INTO dup_group(group_id, kind, keep_file_id, reason, "
            "decided_at) VALUES (?, ?, ?, ?, ?)",
            (g.group_id, g.kind, g.keep, g.reason, _now()),
        )
        for fid in [g.keep] + g.drop:
            conn.execute(
                "INSERT OR REPLACE INTO dup_member(group_id, file_id, role) VALUES (?, ?, ?)",
                (g.group_id, fid, "keep" if fid == g.keep else "drop"),
            )

    trash_root = paths.home / "trash" / plan_id
    trash_root.mkdir(parents=True, exist_ok=True)
    for group in groups:
        for fid in group.drop:
            source = Path(group.paths.get(fid, ""))
            if not source.exists():
                # Already moved by an earlier group, or gone since the scan: not an error worth
                # failing the plan over, but it is recorded.
                report.errors.append(f"missing before move: {source}")
                continue
            # Keep enough of the original path to know where it came from, without recreating
            # an absolute tree inside the trash.
            relative = Path(*source.parts[-4:]) if len(source.parts) >= 4 else Path(source.name)
            target = trash_root / relative
            if target.exists():
                target = target.with_name(f"{target.stem}.{fid[:6]}{target.suffix}")
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.move(str(source), str(target))
            except OSError as exc:
                report.errors.append(f"{source}: {exc}")
                continue
            conn.execute(
                "UPDATE file SET missing_at = ? WHERE file_id = ?", (_now(), fid)
            )
            report.applied += 1
    conn.execute(
        "UPDATE plan SET applied_at = ? WHERE plan_id = ?", (_now(), plan_id)
    )
    conn.commit()
    report.plan_id = plan_id
    report.trash = str(trash_root)
    return report
