"""iTunes Search: a keyless source of 30-second previews, and the judgement to trust one.

The API needs no key and no token, which is the whole reason it is here: the acquisition list can
become audio today, without waiting for anybody's application to be approved.

The hard part is not the request, it is **deciding**. Last.fm's artist strings are what a 2008
scrobbler made of a filename — ``Andres Segovia and John Williams``, ``Dubussy``, and a track title
of ``DJango - The Modern Jazz Quart`` that has the artist pasted into it. A search will happily
return something for all of those, and the something is often a cover by a string quartet, a karaoke
version, or a completely different song. **A wrong cover that gets into the library is worse than a
gap**, so nothing is accepted on the strength of being the top hit:

* artist and title are both scored, and both have to clear their own bar;
* a title that matches while the artist does not is *named* as a likely cover and left ambiguous;
* two candidates that score within a hair of each other are ambiguous, not a coin toss;
* below the floor it is simply not found, and the row stays on the acquisition list.

Every score is a dial in :data:`ACCEPT`, and the evidence travels with the file so a bad match can
be audited later instead of being re-guessed.
"""

from __future__ import annotations

import re
import unicodedata
import urllib.parse
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .net import PoliteHTTP

__all__ = [
    "ACCEPT",
    "Candidate",
    "Decision",
    "decide",
    "fold",
    "queries",
    "search",
    "SEARCH_URL",
]

SEARCH_URL = "https://itunes.apple.com/search"

#: Thresholds, not adjectives. ``artist`` is deliberately the strict one: the failure mode that
#: matters is a cover by a different act, and that shows up as a title match with a stranger's name.
ACCEPT = {
    "artist": 0.75,
    "track": 0.75,
    "combined": 0.80,
    "ambiguous_gap": 0.05,   # two candidates this close are a coin toss
    "cover_track": 0.90,     # a near-perfect title with a stranger's name is a cover
    "floor": 0.55,           # below this there is nothing worth calling a match
}

_STOPWORDS = frozenset({"the", "a", "an", "and", "of", "feat", "ft", "with", "vs"})
_NON_WORD = re.compile(r"[^a-z0-9]+")
_ARTIST_SPLIT = re.compile(r"\s+-\s+|\s+feat\.?\s+|\s+ft\.?\s+", re.IGNORECASE)
_BRACKETED = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")
#: A credit that names a guest: the act is what comes before it.
_CREDIT_SPLIT = re.compile(
    r"\s*(?:&|/|,|\+)\s*|\s+(?:feat\.?|ft\.?|featuring|with)\s+|\s+vs\.?\s+", re.IGNORECASE
)


