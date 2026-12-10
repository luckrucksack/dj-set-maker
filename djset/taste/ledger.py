"""An append-only record of which pairings Chris was shown, and what he said about them.

Why a ledger and not a table of labels: a verdict is not a property of a pairing, it is an
event that happens at a time and can happen more than once. A pair rendered tonight and
passed on may be kept next month once the stretch is right. Storing ``is_keeper`` as a
mutable column would silently overwrite the earlier judgement and destroy the only evidence
we have about his taste.

Only an explicit verdict is a label. A pair that was shown and never kept is **not**
automatically a reject: it may not have been listened to, or kept later. Treating "didn't
keep it yet" as "rejected it" teaches a model to predict his attention instead of his
taste, so that reading exists (:func:`implicit_rejects`) and is opt-in.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

__all__ = [
    "Event",
    "Verdict",
    "default_path",
    "append",
    "read",
    "State",
    "replay",
]

Verdict = Literal["keep", "reject"]

_SCHEMA = 1


def default_path() -> Path:
    """The ledger lives with the library, not in the repo: it is his taste, not our code."""
    base = os.environ.get("DJSET_TASTE_LEDGER")
    if base:
        return Path(base).expanduser()
    return Path.home() / ".local" / "share" / "djset" / "taste" / "ledger.jsonl"


@dataclass(frozen=True, slots=True)
class Event:
    """One thing that happened to one pairing.

    ``kind`` is ``"shown"`` (it was rendered and put in front of him), ``"keep"``, ``"reject"``, or
    ``"note"`` — a note is about a direction or an event, never a verdict on a pairing, so it never
    enters the replay.
    ``"reject"`` (he said so). ``why`` carries his own words verbatim — the most valuable
    field in the file, because it is the only place the *reason* is recorded rather than
    inferred.
    """

    kind: Literal["shown", "keep", "reject", "note"]
    lead: str
    bed: str
    at: str
    why: str = ""
    render: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def pair(self) -> tuple[str, str]:
        return (self.lead, self.bed)

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema": _SCHEMA,
            "kind": self.kind,
            "lead": self.lead,
            "bed": self.bed,
            "at": self.at,
        }
        if self.why:
            out["why"] = self.why
        if self.render:
            out["render"] = self.render
        if self.meta:
            out["meta"] = self.meta
        return out


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def append(
    path: Path | None = None,
    *,
    kind: Literal["shown", "keep", "reject"],
    lead: str,
    bed: str,
    why: str = "",
    render: str = "",
    meta: dict[str, Any] | None = None,
) -> Event:
    """Append one event, durably.

    Write-then-rename so a crash mid-write cannot leave a half line that breaks the replay
    of every event after it. The ledger is small and append-only, so the copy is cheap and
    the integrity is worth it.
    """
    path = path or default_path()
    event = Event(
        kind=kind,
        lead=lead.strip(),
        bed=bed.strip(),
        at=_now(),
        why=why.strip(),
        render=render.strip(),
        meta=dict(meta or {}),
    )
    if not event.lead or not event.bed:
        raise ValueError(f"a pairing needs two track labels, got {lead!r} vs {bed!r}")

    path.parent.mkdir(parents=True, exist_ok=True)
    _write(path, event)
    return event


def _write(path: Path, event: Event) -> None:
    """Append one event durably: write a copy, fsync, rename over the original."""
    existing = path.read_text() if path.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    payload = existing + json.dumps(event.to_json(), sort_keys=True) + "\n"

    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".ledger-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def close_direction(
    path: Path | None = None, *, direction: str, why: str, evidence: dict[str, Any] | None = None
) -> Event:
    """Close a direction the measurements have settled, with the evidence that settled it.

    A *direction*, not a pairing: no lead and no bed, so it cannot enter the replay as a verdict on
    anything. This is the writer ``closed_directions`` never had — the reader shipped without one,
    which made the guard a function that could only ever return an empty list.
    """
    direction = direction.strip()
    if not direction:
        raise ValueError("a closed direction needs a name")
    if not why.strip():
        raise ValueError("a closed direction needs its evidence, or the next bench rebuilds it")
    path = path or default_path()
    event = Event(
        kind="note",  # a note about a direction, never a verdict on a pairing
        lead=direction,
        bed="",
        at=_now(),
        why=why.strip(),
        render="",
        meta={"family": "direction-closed", "evidence": dict(evidence or {})},
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    _write(path, event)
    return event


def read(path: Path | None = None) -> Iterator[Event]:
    """Yield every event in order. A malformed line is a hard error, not a skipped line."""
    path = path or default_path()
    if not path.exists():
        return
    with path.open() as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno} is not valid JSON: {exc}") from exc
            yield Event(
                kind=raw["kind"],
                # Notes about a direction rather than a pairing carry no lead/bed at all. Missing
                # keys are empty strings, not a KeyError: the ledger is his file and it is allowed
                # to hold entries our schema did not anticipate.
                lead=raw.get("lead") or "",
                bed=raw.get("bed") or "",
                at=raw["at"],
                why=raw.get("why", ""),
                render=raw.get("render", ""),
                meta=raw.get("meta", {}),
            )


def closed_directions(path: Path | None = None) -> list[Event]:
    """Every direction the ear has closed. Check this *before* building a bench, not after.

    A direction is closed by an entry in the ``direction-closed`` family, which carries the
    evidence in ``meta``. Closed means closed until Chris reopens it: a render built on a closed
    direction spends a separation pass and a listener's attention on a question already answered.
    """
    return [e for e in read(path) if e.meta.get("family") == "direction-closed"]


@dataclass(slots=True)
class State:
    """The current reading of the ledger: one row per pairing, latest verdict wins."""

    rows: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)

    def keeps(self) -> list[tuple[str, str]]:
        return [p for p, r in self.rows.items() if r["verdict"] == "keep"]

    def rejects(self) -> list[tuple[str, str]]:
        return [p for p, r in self.rows.items() if r["verdict"] == "reject"]

    def shown_unjudged(self) -> list[tuple[str, str]]:
        return [p for p, r in self.rows.items() if r["verdict"] is None]


def replay(events: Iterator[Event] | None = None, *, path: Path | None = None) -> State:
    """Fold the event stream into current state. Later events supersede earlier ones."""
    state = State()
    for ev in events if events is not None else read(path):
        if ev.kind not in ("shown", "keep", "reject"):
            # A note is a record about a direction, not a verdict on a pairing. Folding it in
            # would invent a phantom pair ("", "") and put a verdict called "note" in the
            # state the ranker reads.
            continue
        row = state.rows.setdefault(
            ev.pair, {"lead": ev.lead, "bed": ev.bed, "shown_at": None, "verdict": None,
                      "why": "", "history": []}
        )
        row["history"].append({"kind": ev.kind, "at": ev.at, "why": ev.why})
        if ev.kind == "shown":
            row["shown_at"] = row["shown_at"] or ev.at
        else:
            row["verdict"] = ev.kind
            row["why"] = ev.why or row["why"]
    return state


def implicit_rejects(state: State, *, shown_before: str | None = None) -> list[tuple[str, str]]:
    """Pairs shown before ``shown_before`` (ISO date), never judged, whose silence means no.

    Opt-in on purpose — see the module docstring. The cutoff exists so a fresh batch is never
    scored as rejected before he has had a chance to hear it: pass yesterday's date and every
    pair delivered after that point stays unlabelled.
    """
    if shown_before is None:
        raise ValueError(
            "implicit_rejects needs shown_before: 'never kept' only means 'rejected' for "
            "pairings old enough that he has had the chance to hear them"
        )
    out = []
    for pair in state.shown_unjudged():
        shown = state.rows[pair]["shown_at"] or ""
        if shown and shown < shown_before:
            out.append(pair)
    return out
