"""Unit tests for djset.core.camelot — wheel distance and the compatibility vocabulary.

``wheel_distance('8B', '10A') == 2`` is the known-good case carried over from earlier in
the project; it anchors the sign and the circular wraparound at once.
"""

from __future__ import annotations

import pytest

from djset.core.camelot import (
    camelot_from_key,
    compatible_keys,
    energy_boost_partner,
    is_relative,
    key_from_camelot,
    transpose,
    wheel_distance,
    wheel_step,
)

ALL_CODES = [f"{n}{letter}" for n in range(1, 13) for letter in ("A", "B")]


def test_known_good_wheel_distance() -> None:
    assert wheel_distance("8B", "10A") == 2
    assert wheel_distance("8A", "8B") == 0
    assert wheel_distance("1A", "12A") == 1  # wraparound, not 11
    assert wheel_distance("1A", "7A") == 6  # opposite side, not 6.5 or 5


def test_wheel_distance_is_symmetric_with_zero_diagonal() -> None:
    """Property: d(a,b) == d(b,a), d(a,a) == 0, and 0 <= d <= 6."""
    for a in ALL_CODES:
        assert wheel_distance(a, a) == 0
        for b in ALL_CODES:
            d = wheel_distance(a, b)
            assert d == wheel_distance(b, a)
            assert 0 <= d <= 6


def test_conversions_round_trip_all_24_keys() -> None:
    for code in ALL_CODES:
        pitch_class, mode = key_from_camelot(code)
        assert camelot_from_key(pitch_class, mode) == code


def test_camelot_from_key_matches_the_originals_mapping() -> None:
    # Anchors taken from djset/camelot.py's own tests: C major is 8B, A minor is 8A.
    assert camelot_from_key(0, "major") == "8B"
    assert camelot_from_key(9, "minor") == "8A"


def test_is_relative() -> None:
    assert is_relative("8A", "8B") is True
    assert is_relative("8B", "8A") is True
    assert is_relative("8A", "9B") is False
    assert is_relative("8A", "8A") is False


def test_energy_boost_is_exactly_one_semitone_up() -> None:
    """The definition, proved rather than asserted: +7 numbers == +1 semitone, all 24 keys."""
    assert energy_boost_partner("8A") == "3A"
    assert energy_boost_partner("8B") == "3B"
    for code in ALL_CODES:
        assert energy_boost_partner(code) == transpose(code, 1)


def test_energy_boost_preserves_mode() -> None:
    for code in ALL_CODES:
        assert energy_boost_partner(code)[-1] == code[-1]


def test_compatible_keys_order_and_content() -> None:
    # same, relative, fifth up, fifth down, semitone-up boost
    assert compatible_keys("8A") == ["8A", "8B", "9A", "7A", "3A"]


def test_compatible_keys_without_boost_is_symmetric() -> None:
    """Property: mixing A with B is mixing B with A, once the directed boost is removed.

    The energy boost is *not* symmetric — +1 semitone up from 8A is 3A, but +1 up from 3A
    is 10A — so it is excluded here and asserted separately below.
    """
    for a in ALL_CODES:
        for b in ALL_CODES:
            assert (b in compatible_keys(a, include_energy_boost=False)) == (
                a in compatible_keys(b, include_energy_boost=False)
            )


def test_energy_boost_is_directed() -> None:
    assert "3A" in compatible_keys("8A")
    assert "8A" not in compatible_keys("3A")


def test_compatible_keys_are_unique_and_valid() -> None:
    for code in ALL_CODES:
        keys = compatible_keys(code)
        assert len(keys) == len(set(keys))
        assert set(keys) <= set(ALL_CODES)
        assert keys[0] == code


@pytest.mark.parametrize("bad", ["", "8", "8C", "13A", "0A", "AA", "8AB"])
def test_invalid_codes_are_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        compatible_keys(bad)


def test_non_string_codes_are_rejected() -> None:
    with pytest.raises(ValueError):
        wheel_distance(None, "8A")  # type: ignore[arg-type]
