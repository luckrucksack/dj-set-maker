"""Repair and purge the scrobble record.

The collection came from p2p sharing, so the tags are wrong in ways that are now permanent: the
audio is gone and the scrobble log is the only surviving copy. That changes what "clean it" can
mean. There is no re-derive path for a row we delete, so every deletion needs a receipt, and the
default for a real track with a bad tag is repair, not deletion.

The distinction this module enforces:

* **repair** — the row identifies real music and the damage is in the string (a distributor's promo
  baked into the artist field, a filename where a title should be, a doubled prefix, a misspelling,
  the same act spelled six ways). Strip the damage, keep the track.
* **purge** — the row cannot identify anything (no artist at all, a title that is pure junk). This
  is the only category that removes a row, and it writes a manifest naming the rule and the
  evidence so the deletion is auditable and reversible from the manifest alone.
* **spoken** — audiobooks, lectures and radio. Not junk and not music: its own bucket, because a
  mashup engine that treats Tolkien as a lead is broken, and deleting it would destroy something
  he might want back.
* **flag** — damage we can see but cannot confidently fix. Left alone, named, and put in front of
  him. A wrong repair that silently enters the catalogue is worse than a visible gap.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

#: Distributor promos that p2p rips baked into the artist tag. The track is real; the promo is not.
PROMO = re.compile(
    r"\s*(?:served up to you by|brought to you by|brought to you courtesy of|"
    r"courtesy of|via)\s+.*$",
    re.IGNORECASE,
)
PROMO_DOMAIN = re.compile(r"\s*(?:www\.)?[a-z0-9-]+\.(?:com|net|org|tv|co\.uk)\s*$", re.IGNORECASE)

#: ``1980s - Men At Work - I Come From A Land Down Under`` / ``panjabi mc - mundian to bach ke``
ERA_PREFIX = re.compile(r"^\s*(?:19|20)\d{0,2}['’]?s?\s*[-–—]\s*", re.IGNORECASE)
FILENAME = re.compile(r"\.(?:mp3|m4a|aiff?|wav|flac|ogg|wma|mpc|ape)$", re.IGNORECASE)
DISC_TRACK = re.compile(r"\bdisc\s*\d+\b.*\btrack\s*\d+\b", re.IGNORECASE)
MULTI_CREDIT = re.compile(r"^(?P<people>.+?)\s*\((?P<real>[^()]+)\)\s*$")

#: The right-hand side of "A - B" is a version qualifier, not a title. Splitting there turns
#: "Boogie - Original Radio Edit" into a track called "Original Radio Edit", which is a worse tag
#: than the one it replaced.
VERSION_TAIL = re.compile(
    r"^(?:original|radio|album|single|extended|club|instrumental|acoustic|live|demo|"
    r"remaster(?:ed)?|mono|stereo|edit|mix|version|dub|remix|feat\.?|ft\.?|with)\b",
    re.IGNORECASE,
)

#: Artist fields that are a promo domain and nothing else. Pilchard is a real mashup act whose rips
#: carried his site in the tag.
DOMAIN_ARTISTS = {"www.pilchard.tv": "Pilchard", "pilchard.tv": "Pilchard"}

NULL_ARTIST = {"(null)", "null", "none", "unknown", "", "unknown artist", "n/a", "na"}
GENERIC_TITLE = {
    "", "unknown", "untitled", "track", "audio track", "title", "no title", "test",
    "unknown title", "1", "2", "3", "track 1",
}

#: Spoken word, not music. Burroughs stays because his cut-ups are the plunderphonic end of the
#: collection, but his records are still spoken rather than sung.
SPOKEN_ARTISTS = {
    "j.r.r. tolkien", "jrr tolken", "j.r.r tolken", "tolkien", "j r r tolkien",
    "alan watts", "gary zukav", "npr", "negativland presents", "ken nordine",
}

#: Misspellings worth fixing with certainty, and only those. A wrong "fix" is worse than a typo.
MISSPELLINGS = {
    "dubussy": "Claude Debussy",
    "jrr tolken": "J.R.R. Tolkien",
    "j.r.r tolken": "J.R.R. Tolkien",
    "beatles": "The Beatles",
    "djjango": "Django Reinhardt",
    "django": "Django Reinhardt",
}

#: Acts whose whole output is other people's records put inside each other. A title crediting
#: someone else on one of these rows is not a mistag: it is the mashup telling you its sources.
MASHUP_ARTISTS = {
    "lobsterdust", "dj lobsterdust", "dj earworm", "party ben", "dj bc", "mc honky", "dj reno",
    "alex c", "pilchard", "negativland", "girl talk", "the hood internet", "e-603", "team9",
    "go home productions", "mark vidler", "soulwax", "2 many djs", "dj food", "kid koala",
    "a plus d", "aplusd", "dj topcat", "the evolution control committee", "wax audio",
    "the avalanches", "bruneaux", "cheekyboy", "dj magnet", "dj not-i", "lenlow", "loo and placido",
}

VS = re.compile(r"\s+vs\.?\s+", re.IGNORECASE)


def parse_vs(title: str) -> tuple[list[str], str] | None:
    """Split a "vs." credit into the two acts, and return the title with the credit removed.

    Two shapes, both real in his data: the pairing sits inside a parenthetical
    (``Train It Up (The Clash vs. Marvin Gaye)``) or the title leads with it
    (``Beastie Boys vs. Michael Zager Band - DiscoRumpChant``).
    """
    match = VS.search(title)
    if not match:
        return None
    open_paren = title.rfind("(", 0, match.start())
    close_paren = title.find(")", match.end())
    if open_paren != -1 and close_paren != -1:
        inner = title[open_paren + 1: close_paren]
        inner_match = VS.search(inner)
        if inner_match:
            parts = [p.strip(" -–—)") for p in VS.split(inner) if p.strip(" -–—)")]
            cleaned = title[:open_paren].rstrip(" -–—,").strip()
            if len(parts) >= 2:
                return parts, cleaned or title
    left = title[: match.start()].strip(" -–—")
    right = re.split(r"\s+-\s+", title[match.end():], 1)[0].strip(" -–—")
    right = re.sub(r"\s*\([^()]*\)\s*$", "", right).strip()
    if left and right and left.lower() != right.lower():
        return [left, right], title
    return None


def build_artist_set(rows: Iterable[dict[str, Any]]) -> set[str]:
    """Folded names of every act in the collection — the evidence that decides whether the head of
    a title is a credit or just a word with a dash after it."""
    return {_fold(str(row.get("artist") or "")) for row in rows if row.get("artist")}


#: A performer credit that is really a cover act's arranger, not the composer.
CREDIT_AS_ARTIST = re.compile(
    r"^(?:the\s+)?(?:london philharmonic|royal philharmonic|bbc symphony|"
    r"various artists|soundtrack|original soundtrack)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class Decision:
    action: str                      # keep | repair | purge | spoken | flag
    rule: str
    artist: str
    track: str
    evidence: dict[str, Any] = field(default_factory=dict)


def _similar(a: str, b: str, threshold: float = 0.88) -> bool:
    """Same act, different spelling: "missy elliot" / "missy elliott", "allstars" / "all stars"."""
    from difflib import SequenceMatcher

    if not a or not b:
        return False
    return SequenceMatcher(None, a, b).ratio() >= threshold


def _fold(name: str) -> str:
    """Case/punctuation-insensitive key for grouping one act's spellings."""
    text = name.lower()
    text = text.replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = re.sub(r"^the\s+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _clean_artist(artist: str) -> tuple[str, list[str]]:
    notes: list[str] = []
    original = artist
    if artist.strip().lower() in DOMAIN_ARTISTS:
        return DOMAIN_ARTISTS[artist.strip().lower()], ["replaced a promo domain with the artist"]
    artist = PROMO.sub("", artist).strip(" -–—|")
    if artist != original:
        notes.append("stripped distributor promo")
    original = artist
    artist = PROMO_DOMAIN.sub("", artist).strip(" -–—|")
    if artist != original:
        notes.append("stripped promo domain")
    artist = re.sub(r"\s*\(\s*\d+\s*\)\s*$", "", artist).strip()
    artist = artist.strip(" -–—|,")
    if artist in DOMAIN_ARTISTS:
        artist = DOMAIN_ARTISTS[artist]
        notes.append("replaced a promo domain with the artist it stands for")
    return artist, notes


def _clean_track(track: str) -> tuple[str, str | None, list[str]]:
    """Return (title, artist-from-filename or None, notes)."""
    notes: list[str] = []
    original = track
    track = FILENAME.sub("", track).strip()
    if track != original:
        notes.append("stripped file extension")
    if ERA_PREFIX.search(track):
        track = ERA_PREFIX.sub("", track).strip()
        notes.append("stripped era prefix")
    artist_from_title = None
    if " - " in track:
        head, tail = track.split(" - ", 1)
        # Only treat "A - B" as a credit when it is not a normal title with a dash in it.
        if (len(head) <= 40 and len(tail) >= 2 and not head.strip().isdigit()
                and not VERSION_TAIL.match(tail.strip())):
            artist_from_title = head.strip()
            track = tail.strip()
            notes.append("split 'artist - title' out of the title")
    return track, artist_from_title, notes


def classify(row: dict[str, Any], canonical: dict[str, str] | None = None,
             artists: set[str] | None = None) -> Decision:
    artist = str(row.get("artist") or "").strip()
    track = str(row.get("track") or "").strip()
    folded_artist = _fold(artist)

    if folded_artist in SPOKEN_ARTISTS or DISC_TRACK.search(track):
        return Decision("spoken", "spoken-word", artist, track)

    if artist.strip().lower() in NULL_ARTIST:
        if track and track.strip().lower() not in GENERIC_TITLE:
            return Decision("purge", "null-artist", artist, track,
                            {"reason": "no artist anywhere in the row"})
        return Decision("purge", "null-artist-and-title", artist, track,
                        {"reason": "nothing in the row identifies a track"})

    cleaned_artist, artist_notes = _clean_artist(artist)
    cleaned_track, from_title, track_notes = _clean_track(track)

    joined = f"{from_title} - {cleaned_track}" if from_title else cleaned_track
    parsed = parse_vs(joined)

    if parsed is not None:
        # "A vs. B": the pairing is the most valuable metadata in the collection, so it is kept in
        # a structured field rather than left to be re-parsed from a title later.
        vs_pair, title = parsed
        mashup = _fold(cleaned_artist) in MASHUP_ARTISTS
        return Decision("repair", "mashup-vs",
                        cleaned_artist if mashup else vs_pair[0],
                        title,
                        {"vs": vs_pair, "artist_field": artist, "was_track": track})

    if from_title and cleaned_artist and cleaned_artist.lower() not in NULL_ARTIST:
        head = _fold(from_title)
        if head == _fold(cleaned_artist) or _similar(head, _fold(cleaned_artist)):
            # "Air - Clouds Up" with artist already "Air": the artist is duplicated in the title.
            return Decision("repair", "duplicate-prefix", cleaned_artist, cleaned_track,
                            {"was_track": track})
        if artists is not None and head not in artists:
            # The head is not an act in this collection, so the dash is part of the title
            # ("Ahulili - Hawa", "Chapter03:AnExpandingUniverse - Track02"), not a credit.
            return Decision("keep", "clean", cleaned_artist, joined)
        if _fold(cleaned_artist) in MASHUP_ARTISTS:
            return Decision("repair", "mashup-credit", cleaned_artist, joined,
                            {"vs": [from_title, cleaned_artist], "artist_field": artist,
                             "was_track": track})
        # A real act's name in the title of someone else's row: a cover, a guest spot, or a
        # mashup by an act we do not recognise. His call, counted separately.
        return Decision("flag", "title-credits-another-act", cleaned_artist, joined,
                        {"artist_field": artist, "title_credit": from_title})

    if MULTI_CREDIT.match(cleaned_artist) and cleaned_artist.count("/") >= 3:
        match = MULTI_CREDIT.match(cleaned_artist)
        real = (match.group("real") if match else "").strip()
        if real:
            title = re.sub(r"\s*\([^()]*\)\s*$", "", cleaned_track).strip() or cleaned_track
            return Decision("repair", "multi-slash-credit", real, title,
                            {"was": artist, "credit_list": match.group("people").split("/")})

    if cleaned_track.lower() in GENERIC_TITLE and cleaned_artist.lower() in NULL_ARTIST:
        return Decision("purge", "generic-title-no-artist", artist, track,
                        {"reason": "generic title and no artist"})

    if artist_notes or track_notes:
        target_artist = cleaned_artist or (from_title or "")
        if from_title and (not cleaned_artist or cleaned_artist.lower() in NULL_ARTIST
                           or CREDIT_AS_ARTIST.match(cleaned_artist)):
            target_artist = from_title
        if not target_artist or cleaned_track.lower() in GENERIC_TITLE:
            return Decision("flag", "unrepairable-damage", artist, track,
                            {"notes": artist_notes + track_notes, "title": cleaned_track})
        return Decision("repair", "strip-damage", target_artist, cleaned_track,
                        {"was_artist": artist, "was_track": track,
                         "notes": artist_notes + track_notes})

    if folded_artist in MISSPELLINGS and MISSPELLINGS[folded_artist] != cleaned_artist:
        return Decision("repair", "misspelling", MISSPELLINGS[folded_artist], cleaned_track,
                        {"was": artist})

    if canonical is not None:
        target = canonical.get(folded_artist)
        if target and target != cleaned_artist:
            return Decision("repair", "artist-variant", target, cleaned_track, {"was": artist})

    if cleaned_track.lower() in GENERIC_TITLE:
        return Decision("flag", "generic-title", artist, track, {"title": cleaned_track})

    return Decision("keep", "clean", cleaned_artist, cleaned_track)


def build_canonical(rows: Iterable[dict[str, Any]]) -> dict[str, str]:
    """Pick one spelling per act: the one with the most plays, ties broken by the longer name.

    Grouping is by a folded key, so ``M.I.A.``/``M.I.A``/``mia`` collapse while ``Air`` and
    ``Air Supply`` do not. The winner is the spelling he actually used most, which is the least
    surprising choice to see in a report.
    """
    tally: dict[str, dict[str, int]] = {}
    for row in rows:
        artist = str(row.get("artist") or "").strip()
        if not artist or artist.lower() in NULL_ARTIST:
            continue
        cleaned, _ = _clean_artist(artist)
        if not cleaned:
            continue
        key = _fold(cleaned)
        tally.setdefault(key, {})
        tally[key][cleaned] = tally[key].get(cleaned, 0) + 1
    canonical: dict[str, str] = {}
    for key, spellings in tally.items():
        canonical[key] = sorted(spellings.items(), key=lambda kv: (-kv[1], -len(kv[0])))[0][0]
    return canonical


def read_rows(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


@dataclass(slots=True)
class CleanReport:
    rows: int = 0
    kept: int = 0
    repaired: int = 0
    purged: int = 0
    spoken: int = 0
    flagged: int = 0
    by_rule: dict[str, int] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)

    def bump(self, rule: str) -> None:
        self.by_rule[rule] = self.by_rule.get(rule, 0) + 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "rows": self.rows,
            "kept": self.kept,
            "repaired": self.repaired,
            "purged": self.purged,
            "spoken": self.spoken,
            "flagged": self.flagged,
            "by_rule": self.by_rule,
            "files": self.files,
        }


