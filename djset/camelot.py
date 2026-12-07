"""Camelot wheel conversions and key transposition arithmetic.

One wheel step is a perfect fifth, so wheel_step(code, n) == transpose(code, (7*n) % 12);
the +7 position lift is +1 semitone.
"""

from __future__ import annotations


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
