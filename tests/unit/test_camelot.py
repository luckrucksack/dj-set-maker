from __future__ import annotations

import pytest

from djset.camelot import (
    camelot,
    key_from_camelot,
    transpose,
    wheel_distance,
    wheel_step,
)


def test_camelot_major() -> None:
    """Test 3: Camelot major key mappings."""
    assert camelot(0, "major") == "8B"
    assert camelot(7, "major") == "9B"
    assert camelot(11, "major") == "1B"


def test_camelot_minor() -> None:
    """Test 4: Camelot minor key mappings."""
    assert camelot(9, "minor") == "8A"
    assert camelot(4, "minor") == "9A"
    assert camelot(1, "minor") == "12A"


def test_camelot_roundtrip() -> None:
    """Test 5: key_from_camelot(camelot(pc, m)) round-trips all 24 keys."""
    for pc in range(12):
        for mode in ("major", "minor"):
            code = camelot(pc, mode)
            assert key_from_camelot(code) == (pc, mode)


def test_camelot_two_units() -> None:
    """Test 6: wheel_step and transpose units match across all 24 codes and 12 steps."""
    assert wheel_step("8A", 7) == "3A"
    assert wheel_step("8A", 2) == "10A"
    assert transpose("8A", 7) == "9A"

    for pc in range(12):
        for mode in ("major", "minor"):
            code = camelot(pc, mode)
            for n in range(12):
                assert wheel_step(code, n) == transpose(code, (7 * n) % 12)


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("8A", "9A", 1),
        ("1A", "12A", 1),
        ("8A", "2A", 6),
    ],
)
def test_wheel_distance(a: str, b: str, expected: int) -> None:
    """Test 7: circular Camelot wheel distance."""
    assert wheel_distance(a, b) == expected
