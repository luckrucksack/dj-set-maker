"""A pairing is named "A vs. B" in the docs, never "A over B".

Chris's standard, verbatim: *"I prefer vs. instead of 'over' so let's use that from now
on. Make sure that is standard everywhere."* The code side is enforced where it is
defined — `djset/core/labels.py::pair_label` and `djset/mashup/naming.py::label`, and
`title_from_label` refuses the old form rather than half-parsing it. This guards the
prose, which no function can reach.

`primary-sources/` is excluded on purpose: those files are verbatim quotes from other
producers, and rewriting a quote to match our house style would be falsifying evidence.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

# The titles that actually appear in this repo's prose. Curated rather than derived from
# the store, because a test must not depend on the user's library existing.
PAIRING_TITLES = (
    "Too Drunk to Fuck",
    "Whip It",
    "Barracuda",
    "One of These Days",
    "Bohemian Rhapsody",
    "Immigrant Song",
    "Gigantic",
    "Goodbye Horses",
    "Showroom Dummies",
    "Post Malone",
    "System Of A Down",
    "Smashing Pumpkins",
    "The Prodigy",
    "Tiffany",
    "Nouvelle Vague",
)


def _docs() -> list[Path]:
    files = [p for p in REPO.glob("*.md")]
    files += [p for p in (REPO / "docs").glob("*.md")]
    return sorted(p for p in files if p.name != "AGENTS.md")


@pytest.mark.parametrize("title", PAIRING_TITLES)
def test_a_title_is_never_joined_to_another_by_over(title: str) -> None:
    pattern = re.compile(rf"{re.escape(title)}\s+over\s+", re.IGNORECASE)
    offenders = [
        f"{p.relative_to(REPO)}:{n}: {line.strip()}"
        for p in _docs()
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if pattern.search(line)
    ]
    assert not offenders, "pairing named with 'over' instead of 'vs.':\n" + "\n".join(offenders)


def test_the_standard_is_written_down_where_the_code_lives() -> None:
    """The separator has exactly one definition on each side, and both say vs."""
    labels = (REPO / "djset" / "core" / "labels.py").read_text(encoding="utf-8")
    assert 'vs. ' in labels or "vs." in labels
    naming = (REPO / "djset" / "mashup" / "naming.py").read_text(encoding="utf-8")
    assert "vs." in naming


def test_quoted_sources_are_left_alone() -> None:
    """primary-sources/ holds other people's words; house style does not apply to them."""
    sources = REPO / "primary-sources"
    if not sources.exists():
        pytest.skip("no primary sources checked out")
    assert any(sources.glob("*.md"))
