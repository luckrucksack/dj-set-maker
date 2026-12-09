"""Docs that quote measurements must be generated or checked, never remembered.

``docs/architecture-plan.md`` quoted line counts for five source files on 2026-12-07. Two days
later the numbers were wrong by 2.4× on the largest file, and every reader who trusted them
started from a false picture. This test is P11 of ``docs/software-survey-doctrine.md``: the
document now carries no numbers it cannot keep, and the claims it *does* make are checked here.

Two rules:

1. **No remembered sizes.** A line count in prose is a measurement with no command behind it,
   so the plan may not contain one. If a size matters, quote it with the command that derives
   it (the survey runbook) or leave it out.
2. **Pointers must point.** Every ``path:line`` reference must name a file that exists and has
   at least that many lines, so a reference to code that moved or shrank fails loudly instead
   of sending a reader to line 370 of a 200-line file.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PLAN = REPO / "docs" / "architecture-plan.md"
DOCTRINE = REPO / "docs" / "software-survey-doctrine.md"

# "1161 lines", "1,161 lines", "938-line", and a markdown table cell that is only a number.
LINE_COUNT_PATTERNS = [
    re.compile(r"\b\d[\d,]*\s+lines?\b"),
    re.compile(r"\b\d[\d,]*-line\b"),
    re.compile(r"^\|\s*`?[\w./]+`?\s*\|\s*\d[\d,]*\s*\|", re.MULTILINE),
]

# `djset/mix/render.py:370` and `djset/mix/render.py:158-164`
PATH_LINE = re.compile(r"(?<![\w/])((?:djset|tests|bench|docs)/[\w./-]+\.(?:py|md|toml|yml|yaml|csv)):(\d+)")


@pytest.fixture(scope="module")
def plan_text() -> str:
    assert PLAN.exists(), "docs/architecture-plan.md is the document this test exists for"
    return PLAN.read_text()


def test_plan_quotes_no_line_counts(plan_text: str):
    found = []
    for pattern in LINE_COUNT_PATTERNS:
        for match in pattern.finditer(plan_text):
            found.append(match.group(0).strip())
    assert not found, (
        "docs/architecture-plan.md quotes a line count, which goes stale silently. Delete the "
        "number, or replace it with the command that re-derives it (docs/software-survey-doctrine.md"
        " §4):\n  " + "\n  ".join(found)
    )


def test_plan_path_references_resolve(plan_text: str):
    """`file.py:NNN` must name a real file with at least NNN lines."""
    problems = []
    for match in PATH_LINE.finditer(plan_text):
        relative, line = match.group(1), int(match.group(2))
        path = REPO / relative
        if not path.exists():
            problems.append(f"{relative}:{line} — file does not exist")
            continue
        if path.suffix in {".py", ".md", ".toml", ".yml", ".yaml", ".csv"}:
            length = len(path.read_text().splitlines())
            if length < line:
                problems.append(
                    f"{relative}:{line} — file has {length} lines, so line {line} cannot be right"
                )
    assert not problems, (
        "references to the tree do not resolve (a pointer to code that moved is worse than no "
        "pointer):\n  " + "\n  ".join(problems)
    )


def test_plan_links_to_the_survey_doctrine(plan_text: str):
    """The plan's pointer section is what makes the doctrine discoverable from the plan."""
    assert DOCTRINE.exists(), "docs/software-survey-doctrine.md is missing"
    assert "docs/software-survey-doctrine.md" in plan_text, (
        "docs/architecture-plan.md no longer points at docs/software-survey-doctrine.md"
    )
