"""Turn the ledger into an answer: which heuristics earn their place, and which do not.

The report is written to be read once and acted on. It leads with whether the sample can
support a conclusion at all, because the honest answer to "does tempo lock predict his taste"
is currently "the question is unanswerable with two keepers" — and printing a table of
p-values anyway would be the exact kind of plausible-looking maths this module exists to
disprove.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from .features import FEATURES, UNMEASURED, extract
from .ledger import State, implicit_rejects
from .validate import ValidationReport, min_n_for_significance, validate

__all__ = ["build", "render", "Report"]

_RULE = "-" * 78


class Report:
    def __init__(self, state: State, validation: ValidationReport | None, note: str = "") -> None:
        self.state = state
        self.validation = validation
        self.note = note


def build(
    conn: sqlite3.Connection,
    state: State,
    *,
    implicit_before: str | None = None,
    master_bpm: dict[tuple[str, str], float] | None = None,
) -> Report:
    """Assemble the labelled rows and test them. Missing data is reported, never invented."""
    keeps = state.keeps()
    rejects = state.rejects()
    if implicit_before:
        rejects = rejects + [
            p for p in implicit_rejects(state, shown_before=implicit_before) if p not in rejects
        ]

    if not keeps:
        return Report(state, None, "No keepers recorded yet. There is nothing to learn from.")

    def rows(pairs: list[tuple[str, str]]) -> list[dict[str, float]]:
        out = []
        for lead, bed in pairs:
            try:
                feats = extract(conn, lead, bed, master_bpm=(master_bpm or {}).get((lead, bed)))
            except ValueError as exc:
                out.append({"__unavailable__": str(exc)})  # type: ignore[dict-item]
                continue
            out.append(feats.numbers())
        return [r for r in out if "__unavailable__" not in r]

    keep_rows, reject_rows = rows(keeps), rows(rejects)
    if not reject_rows:
        return Report(
            state, None,
            f"{len(keeps)} keeper(s) and no rejects. A feature can only be tested against "
            f"pairs he turned down, so there is nothing to compare against yet. "
            f"Use `djset taste reject`, or `--implicit-before <date>` to treat pairings shown "
            f"before that date and never kept as rejections.",
        )

    return Report(state, validate(keep_rows, reject_rows))


def render(report: Report, *, verbose: bool = False) -> str:
    lines: list[str] = []
    state = report.state
    n_keep, n_reject = len(state.keeps()), len(state.rejects())

    lines.append(f"Taste report — {n_keep} keeper(s), {n_reject} explicit reject(s)")
    if state.shown_unjudged():
        lines.append(f"               {len(state.shown_unjudged())} shown and not yet judged")
    lines.append(_RULE)

    if report.validation is None:
        lines.append("")
        lines.extend(_wrap(report.note))
        return "\n".join(lines)

    v = report.validation
    lines.append("")
    lines.extend(_wrap(v.note))
    lines.append("")

    if v.results:
        header = f"{'feature':24s} {'AUC':>5s} {'p':>8s} {'adj p':>8s}  direction"
        lines.append(header)
        lines.append("-" * len(header))
        for r in v.results:
            flag = " *" if r.significant else ""
            lines.append(
                f"{r.name:24s} {r.auc:5.2f} {r.p_raw:8.4f} {r.p_adjusted:8.4f}  {r.direction}{flag}"
            )
        if verbose:
            lines.append("")
            for r in v.results:
                lines.append(f"  {r.name}: {FEATURES.get(r.name, '')}")
                lines.append(f"    keepers {sorted(round(x, 2) for x in r.keep_values)}")
                lines.append(f"    rejects {sorted(round(x, 2) for x in r.reject_values)}")
    else:
        lines.append("No testable features: every candidate was constant or incomplete.")

    lines.append("")
    lines.append(f"Unmeasured, and therefore unvalidated: {', '.join(UNMEASURED)}")
    need = min_n_for_significance()
    if v.underpowered:
        lines.append(
            f"Finish line: {need} keepers and {need} rejects. "
            f"Currently {v.n_keep} and {v.n_reject}."
        )
    else:
        conclusive = v.conclusive
        if conclusive:
            lines.append(
                "Verdict: " + ", ".join(
                    f"{r.name} ({r.direction})" for r in conclusive
                ) + " — keep these weights and raise them."
            )
            dropped = [r.name for r in v.results if not r.significant]
            if dropped:
                lines.append(
                    "No demonstrated effect: " + ", ".join(dropped)
                    + " — these are the plausible-sounding maths. Weight them down."
                )
        else:
            lines.append(
                "Verdict: nothing separates keepers from rejects yet. The current weights "
                "are unfounded, and so is any replacement."
            )
    return "\n".join(lines)


def _wrap(text: str, width: int = 78) -> list[str]:
    import textwrap

    return textwrap.wrap(text, width=width) or [""]
