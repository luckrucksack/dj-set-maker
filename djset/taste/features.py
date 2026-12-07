"""The measured features of a pairing, read from the store rather than guessed.

Every feature here is either measured from audio or computed by arithmetic from measured
values. Nothing is inferred from a genre tag we do not have. That restraint is deliberate:
a feature invented from a plausible-sounding assumption cannot be falsified, and this module
exists specifically to falsify assumptions.

Features the ranker currently *believes* but which we cannot yet measure — genre distance,
era gap, cover-on-cover, separation bleed — are listed in :data:`UNMEASURED` so the report
can say what it is blind to instead of quietly scoring zero for them.
"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass
from typing import Any

__all__ = ["PairFeatures", "extract", "FEATURES", "UNMEASURED"]

#: Human-readable meaning and direction of each numeric feature. Direction is a *hypothesis*
#: to be tested, not a fact: the validator decides whether a feature predicts at all and in
#: which direction, and the report prints what it found rather than what we assumed.
FEATURES: dict[str, str] = {
    "bpm_cents": "cents between the two tracks' tempi, folded to the nearest octave",
    "ratio_error_cents": "distance from the nearest musical ratio (2:1, 3:2, 4:3, 7:4...)",
    "is_musical_ratio": "1 when the pairing sits on a musical ratio within tolerance",
    "wheel_distance": "Camelot wheel steps between the two keys",
    "same_key": "1 when both tracks report the identical Camelot code",
    "master_bpm": "tempo the pairing would be locked to",
    "duration_s": "length of the shorter side, seconds",
}

#: Ranker inputs with no measurement behind them yet. Printed by the report so a reader can
#: see exactly how much of the current ranking is unvalidated intuition.
UNMEASURED: tuple[str, ...] = (
    "genre_distance",
    "era_gap",
    "cover_on_cover",
    "separation_bleed",
    "vocal_density_mismatch",
)


@dataclass(frozen=True, slots=True)
class PairFeatures:
    lead: str
    bed: str
    bpm_cents: float
    ratio_error_cents: float
    is_musical_ratio: int
    wheel_distance: int
    same_key: int
    master_bpm: float
    duration_s: float

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def numbers(self) -> dict[str, float]:
        """Just the testable features, as floats."""
        return {k: float(v) for k, v in self.as_dict().items()
                if k not in ("lead", "bed")}


def _attr(conn: sqlite3.Connection, track_id: str, name: str) -> Any:
    """Read one resolved attribute, tolerating both scalar and object value shapes."""
    from djset.store.queries import get_attributes

    attrs = get_attributes(conn, track_id)
    attr = attrs.get(name)
    if attr is None:
        return None
    value = attr.value
    if isinstance(value, dict):
        return value.get("value", value)
    return value


def _camelot(conn: sqlite3.Connection, track_id: str) -> str | None:
    """The Camelot code, preferring the analyser's own `camelot` attribute.

    `key` is `{tonic_pc, mode, name}` and carries no wheel position; the code lives in its own
    attribute. Deriving it from `key` is the fallback, not the primary path, because the
    analyser has already made that decision and re-deriving it here is how two callers start
    disagreeing about a track's key.
    """
    direct = _attr(conn, track_id, "camelot")
    if isinstance(direct, str) and len(direct) >= 2:
        return direct

    value = _attr(conn, track_id, "key")
    if isinstance(value, dict):
        code = value.get("camelot") or value.get("code")
        if code:
            return str(code)
        tonic, mode = value.get("tonic_pc"), value.get("mode")
        if tonic is not None and mode in ("major", "minor"):
            from djset.core.camelot import camelot_from_key

            return camelot_from_key(int(tonic), str(mode))
    if isinstance(value, str) and len(value) >= 2:
        return value
    return None


def _bpm(conn: sqlite3.Connection, track_id: str) -> float | None:
    value = _attr(conn, track_id, "bpm")
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _duration(conn: sqlite3.Connection, track_id: str) -> float | None:
    """Length in seconds, from the attribute the analyser wrote, else from the recording."""
    value = _attr(conn, track_id, "duration_s")
    try:
        if value is not None:
            return float(value)
    except (TypeError, ValueError):
        pass

    from djset.store.queries import get_track

    track = get_track(conn, track_id)
    return track.duration_s if track else None


def _fold_cents(a: float, b: float) -> float:
    """Cents between two tempi, folded so 2:1 reads as 0 rather than an octave."""
    import math

    if a <= 0 or b <= 0:
        raise ValueError(f"tempi must be positive, got {a}, {b}")
    cents = abs(1200.0 * math.log2(a / b))
    while cents > 600.0:
        cents = abs(cents - 1200.0)
    return cents


def extract(conn: sqlite3.Connection, lead: str, bed: str, *, master_bpm: float | None = None) -> PairFeatures:
    """Compute the feature vector for one pairing.

    ``lead`` and ``bed`` are recording ids. Missing attributes are a hard error for tempo
    and key, because a pairing scored on absent data is a pairing scored on nothing.
    """
    from djset.camelot import wheel_distance
    from djset.core.ratio import search as ratio_search

    bpm_a, bpm_b = _bpm(conn, lead), _bpm(conn, bed)
    if bpm_a is None or bpm_b is None:
        missing = [t for t, v in ((lead, bpm_a), (bed, bpm_b)) if v is None]
        raise ValueError(f"no bpm for {missing}; analyse these tracks before scoring a pairing")

    key_a, key_b = _camelot(conn, lead), _camelot(conn, bed)
    if key_a is None or key_b is None:
        missing = [t for t, v in ((lead, key_a), (bed, key_b)) if v is None]
        raise ValueError(f"no key for {missing}; analyse these tracks before scoring a pairing")

    bpm_cents = _fold_cents(bpm_a, bpm_b)
    ratio = ratio_search(bpm_a, bpm_b)

    wheel = wheel_distance(key_a, key_b)
    durations = [d for d in (_duration(conn, lead), _duration(conn, bed)) if d]

    return PairFeatures(
        lead=lead,
        bed=bed,
        bpm_cents=round(bpm_cents, 3),
        ratio_error_cents=round(float(ratio.best.abs_error_cents), 3),
        is_musical_ratio=int(ratio.is_musical),
        wheel_distance=int(wheel),
        same_key=int(key_a == key_b),
        master_bpm=round(float(master_bpm if master_bpm is not None else max(bpm_a, bpm_b)), 3),
        duration_s=round(min(durations), 3) if durations else 0.0,
    )