def fold(text: str) -> str:
    """Case, accents, ampersands and punctuation — the differences that are not differences.

    ``Andrés Segovia & John Williams`` and ``Andres Segovia and John Williams`` fold to the same
    string; ``Space: 1999`` and ``Space 1999`` do too.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    lowered = stripped.lower().replace("&", " and ")
    return " ".join(_NON_WORD.sub(" ", lowered).split())


def _tokens(text: str) -> set[str]:
    return {word for word in fold(text).split() if word not in _STOPWORDS}


def _similarity(left: str, right: str) -> float:
    """Symmetric Dice on the token sets. Decoration is stripped, containment is not rewarded.

    Containment was tried and removed: it scored ``Django`` against ``Django's Tiger`` at 0.97,
    which is how a wrong song gets into a library. Dice punishes the extra words, and the extra
    words are exactly the evidence that it is a different track. Bracketed decoration — ``(End
    Titles)``, ``[Demo 2]``, ``(Vegyn Version)`` — is removed first, because that is packaging
    rather than content.
    """
    left_tokens, right_tokens = _tokens(_undecorate(left)), _tokens(_undecorate(right))
    if not left_tokens or not right_tokens:
        return 0.0
    shared = len(left_tokens & right_tokens)
    return 2 * shared / (len(left_tokens) + len(right_tokens))


def _undecorate(text: str) -> str:
    """Drop bracketed tails: ``Space: 1999 (End Titles)`` → ``Space: 1999``."""
    return _BRACKETED.sub(" ", text)


def _decoration(text: str) -> int:
    """How much of a title is bracketed packaging. The plainer reading wins a tie."""
    return len(text) - len(_undecorate(text))


def _primary_act(artist: str) -> str:
    """The act a credit starts with, folded.

    ``Sounds from the Ground & Taz`` and ``Sounds From The Ground / Taz Alexander`` are one band
    and a featured vocalist, spelled two ways. A DJ reading a sleeve says so instantly; a string
    comparison does not, and that gap is what turns one recording into two "rivals". The split is
    on guest-credit punctuation only — never on "and", because "Florence and the Machine" is one
    act and "Simon and Garfunkel" is not two.
    """
    head = _CREDIT_SPLIT.split(artist, maxsplit=1)[0]
    return fold(head) or fold(artist)


# A rule that was measured and rejected, kept here so nobody adds it twice.
#
# The tempting rule: when several listings are the same recording, prefer the original album over a
# compilation, or prefer the plainest packaging (no "(Remastered)", no "(feat. …)").
#
# It was implemented and replayed against the 203 accepted decisions on disk. Re-choosing among
# same-recording listings changed which file 61 of them would download, and many of the new picks
# were worse than what the score already chose: "I Fought the Law" → *Live At Shea Stadium*,
# "Baby" → *Mutantes Live*, "Can I Kick It?" → *Kiss Downloads: Urban Digital Selection*. Two
# reasons, both fatal. "Same act, same title" is not "same recording" — a live take passes it. And
# a plain album name is not a proxy for the original master: iTunes reports the recording's release
# date for a later greatest-hits set (measured: all four listings of one disputed track said
# 2004-10-05, the 2015 compilation included) and trackCount separates nothing (9, 9, 9, 10). The
# score already prefers the undecorated *title*, which is the part that names the audio; the album
# name stays in the sidecar so a human can overrule without a rule guessing for them.


def _title_similarity(query: str, candidate: str) -> float:
    """The best reading of a title that may have the artist pasted into it.

    ``DJango - The Modern Jazz Quart`` is a title, a dash and an artist. Comparing the whole string
    against the candidate's title scores it as noise; comparing the leading segment finds it.
    """
    readings = [query]
    head = query.split(" - ")[0]
    if head and head != query:
        readings.append(head)
    best = 0.0
    for reading in readings:
        best = max(best, _similarity(reading, candidate))
        best = max(best, _similarity(reading, candidate.split(" - ")[0]))
    return best


@dataclass(frozen=True, slots=True)
class Candidate:
    """One search result, reduced to what a decision needs."""

    track_id: int
    artist: str
    track: str
    album: str
    preview_url: str
    preview_seconds: float
    genre: str
    artist_score: float = 0.0
    track_score: float = 0.0

    @property
    def score(self) -> float:
        # Both halves matter, but the artist is the guard against a cover, so it is not averaged
        # away: a title-only match can never score above 0.5.
        return 0.5 * self.artist_score + 0.5 * self.track_score

    def evidence(self) -> dict[str, Any]:
        return {
            "itunes_track_id": self.track_id,
            "itunes_artist": self.artist,
            "itunes_track": self.track,
            "itunes_album": self.album,
            "genre": self.genre,
            "preview_seconds": self.preview_seconds,
            "artist_score": round(self.artist_score, 4),
            "track_score": round(self.track_score, 4),
            "score": round(self.score, 4),
        }


@dataclass(frozen=True, slots=True)
class Decision:
    """What to do with one acquisition row. ``state`` is accepted / ambiguous / not_found."""

    state: str
    reason: str
    chosen: Candidate | None = None
    runners_up: tuple[Candidate, ...] = ()

    @property
    def accepted(self) -> bool:
        return self.state == "accepted"


def _compact(text: str) -> str:
    """All the letters and digits, no spaces: ``Long Beach Dub All Stars`` → ``longbeachduballstars``.

    Built from the folded string in order, not from the token *set*, which has no order.
    """
    return re.sub(r"[^a-z0-9]+", "", fold(text))


def _artist_similarity(left: str, right: str) -> float:
    """Artist names get one more rule than titles: spacing and joining words are not identity.

    ``Long Beach Dub All Stars`` and ``Long Beach Dub Allstars`` are one band, and so are
    ``Joe Strummer`` and ``Joe Strummer & Joe Strummer & The Mescaleros`` (a scrobble artefact).
    Dice alone scores the first pair 0.67 and refuses a correct match; the compacted strings are
    identical. Containment on the compacted form covers the doubled-name case.
    """
    a, b = _compact(left), _compact(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) >= 0.6 * len(long_) and short in long_:
        return 0.9
    return _similarity(left, right)


def _candidate(raw: Mapping[str, Any], artist: str, track: str) -> Candidate | None:
    preview = str(raw.get("previewUrl") or "").strip()
    if not preview:
        return None  # a hit with no preview is not a source of audio
    track_name = str(raw.get("trackName") or "")
    artist_name = str(raw.get("artistName") or "")
    return Candidate(
        track_id=int(raw.get("trackId") or 0),
        artist=artist_name,
        track=track_name,
        album=str(raw.get("collectionName") or ""),
        preview_url=preview,
        preview_seconds=float(raw.get("trackTimeMillis") or 0) / 1000.0,
        genre=str(raw.get("primaryGenreName") or ""),
        artist_score=_artist_similarity(artist, artist_name),
        track_score=_title_similarity(track, track_name),
    )


def _same_recording(left: Candidate, right: Candidate) -> bool:
    """Same act, same title once packaging is removed — one recording listed twice.

    Identity, not resemblance: the act is compared after guest credits are stripped, so two
    spellings of one credit ("X & Taz", "X / Taz Alexander") are one recording, while two
    different acts on the same title stay rivals.
    """
    same_act = _primary_act(left.artist) == _primary_act(right.artist) or (
        _artist_similarity(left.artist, right.artist) >= 0.9
    )
    return same_act and fold(_undecorate(left.track)) == fold(_undecorate(right.track))


def _exact(candidate: Candidate, artist: str, track: str) -> tuple[bool, bool]:
    """(title is exactly the query after folding, artist is exactly the query after folding)."""
    return (fold(candidate.track) == fold(track), fold(candidate.artist) == fold(artist))


def decide(artist: str, track: str, raws: Iterable[dict[str, Any]]) -> Decision:
    """Accept, name an ambiguity, or leave the row alone. Never "best of a bad lot"."""
    rows = list(raws)
    candidates = [c for c in (_candidate(raw, artist, track) for raw in rows) if c is not None]
    # An exact artist and title outranks a decorated near-match: "Ce Matin-Là" on Moon Safari
    # beats "Ce matin-là (From …) [Demo 2]" and "(Vegyn Version)" every time, and the scores alone
    # cannot always say so.
    candidates.sort(
        key=lambda c: (_exact(c, artist, track), c.score, -_decoration(c.track)), reverse=True
    )
    if not candidates:
        if rows:
            return Decision("no_preview", f"{len(rows)} result(s), none with a preview")
        return Decision("not_found", "no results")

    top = candidates[0]
    runners = tuple(candidates[1:4])
    # Which listing of one recording to keep is *not* decided here, and that is deliberate: see
    # ``_plainness`` for the rule that was measured and rejected.

    if _exact(top, artist, track) == (True, True) and top.score >= ACCEPT["combined"]:
        return Decision(
            "accepted",
            f"{top.artist!r} — {top.track!r} (exact artist and title)",
            chosen=top,
            runners_up=runners,
        )
    if top.artist_score < ACCEPT["artist"] and top.track_score >= ACCEPT["cover_track"]:
        return Decision(
            "ambiguous",
            f"the title matches but the artist is {top.artist!r} "
            f"({top.artist_score:.2f}) — likely a cover",
            chosen=top,
            runners_up=runners,
        )
    if (
        top.artist_score >= ACCEPT["artist"]
        and top.track_score >= ACCEPT["track"]
        and top.score >= ACCEPT["combined"]
    ):
        # iTunes returns the same recording once per album and once per compilation. Those are
        # not rivals: same artist, same title after folding means the same music, and picking one
        # is not a guess. A rival is a different act or a different song scoring just as well.
        rival = next(
            (
                c
                for c in runners
                if c.track_id != top.track_id
                and c.score >= ACCEPT["combined"]
                and abs(c.score - top.score) < ACCEPT["ambiguous_gap"]
                and not _same_recording(c, top)
            ),
            None,
        )
        if rival is not None:
            return Decision(
                "ambiguous",
                f"two candidates within {ACCEPT['ambiguous_gap']}: {top.artist!r} vs "
                f"{rival.artist!r}",
                chosen=top,
                runners_up=runners,
            )
        return Decision(
            "accepted",
            f"{top.artist!r} — {top.track!r} ({top.score:.2f})",
            chosen=top,
            runners_up=runners,
        )
    if top.score >= ACCEPT["floor"]:
        return Decision(
            "ambiguous",
            f"best candidate only {top.score:.2f} ({top.artist!r} — {top.track!r})",
            chosen=top,
            runners_up=runners,
        )
    return Decision(
        "not_found",
        f"nothing above {ACCEPT['floor']} (best {top.score:.2f}: {top.artist!r} — {top.track!r})",
    )


def queries(artist: str, track: str) -> list[tuple[str, str]]:
    """Up to two (artist, title) readings worth asking about. Polite: never more than two.

    The second drops a dash-suffixed tail from the title, which is where Last.fm put the artist.
    """
    readings: list[tuple[str, str]] = [(artist, track)]
    head = track.split(" - ")[0].strip()
    if head and head != track.strip():
        readings.append((artist, head))
    split = _ARTIST_SPLIT.split(artist)[0].strip()
    if split and split != artist.strip():
        readings.append((split, head or track))
    seen: set[tuple[str, str]] = set()
    unique: list[tuple[str, str]] = []
    for reading in readings:
        if reading not in seen and reading[0].strip() and reading[1].strip():
            seen.add(reading)
            unique.append(reading)
    return unique[:2]


_TERM_JUNK = re.compile(r"[^a-z0-9 '&]+")


def term(artist: str, track: str) -> str:
    """The words to ask with: accents gone, asterisks and other scrobbler debris gone.

    ``BG  *********space 1999*******`` returns nothing; ``BG space 1999`` finds the end titles.
    The matcher still compares against the raw strings — this only decides what to ask for.
    """
    decomposed = unicodedata.normalize("NFKD", f"{artist} {track}")
    plain = "".join(char for char in decomposed if not unicodedata.combining(char)).lower()
    return " ".join(_TERM_JUNK.sub(" ", plain).split())


def search_url(artist: str, track: str, *, limit: int = 8, country: str = "US") -> str:
    params = {
        "term": term(artist, track),
        "entity": "song",
        "limit": str(limit),
        "country": country,
    }
    return SEARCH_URL + "?" + urllib.parse.urlencode(params)


def search(
    http: PoliteHTTP, artist: str, track: str, *, limit: int = 8, country: str = "US"
) -> list[dict[str, Any]]:
    """Raw results for one reading. Cached and rate-limited by the shared client."""
    payload = http.get_json(search_url(artist, track, limit=limit, country=country), ttl_days=90)
    if not isinstance(payload, dict):
        return []
    results = payload.get("results")
    return [row for row in results if isinstance(row, dict)] if isinstance(results, list) else []
