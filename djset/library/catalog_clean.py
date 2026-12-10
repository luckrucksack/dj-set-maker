"""Catalog clean: collapse the same track spelled five ways, and quarantine titles that aren't titles.

The scrobble archive is the only surviving record of a collection whose files are gone, so the
work here is **canonicalisation, not deletion**. Everything this module writes is additive:

* ``catalog.json`` — one entry per real track, with the spellings that were folded into it and the
  play counts those spellings carried.
* ``merge-manifest.jsonl`` — one line per merge, naming the key, the winner, the losers and the
  rule that decided it, so any merge can be argued with or undone.
* ``quarantine.jsonl`` — rows that carry no title worth keeping ("30 of 32"), with the rule and
  the evidence that put them there. They stay in the source; they just stop being catalog entries.
* ``report.md`` — the counts.

Nothing is deleted and the source files are opened read-only. A tool that rewrites the last record
of someone's listening history has to be boring and reversible; this one is.

The rules, in the order they run:

1. **Exact-normalised merge.** Case, accents, punctuation, ``&``/``and``, ``The`` prefixes and
   ``(feat. …)`` / ``(remastered)`` tails are noise. Two spellings that agree once the noise is
   gone are the same track. If they are the same words typed differently, the well-formed one wins
   outright — title case, stopwords lowercase — because a case fix is not a different title. If
   the wording differs, the archive's own habit wins: the most-played spelling.
2. **Artist spelling repair.** Two artist names that differ only by a typo or a variant
   (``Missy Elliot`` / ``Missy Elliott``, ``Keith Jarret`` / ``Keith Jarrett``) are clustered by
   similarity, and the cluster is renamed to its most-played member. Track titles are not touched:
   a title typo can be a different song, an artist typo cannot. A leading ``The`` must agree on
   both sides (``Lion`` is not ``The Lions``), and one-edit collisions between proven-different
   acts (``The Beastles``) are recorded in ``DISTINCT_ACTS`` rather than guessed at.
3. **Quarantine.** A title that is only a position — ``30 of 32``, ``12 of 32`` — identifies
   nothing. It is moved to the quarantine file, not merged into a neighbour it might not be.
4. **Reported, never merged.** Audiobook chapters under different naming schemes (``Ch 03 - A
   Short Rest`` vs ``Chapter 01 - 01 The Departure of Boromir``) may be the same recording, but
   "may be" is not evidence, and two chapter rips are two things. They are counted and left alone.

Usage::

    python -m djset.library.catalog_clean --out ~/.local/share/djset/library/catalog
    python -m djset.library.catalog_clean --dry-run      # counts only, writes nothing
"""

from __future__ import annotations

import argparse
import json
import re
import string
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable, Iterator

DEFAULT_SOURCE = Path.home() / ".local/share/djset/library/repair"
DEFAULT_OUT = Path.home() / ".local/share/djset/library/catalog"

# Similarity floor for "these two artist names are the same act". Deliberately high: the cost of a
# wrong merge (two acts become one) is higher than the cost of a missed merge (a stray spelling).
ARTIST_SIMILARITY = 0.88

# One-edit collisions that string distance cannot separate, recorded only when the archive proves
# they are different acts. ``Vassengutane``/``Vassendgutane`` has the same shape and is a typo, so
# there is no structural rule that separates this class — evidence does it, and it is written down
# instead of guessed at. Keyed by the frozenset of the two *normalised* names, which is the form the
# comparison actually sees.
DISTINCT_ACTS = {
    frozenset(("beatles", "beastles")):
        "The Beastles is dj BC's Beatles/Beastie Boys mashup project (tracks: 'Tripper Trouble', "
        "'Root Down Reprise'); a different act, not a spelling of The Beatles",
}

# Only *packaging* tails fold. ``[with Eric Clapton]`` is a credit, not a spelling of the same
# recording — folding it turned a live guest version into the studio track, so ``with`` is out.
_FEAT_TAIL = re.compile(r"[\(\[]\s*(feat\.?|ft\.?|remaster\w*|digitally remastered|explicit|"
                        r"album version|clean|bonus track)[^\)\]]*[\)\]]", re.I)
_DASH_TAIL = re.compile(r"\s*[-–]\s*(remaster\w*|album version|explicit|clean)\s*$", re.I)
_FEAT_WORD = re.compile(r"\b(feat|ft)\b\.?.*$", re.I)
_POSITIONAL = re.compile(r"^\s*\d+\s+of\s+\d+\s*$", re.I)
_PART_MARKER = re.compile(r"\s+(?:ii|iii|iv|v|2|part\s+\d+)$", re.I)
_CHAPTERISH = re.compile(r"^\s*(ch|chapter|book|disc|cd)\b", re.I)

