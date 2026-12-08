"""The acquisition list: what to go and get, built from what he actually played.

The collection was destroyed about fifteen years ago. What survives is Last.fm's record of
44,036 plays, and that record is now the shopping list: rank it by how much he listened, put the
loved tracks at the front, and keep the two kinds of evidence apart.

**The dates are two different things wearing one field name.** 29,248 of the 44,036 plays carry
``uts`` values of 1..29248 — a bulk import that numbered its rows instead of timestamping them.
Those plays are real listens and must count; their timestamps are not dates and must never be
read as one. Only the 14,788 plays dated 2008-09-06 → 2015-11-11 (UTC) can say when something
was played. So a row's ``plays`` counts every play, while ``first_played``/``last_played`` come
from the dated subset alone, and a row with no dated play says "undated" rather than inventing a
date or sorting as if it were old.

That is also why nothing here is ordered by recency. Ranking is plays, then loved, and a stable
tiebreak, so the same input always produces the same list — a shopping list that reshuffles
between runs is a list you cannot work through.

Personal data, so it is written beside the catalog and never into the repository
(:func:`djset.library.paths.library_home`).
"""

from __future__ import annotations

import csv
import io
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Protocol, Sequence

from .paths import LibraryPaths

__all__ = [
    "DATED_FLOOR",
    "Entry",
    "build",
    "owned_pairs",
    "render_csv",
    "render_markdown",
    "write",
]

#: Below this, a ``uts`` is not a Unix timestamp. 1e9 is 2001-09-09; the undated block in the
#: real history runs 1..29248, and the dated block starts at 1220674614 (2008-09-06). Anything
#: under the floor is counted as a play and ignored as a date.
DATED_FLOOR = 1_000_000_000

#: How many rows the "acquire these first" section carries.
TOP_DEFAULT = 200


def _date(uts: int | None) -> str | None:
    if uts is None:
        return None
    return datetime.fromtimestamp(uts, timezone.utc).strftime("%Y-%m-%d")


def norm(text: str) -> str:
    """Match key for comparing against the catalog: case and spacing, nothing cleverer.

    Not used to group plays — Last.fm already decides what "the same track" means, and folding
    two spellings here would silently merge two entries he can see as separate. This is only
    for "is this pair already on disk", where case and doubled spaces are the real-world
    differences between a scrobble and a file's tags.
    """
    return " ".join(text.split()).casefold()


class Play(Protocol):
    """What a scrobble or a loved track has to look like. The Last.fm store's own record fits.

    Declared as read-only properties: the store's record is a frozen dataclass, and a mutable
    attribute in a Protocol would exclude it structurally.
    """

    @property
    def artist(self) -> str: ...

    @property
    def track(self) -> str: ...

    @property
    def uts(self) -> int: ...


@dataclass(frozen=True, slots=True)
class Entry:
    """One artist+track pair, with the two kinds of evidence kept apart."""

    artist: str
    track: str
    plays: int
    dated_plays: int
    undated_plays: int
    loved: bool
    first_uts: int | None
    last_uts: int | None
    in_library: bool = False

    @property
    def dated(self) -> str:
        """``dated``, ``undated``, or ``mixed`` — what the dates on this row mean."""
        if self.dated_plays and self.undated_plays:
            return "mixed"
        if self.dated_plays:
            return "dated"
        return "undated"

    @property
    def first_played(self) -> str | None:
        return _date(self.first_uts)

    @property
    def last_played(self) -> str | None:
        return _date(self.last_uts)

    @property
    def sort_key(self) -> tuple[int, int, str, str]:
        """Loved first, then plays descending, then a tiebreak that never moves."""
        return (
            0 if self.loved else 1,
            -self.plays,
            self.artist.casefold(),
            self.track.casefold(),
        )

    def to_row(self) -> list[str]:
        return [
            self.artist,
            self.track,
            str(self.plays),
            "true" if self.loved else "false",
            self.first_played or "",
            self.last_played or "",
            self.dated,
        ]


def build(
    scrobbles: Iterable[Play],
    loved: Iterable[Play],
    *,
    owned: Iterable[tuple[str, str]] = (),
) -> list[Entry]:
    """Rank every pair in the history. ``scrobbles`` and ``loved`` are Last.fm store records.

    A loved track that was never scrobbled still belongs on the list — it is something he wants
    and does not have — so the union is taken, not just the plays. Its loved record carries a
    ``uts`` too, but that is the date he *loved* it, not a play: it never becomes a play date.
    """
    counts: dict[tuple[str, str], int] = {}
    dated_counts: dict[tuple[str, str], int] = {}
    first: dict[tuple[str, str], int] = {}
    last: dict[tuple[str, str], int] = {}

    for play in scrobbles:
        key = (str(play.artist), str(play.track))
        counts[key] = counts.get(key, 0) + 1
        uts = int(play.uts)
        if uts < DATED_FLOOR:
            continue  # a real play with a placeholder timestamp: counted, never dated
        dated_counts[key] = dated_counts.get(key, 0) + 1
        if key not in first or uts < first[key]:
            first[key] = uts
        if key not in last or uts > last[key]:
            last[key] = uts

    loved_keys = {(str(t.artist), str(t.track)) for t in loved}
    owned_keys = {(norm(a), norm(t)) for a, t in owned}

    entries: list[Entry] = []
    for key in set(counts) | loved_keys:
        plays = counts.get(key, 0)
        dated = dated_counts.get(key, 0)
        entries.append(
            Entry(
                artist=key[0],
                track=key[1],
                plays=plays,
                dated_plays=dated,
                undated_plays=plays - dated,
                loved=key in loved_keys,
                first_uts=first.get(key),
                last_uts=last.get(key),
                in_library=(norm(key[0]), norm(key[1])) in owned_keys,
            )
        )
    entries.sort(key=lambda entry: entry.sort_key)
    return entries