def clean(rows: Sequence[dict[str, Any]], out_dir: Path, *, purge: bool = True) -> CleanReport:
    """Classify, repair, and (optionally) purge. Writes the repaired log and the manifests.

    Nothing is overwritten in place. The repaired log, the purge manifest and the flag list are
    separate files, so the original record stays byte-identical and the whole pass is reversible
    by reading the manifests.
    """
    canonical = build_canonical(rows)
    artists = build_artist_set(rows)
    report = CleanReport(rows=len(rows))
    out_dir.mkdir(parents=True, exist_ok=True)

    kept_lines: list[str] = []
    purged_lines: list[str] = []
    flagged: list[dict[str, Any]] = []
    spoken: list[dict[str, Any]] = []

    for row in rows:
        decision = classify(row, canonical, artists)
        report.bump(f"{decision.action}:{decision.rule}")
        if decision.action == "purge":
            report.purged += 1
            if purge:
                purged_lines.append(json.dumps({
                    "rule": decision.rule,
                    "evidence": decision.evidence,
                    "row": row,
                }, ensure_ascii=False))
            continue
        if decision.action == "spoken":
            report.spoken += 1
            spoken.append({"artist": decision.artist, "track": decision.track,
                           "uts": row.get("uts"), "bucket": "spoken-word"})
            continue
        if decision.action == "flag":
            report.flagged += 1
            flagged.append({"artist": decision.artist, "track": decision.track,
                            "rule": decision.rule, "evidence": decision.evidence,
                            "row": row})
            continue

        changed = (decision.artist, decision.track) != (
            str(row.get("artist") or "").strip(), str(row.get("track") or "").strip()
        )
        if changed:
            report.repaired += 1
        else:
            report.kept += 1
        out = dict(row)
        out["artist"] = decision.artist
        out["track"] = decision.track
        if decision.evidence.get("vs"):
            out["vs"] = decision.evidence["vs"]
        if changed:
            out["repaired_from"] = {
                "artist": str(row.get("artist") or ""),
                "track": str(row.get("track") or ""),
                "rule": decision.rule,
            }
        kept_lines.append(json.dumps(out, ensure_ascii=False))

    repaired_path = out_dir / "scrobbles.repaired.ndjson"
    repaired_path.write_text("\n".join(kept_lines) + ("\n" if kept_lines else ""), encoding="utf-8")
    report.files["repaired"] = str(repaired_path)

    if purge:
        purge_path = out_dir / "purge-manifest.jsonl"
        purge_path.write_text(
            "\n".join(purged_lines) + ("\n" if purged_lines else ""), encoding="utf-8"
        )
        report.files["purge_manifest"] = str(purge_path)

    flag_path = out_dir / "needs-your-eye.json"
    flag_path.write_text(json.dumps(flagged, indent=2, ensure_ascii=False), encoding="utf-8")
    report.files["flagged"] = str(flag_path)

    spoken_path = out_dir / "spoken-word.json"
    spoken_path.write_text(json.dumps(spoken, indent=2, ensure_ascii=False), encoding="utf-8")
    report.files["spoken"] = str(spoken_path)
    return report


def report_markdown(report: CleanReport) -> str:
    lines = ["# Collection repair", "",
             f"{report.rows:,} scrobble rows in, {report.repaired:,} repaired, "
             f"{report.purged:,} purged, {report.spoken:,} moved to spoken word, "
             f"{report.flagged:,} left for your eye.", "",
             "| action: rule | rows |", "|---|---:|"]
    for key, n in sorted(report.by_rule.items(), key=lambda kv: -kv[1]):
        lines.append(f"| {key} | {n:,} |")
    lines.append("")
    return "\n".join(lines)