# Title-case stopwords: lowercase mid-title, capitalised as the first word or after a colon.
_STOPWORDS = frozenset({"the", "of", "and", "a", "an", "in", "on", "to", "for", "at", "by",
                        "or", "nor"})
_PUNCT = string.punctuation + "“”‘’…–—"


def _strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


# Apostrophes are punctuation, not a word break: ``Wasnt`` and ``Wasn't`` are one title typed two
# ways. ``´`` (U+00B4) is a dead-key apostrophe, not an accent, and scrobblers emit it; NFKD
# decomposes it to a space plus a combining acute, so it must be dropped before accents are folded.
_APOSTROPHES = ("'", "’", "´", "`", "ʼ", "′")


def _drop_apostrophes(text: str) -> str:
    for apostrophe in _APOSTROPHES:
        text = text.replace(apostrophe, "")
    return text


def normalise(text: str) -> str:
    """Fold everything that is spelling rather than identity."""
    s = _strip_accents(_drop_apostrophes(text or "")).casefold()
    s = _FEAT_TAIL.sub(" ", s)
    s = _DASH_TAIL.sub(" ", s)
    s = s.replace("&", " and ").replace("+", " and ")
    s = _FEAT_WORD.sub(" ", s)
    s = re.sub(r"[^\w\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return re.sub(r"^the\s+", "", s)


def _wording(text: str) -> tuple[str, ...]:
    """A spelling's words with case and punctuation gone.

    Two spellings with the same wording are the same title typed differently, so the well-formed
    one wins outright. Two spellings with different wording are different titles, and the
    archive's own habit — plays — decides.
    """
    return tuple(re.findall(r"[a-z0-9]+", _strip_accents(_drop_apostrophes(text or "")).casefold()))


def _defects(text: str) -> int:
    """Count case decisions that are wrong for title case; 0 is well formed.

    Stopwords stay lowercase except as the first word or after a colon; every other word is
    capitalised, and a token with no letters at all (``[*]``) is not a word. Counting *capitalised*
    words instead rewarded over-capitalisation: ``We Got The Beat`` scored above ``We Got the
    Beat``, and a 3-play spelling beat the 30-play correct one.
    """
    defects = 0
    after_colon = False
    for i, token in enumerate((text or "").split()):
        core = token.strip(_PUNCT)
        ends_colon = token.endswith(":")
        if not core:
            # A bare ``&`` is a conjunction, not noise; ``[*]`` is not a word at all.
            defects += 0 if token == "&" else 1
        else:
            capital = core[0].isupper()
            word = core.casefold().replace("’", "'")
            if i == 0 or after_colon:
                defects += 0 if capital else 1
            elif word in _STOPWORDS:
                defects += 1 if capital else 0
            else:
                defects += 0 if capital else 1
        after_colon = ends_colon
    return defects


def _has_the(name: str) -> bool:
    """Whether the credit is written with a leading 'The'.

    normalise() strips 'The' because it is noise when *sorting*; it is not noise when deciding
    identity. Stripping it joined ``Lion`` to ``The Lions`` — two different acts — so the status
    has to agree before two names may be treated as one.
    """
    return bool(re.match(r"^\s*the\s+", _strip_accents(name or "").casefold()))


@dataclass
class Entry:
    artist: str
    track: str
    plays: int = 0
    variants: list[dict] = field(default_factory=list)
    bucket: str = "music"

    @property
    def key(self) -> tuple[str, str]:
        return (normalise(self.artist), normalise(self.track))

    def as_dict(self) -> dict:
        return {
            "artist": self.artist,
            "track": self.track,
            "plays": self.plays,
            "bucket": self.bucket,
            "variants": self.variants,
        }


def _read_ndjson(path: Path) -> Iterator[dict]:
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def load_rows(source: Path) -> list[dict]:
    """Every row we have, tagged with the bucket it came from."""
    rows: list[dict] = []
    music = source / "scrobbles.repaired.ndjson"
    if music.exists():
        for r in _read_ndjson(music):
            rows.append({"artist": str(r.get("artist") or ""), "track": str(r.get("track") or ""),
                         "bucket": "music"})
    spoken = source / "spoken-word.json"
    if spoken.exists():
        for r in json.loads(spoken.read_text(encoding="utf-8")):
            rows.append({"artist": str(r.get("artist") or ""), "track": str(r.get("track") or ""),
                         "bucket": "spoken"})
    return rows


def cluster_artists(rows: Iterable[dict]) -> dict[str, str]:
    """Map every artist spelling to the spelling its cluster should keep."""
    counts: Counter[str] = Counter()
    for r in rows:
        counts[r["artist"]] += 1
    names = sorted(counts)
    parent: dict[str, str] = {n: n for n in names}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(names):
        na = normalise(a)
        if not na:
            continue
        for b in names[i + 1:]:
            nb = normalise(b)
            if not nb or na == nb or na[0] != nb[0]:
                continue
            if _has_the(a) != _has_the(b):
                # 'The' may differ only on a multi-word credit. A one-word act gaining or losing
                # 'The' is a different act far more often than a spelling variant (Lion ≠ The
                # Lions), while 'Staples Singers' and 'Go-Gos' are plainly the same acts.
                if " " not in na or " " not in nb:
                    continue
            if frozenset((na, nb)) in DISTINCT_ACTS:
                continue
            # A trailing part marker is identity, not noise: 'Big Audio Dynamite II' is Mick
            # Jones's later band (1994-97), not a spelling of 'Big Audio Dynamite'.
            if bool(_PART_MARKER.search(na)) != bool(_PART_MARKER.search(nb)):
                continue
            if abs(len(na) - len(nb)) > 3:
                continue
            if SequenceMatcher(None, na, nb).ratio() >= ARTIST_SIMILARITY:
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[rb] = ra

    groups: dict[str, list[str]] = defaultdict(list)
    for n in names:
        groups[find(n)].append(n)
    canon: dict[str, str] = {}
    for members in groups.values():
        winner = max(members, key=lambda m: (counts[m], m))
        for m in members:
            canon[m] = winner
    return canon


def build(rows: list[dict]) -> tuple[list[Entry], list[dict], list[dict], dict]:
    """Return (catalog, merges, quarantined, stats). Pure: no I/O."""
    canon = cluster_artists(rows)
    merges: list[dict] = []
    quarantined: list[dict] = []
    entries: dict[tuple[str, str], Entry] = {}

    for r in rows:
        artist_raw, track_raw = r["artist"], r["track"]
        artist = canon.get(artist_raw, artist_raw)

        if _POSITIONAL.match(track_raw or ""):
            quarantined.append({
                "artist": artist_raw,
                "track": track_raw,
                "bucket": r["bucket"],
                "rule": "positional-title",
                "evidence": "title is only '<n> of <m>' — it names a slot, not a work",
            })
            continue

        key = (normalise(artist), normalise(track_raw))
        if not key[1]:
            quarantined.append({
                "artist": artist_raw,
                "track": track_raw,
                "bucket": r["bucket"],
                "rule": "empty-title",
                "evidence": "nothing survives normalisation, so there is nothing to identify",
            })
            continue

        entry = entries.get(key)
        if entry is None:
            entries[key] = Entry(artist=artist, track=track_raw, plays=1, bucket=r["bucket"])
        else:
            entry.plays += 1
            if (artist, track_raw) != (entry.artist, entry.track):
                entry.variants.append({"artist": artist, "track": track_raw, "plays": 1})

    # The winner of each cluster is the best-formed spelling when the wording is identical (a case
    # fix is not a different title), and the most-played wording when it is not (the archive's habit
    # is evidence; a well-formed title we invented is not). The residual count is the rows that
    # already carried the first-seen spelling, so the tally sums to entry.plays instead of
    # double-counting the seed.
    collapsed: list[Entry] = []
    for entry in entries.values():
        tally: Counter[tuple[str, str]] = Counter()
        tally[(entry.artist, entry.track)] = entry.plays - len(entry.variants)
        for v in entry.variants:
            tally[(v["artist"], v["track"])] += v["plays"]
        group_plays: Counter[tuple[str, ...]] = Counter()
        for pair, n in tally.items():
            group_plays[_wording(pair[1])] += n

        def rank(item: tuple[tuple[str, str], int]) -> tuple:
            pair, plays = item
            return (group_plays[_wording(pair[1])], -_defects(pair[1]), plays, pair)

        (wa, wt), wplays = max(tally.items(), key=rank)
        entry.artist, entry.track = wa, wt
        entry.variants = [{"artist": a, "track": t, "plays": n}
                          for (a, t), n in sorted(tally.items(), key=rank, reverse=True)[1:]]
        collapsed.append(entry)
        if entry.variants:
            merges.append({
                "key": list(entry.key),
                "kept": {"artist": wa, "track": wt, "plays": wplays},
                "folded": entry.variants,
                "rule": "normalised-identity",
                "evidence": "spellings agree after case, accent, punctuation, '&'/'and', "
                            "'The' prefix and feat./remaster tails are removed",
            })

    collapsed.sort(key=lambda e: (-e.plays, e.artist.casefold(), e.track.casefold()))

    chapter_dupes = [
        e for e in collapsed
        if _CHAPTERISH.match(e.track) and e.bucket == "spoken"
    ]
    present = {normalise(r["artist"]) for r in rows}
    distinct_kept = sorted(sorted(k) for k in DISTINCT_ACTS if k <= present)
    stats = {
        "rows_in": len(rows),
        "entries_out": len(collapsed),
        "merges": len(merges),
        "rows_folded": sum(sum(v["plays"] for v in m["folded"]) for m in merges),
        "artist_spellings": len({r["artist"] for r in rows}),
        "artist_clusters": len({canon[r["artist"]] for r in rows}),
        "quarantined": len(quarantined),
        "spoken_chapter_entries": len(chapter_dupes),
        "spoken_chapter_plays": sum(e.plays for e in chapter_dupes),
        "total_plays": sum(e.plays for e in collapsed) + len(quarantined),
        "distinct_acts_kept_apart": distinct_kept,
    }
    return collapsed, merges, quarantined, stats


def write(catalog: list[Entry], merges: list[dict], quarantined: list[dict], stats: dict,
          out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "catalog.json").write_text(
        json.dumps({"stats": stats, "entries": [e.as_dict() for e in catalog]},
                   ensure_ascii=False, indent=1), encoding="utf-8")
    with (out / "merge-manifest.jsonl").open("w", encoding="utf-8") as fh:
        for m in merges:
            fh.write(json.dumps(m, ensure_ascii=False) + "\n")
    with (out / "quarantine.jsonl").open("w", encoding="utf-8") as fh:
        for q in quarantined:
            fh.write(json.dumps(q, ensure_ascii=False) + "\n")
    (out / "report.md").write_text(_report(catalog, merges, quarantined, stats), encoding="utf-8")


def _report(catalog: list[Entry], merges: list[dict], quarantined: list[dict], stats: dict) -> str:
    lines = [
        "# Catalog clean",
        "",
        f"| measure | value |",
        f"|---|---:|",
        f"| rows in | {stats['rows_in']:,} |",
        f"| catalog entries out | {stats['entries_out']:,} |",
        f"| merges | {stats['merges']:,} |",
        f"| rows folded into a kept spelling | {stats['rows_folded']:,} |",
        f"| artist spellings in / out | {stats['artist_spellings']:,} / {stats['artist_clusters']:,} |",
        f"| quarantined rows | {stats['quarantined']:,} |",
        f"| spoken-word chapter entries (left alone) | {stats['spoken_chapter_entries']:,} |",
        f"| total plays accounted for | {stats['total_plays']:,} |",
        "",
        "## Largest merges",
        "",
        "| plays kept / folded | kept | folded spellings |",
        "|---:|---|---|",
    ]
    def _total(m: dict) -> int:
        return m["kept"]["plays"] + sum(v["plays"] for v in m["folded"])

    for m in sorted(merges, key=_total, reverse=True)[:15]:
        folded = "; ".join(f"{v['artist']} — {v['track']} ({v['plays']})" for v in m["folded"])
        kept = m["kept"]["plays"]
        lines.append(f"| {kept} / {_total(m) - kept} | {m['kept']['artist']} — {m['kept']['track']} | {folded} |")
    distinct = stats.get("distinct_acts_kept_apart") or []
    if distinct:
        lines += ["", "## Different acts kept apart", ""]
        for pair in distinct:
            lines.append(f"- {' ≠ '.join(pair)} — {DISTINCT_ACTS[frozenset(pair)]}")
    if quarantined:
        lines += ["", "## Quarantined", "", "| artist | title | rule |", "|---|---|---|"]
        for q in quarantined[:25]:
            lines.append(f"| {q['artist']} | {q['track']} | {q['rule']} |")
    lines += ["", "Nothing was deleted. The source files were opened read-only; every merge and "
                  "every quarantine is recorded with its rule and evidence.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="djset-catalog-clean",
                                 description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--dry-run", action="store_true", help="print the counts, write nothing")
    args = ap.parse_args(argv)

    rows = load_rows(args.source)
    if not rows:
        print(f"no source rows under {args.source}", file=sys.stderr)
        return 2
    catalog, merges, quarantined, stats = build(rows)
    if args.dry_run:
        print(json.dumps(stats, indent=1))
        return 0
    write(catalog, merges, quarantined, stats, args.out)
    print(json.dumps(stats, indent=1))
    print(f"\nwritten to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
