"""Camelot-wheel arithmetic: key parsing, distance, transposition, and what mixes with what.

One wheel step is a perfect fifth, so ``wheel_step(code, n) == transpose(code, (7*n) % 12)``;
the +7 position lift is +1 semitone.

This module **owns** the wheel. Until 2026-12-09 it re-exported the conversions from
``djset/camelot.py``, which made ``core/`` — the bottom of the dependency order — import a
module above it. The implementation moved here, and ``djset/camelot.py`` is now a re-export
shim for the call sites that predate the move; ``tests/unit/test_architecture.py`` fails if
``core/`` imports anything from outside ``core/`` again.

The compatibility vocabulary (``is_relative``, ``compatible_keys``, ``energy_boost_partner``)
is new here and did not exist anywhere before.

The wheel, stated once
----------------------
Twelve numbers on each of two rings. ``B`` is major, ``A`` is minor. One step of the
number is a perfect fifth (+7 semitones). The same number on the other ring is the
relative major/minor (same notes, different tonic).

Two conventions that share one name
-----------------------------------
"Energy boost" means **+7 numbers, same letter**: 8A -> 3A. Seven wheel steps is
7 * 7 = 49 semitones, and 49 mod 12 = 1, so it is exactly one semitone up — the
documented Mixed In Key move (A minor to B-flat minor), an aggressive lift used at peak
time. :func:`energy_boost_partner` implements that definition.

``djset/mix/transition.py:harmonic_relation`` labels a *different* move "energy_boost":
the far side of the wheel (numbers summing to 12, distance 6), which is a tritone away,
not a semitone. Two names for one concept in one codebase is a defect, not a nuance —
but fixing it is an edit to an existing module and belongs in a later step. Recorded here
so the next reader does not "reconcile" them by guessing.
"""

from __future__ import annotations

__all__ = [
    "camelot",
    "key_from_camelot",
    "camelot_from_key",
    "wheel_distance",
    "transpose",
    "wheel_step",
    "is_relative",
    "energy_boost_partner",
    "compatible_keys",
]

# Semitone distance is 7 per wheel number, so +7 numbers == +1 semitone.
_ENERGY_BOOST_STEPS = 7


def _n_b(pitch_class: int) -> int:
    return ((7 * pitch_class + 8) % 12) or 12


def _n_a(pitch_class: int) -> int:
    return _n_b((pitch_class + 3) % 12)


def _parse_camelot(code: str) -> tuple[int, str]:
    if not isinstance(code, str):
        raise ValueError(f"Invalid Camelot code: {code!r}")
    normalized = code.strip().upper()
    if len(normalized) < 2 or normalized[-1] not in ("A", "B"):
        raise ValueError(f"Invalid Camelot code: {code!r}")
    num_str = normalized[:-1]
    if not num_str.isdigit():
        raise ValueError(f"Invalid Camelot code: {code!r}")
    num = int(num_str)
    if not 1 <= num <= 12:
        raise ValueError(f"Invalid Camelot code: {code!r}")
    return num, normalized[-1]


def camelot(pitch_class: int, mode: str) -> str:
    """Convert (pitch_class, mode) with pitch_class in 0..11 and mode in {'major', 'minor'} to Camelot code."""
    if isinstance(pitch_class, bool) or not isinstance(pitch_class, int) or not 0 <= pitch_class <= 11:
        raise ValueError(f"pitch_class must be an int in 0..11, got {pitch_class!r}")
    if mode == "major":
        return f"{_n_b(pitch_class)}B"
    if mode == "minor":
        return f"{_n_a(pitch_class)}A"
    raise ValueError(f"mode must be 'major' or 'minor', got {mode!r}")


def key_from_camelot(code: str) -> tuple[int, str]:
    """Convert a Camelot code (e.g. '8A') back to (pitch_class, mode)."""
    num, letter = _parse_camelot(code)
    if letter == "B":
        return (7 * num + 4) % 12, "major"
    return (7 * num + 1) % 12, "minor"


def wheel_distance(a: str, b: str) -> int:
    """Return minimum circular wheel number distance (0..6), ignoring letter."""
    num_a, _ = _parse_camelot(a)
    num_b, _ = _parse_camelot(b)
    diff = abs(num_a - num_b) % 12
    return min(diff, 12 - diff)


def transpose(code: str, semitones: int) -> str:
    """Transpose a Camelot key by pitch semitones, preserving mode."""
    pc, mode = key_from_camelot(code)
    return camelot((pc + semitones) % 12, mode)


def wheel_step(code: str, positions: int) -> str:
    """Step around the Camelot wheel by wheel positions (fifths), preserving letter."""
    num, letter = _parse_camelot(code)
    new_num = ((num - 1 + positions) % 12) + 1
    return f"{new_num}{letter}"


def camelot_from_key(pitch_class: int, mode: str) -> str:
    """``(pitch_class, mode)`` -> Camelot code. Named for its direction.

    Named this way so a reader never has to check which way round ``camelot()`` and
    ``key_from_camelot()`` go.
    """
    return camelot(pitch_class, mode)


def is_relative(a: str, b: str) -> bool:
    """True when two codes are the same number on opposite rings: ``8A`` and ``8B``.

    A minor and C major share every note; only the tonic moves, so the chords stack the
    same way and a blend is safe. Distances on the wheel are 0 here, which is why
    ``wheel_distance`` alone cannot answer this question.
    """
    num_a, letter_a = _split(a)
    num_b, letter_b = _split(b)
    return num_a == num_b and letter_a != letter_b


def energy_boost_partner(code: str) -> str:
    """The +7-number partner: exactly one semitone up, same mode. ``8A`` -> ``3A``."""
    return wheel_step(code, _ENERGY_BOOST_STEPS)


def compatible_keys(code: str, *, include_energy_boost: bool = True) -> list[str]:
    """Every code that mixes cleanly with ``code``, best first, ``code`` itself first.

    Order, and why: same key (0), relative major/minor (1), a fifth up (2), a fifth down
    (3), the semitone-up energy boost (4). Each entry is a *different* kind of move, so
    the order is the practical order of risk, not a ranking of taste.

    Returns Camelot codes only — no scores, no labels. A caller that needs the reason
    has :func:`is_relative` and :func:`wheel_distance` to state it with, and a caller that
    needs the reason in words belongs in the transition layer, not here.
    """
    num, letter = _split(code)
    out: list[str] = [f"{num}{letter}"]
    out.append(f"{num}{'B' if letter == 'A' else 'A'}")
    out.append(wheel_step(code, 1))
    out.append(wheel_step(code, -1))
    if include_energy_boost:
        out.append(energy_boost_partner(code))

    seen: set[str] = set()
    unique: list[str] = []
    for candidate in out:
        if candidate not in seen:
            seen.add(candidate)
            unique.append(candidate)
    return unique


def _split(code: str) -> tuple[int, str]:
    """Validate a code and return (number, letter). Raises ``ValueError`` on nonsense."""
    key_from_camelot(code)  # validation only; the pitch class is not what we need here
    normalized = code.strip().upper()
    return int(normalized[:-1]), normalized[-1]