def owned_pairs(conn: object) -> set[tuple[str, str]]:
    """Artist+track pairs the catalog already resolves, via ``v_best_claim``.

    Deliberately tolerant of an empty catalog: no rows means nothing is owned, which is the
    truth today.
    """
    rows = conn.execute(  # type: ignore[attr-defined]
        "SELECT artist, title FROM ("
        "  SELECT file_id,"
        "    MAX(CASE WHEN field = 'artist' THEN value END) AS artist,"
        "    MAX(CASE WHEN field = 'title'  THEN value END) AS title"
        "  FROM v_best_claim WHERE field IN ('artist', 'title') GROUP BY file_id"
        ") WHERE artist IS NOT NULL AND title IS NOT NULL"
    ).fetchall()
    return {(str(row[0]), str(row[1])) for row in rows}


def render_csv(entries: Sequence[Entry]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        ["artist", "track", "plays", "loved", "first_played", "last_played", "dated/undated"]
    )
    for entry in entries:
        writer.writerow(entry.to_row())
    return buffer.getvalue()


def _row(index: int, entry: Entry) -> str:
    loved = "★" if entry.loved else ""
    last = entry.last_played or "—"
    return (
        f"| {index} | {entry.artist} | {entry.track} | {entry.plays} | {loved} "
        f"| {last} | {entry.dated} |"
    )


_TABLE_HEAD = (
    "| # | artist | track | plays | loved | last played | dates |\n"
    "|---:|---|---|---:|:---:|---|---|"
)


def render_markdown(
    entries: Sequence[Entry],
    *,
    total_plays: int,
    dated_plays: int,
    undated_plays: int,
    loved_total: int,
    owned_count: int,
    top: int = TOP_DEFAULT,
    generated: str | None = None,
) -> str:
    stamp = generated or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    head = [
        "# Acquisition list",
        "",
        f"Generated {stamp} from **{total_plays:,} plays** across **{len(entries):,} distinct",
        "artist+track pairs**.",
        "",
        "## How to read this",
        "",
        f"* **{undated_plays:,} of {total_plays:,} plays carry placeholder timestamps** "
        "(a bulk import numbered its rows `uts` 1..29248 instead of dating them). Those plays "
        "are real listens and are counted; they contribute **no date**.",
        f"* **{dated_plays:,} plays are dated** (2008-09-06 → 2015-11-11, UTC) and are the only "
        "source of `first_played` / `last_played`. A row marked `undated` has no dated play at "
        "all; `mixed` means some of its plays are dated and the dates shown come only from those.",
        "* Nothing here is ordered by recency. The order is **loved first** "
        f"({loved_total:,} loved), **then play count**, then artist and track so the list never "
        "reshuffles between runs.",
        f"* The collection is gone. Pairs already matched to a file in the catalog are excluded "
        f"from this list — **{owned_count:,}** matched at generation time.",
        "",
        "## What this is for",
        "",
        "Unmatched scrobbles are what to acquire. Unmatched files — a track on disk that was "
        "never scrobbled — are what identification got wrong. This file is the first half.",
        "",
        f"## The first {min(top, len(entries))} to acquire",
        "",
        _TABLE_HEAD,
    ]
    body = [_row(i, entry) for i, entry in enumerate(entries[:top], 1)]
    rest = [
        "",
        f"## The full list ({len(entries):,})",
        "",
        _TABLE_HEAD,
    ]
    body += [_row(i, entry) for i, entry in enumerate(entries, 1)]
    return "\n".join(head + body + rest) + "\n"


def _write_private(path: Path, text: str) -> None:
    """Write-then-rename, 0600 from the first byte — the same rule as the Last.fm store."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write(
    entries: Sequence[Entry],
    lib: LibraryPaths,
    *,
    top: int = TOP_DEFAULT,
    **meta: object,
) -> tuple[Path, Path]:
    """Write ``acquisition.md`` and ``acquisition.csv`` into the library home, both 0600."""
    markdown = lib.home / "acquisition.md"
    spreadsheet = lib.home / "acquisition.csv"
    _write_private(markdown, render_markdown(entries, top=top, **meta))  # type: ignore[arg-type]
    _write_private(spreadsheet, render_csv(entries))
    return markdown, spreadsheet
