"""Camelot-wheel arithmetic: key parsing, distance, and what mixes with what.

Conversions are **re-exported, not rewritten**. The originals live in ``djset/camelot.py``
(``wheel_distance``, ``key_from_camelot``, ``camelot``, ``transpose``, ``wheel_step``) and
this module is their future home: architecture-plan step 1b moves that file in here. Two
copies of the wheel would drift, and the wheel is the one place in this codebase where an
off-by-one is a *wrong key* rather than a wrong number — the kind of bug that sounds bad
and reads fine.

What is new here is the compatibility vocabulary, which did not exist anywhere before:
``is_relative``, ``compatible_keys``, ``energy_boost_partner``.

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
but fixing it is an edit to an existing module and belongs in a later step, not in this
additive one. Recorded here so the next reader does not "reconcile" them by guessing.
"""

from __future__ import annotations

from djset.camelot import camelot as _camelot_from_key
from djset.camelot import key_from_camelot, transpose, wheel_distance, wheel_step

__all__ = [
    "wheel_distance",
    "key_from_camelot",
    "camelot_from_key",
    "transpose",
    "wheel_step",
    "is_relative",
    "energy_boost_partner",
    "compatible_keys",
]

# Semitone distance is 7 per wheel number, so +7 numbers == +1 semitone.
_ENERGY_BOOST_STEPS = 7


def camelot_from_key(pitch_class: int, mode: str) -> str:
    """``(pitch_class, mode)`` -> Camelot code. Wraps ``djset.camelot.camelot``.

    Named for its direction here so a reader never has to check which way round
    ``camelot()`` and ``key_from_camelot()`` go.
    """
    return _camelot_from_key(pitch_class, mode)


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
