from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from djset.errors import UsageError

MANIFEST_HEADER: tuple[str, ...] = (
    "path",
    "key_true",
    "camelot_true",
    "bpm_true",
    "energy_true",
    "source",
    "notes",
)


@dataclass(slots=True)
class Row:
    """Single ground-truth entry parsed from a benchmark manifest CSV."""

    path: Path
    key_true: str | None
    camelot_true: str | None
    bpm_true: float | None
    energy_true: int | None
    source: str
    notes: str
    missing: bool = False


def _resolve_audio_path(raw_path: str, manifest_dir: Path) -> tuple[Path, bool]:
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        exists = candidate.is_file()
        return (candidate.resolve() if exists else candidate), not exists

    cwd_candidate = Path.cwd() / candidate
    if cwd_candidate.is_file():
        return cwd_candidate.resolve(), False

    manifest_candidate = manifest_dir / candidate
    if manifest_candidate.is_file():
        return manifest_candidate.resolve(), False

    return candidate, True


def _parse_optional_float(raw: str, field_name: str, line_no: int) -> float | None:
    text = raw.strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError as exc:
        raise UsageError(
            f"Invalid {field_name} value {raw!r} on manifest line {line_no}"
        ) from exc


def _parse_optional_int(raw: str, field_name: str, line_no: int) -> int | None:
    text = raw.strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError as exc:
        raise UsageError(
            f"Invalid {field_name} value {raw!r} on manifest line {line_no}"
        ) from exc


def read_manifest(path: Path | str) -> list[Row]:
    """Read and validate a benchmark manifest CSV, keeping missing paths marked missing=True."""
    manifest_path = Path(path)
    if not manifest_path.is_file():
        raise UsageError(f"Manifest not found: {manifest_path}")

    manifest_dir = manifest_path.resolve().parent
    rows: list[Row] = []

    with manifest_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != MANIFEST_HEADER:
            raise UsageError(
                f"Invalid manifest header {reader.fieldnames!r}; "
                f"expected {list(MANIFEST_HEADER)!r}"
            )

        for line_no, raw_row in enumerate(reader, start=2):
            if None in raw_row or any(raw_row.get(col) is None for col in MANIFEST_HEADER):
                raise UsageError(
                    f"Malformed CSV row on manifest line {line_no}: expected {len(MANIFEST_HEADER)} columns"
                )

            raw_path = str(raw_row["path"]).strip()
            if not raw_path:
                resolved_path = Path("")
                missing = True
            else:
                resolved_path, missing = _resolve_audio_path(raw_path, manifest_dir)

            key_true = str(raw_row["key_true"]).strip() or None
            camelot_true = str(raw_row["camelot_true"]).strip() or None
            bpm_true = _parse_optional_float(str(raw_row["bpm_true"]), "bpm_true", line_no)
            energy_true = _parse_optional_int(
                str(raw_row["energy_true"]), "energy_true", line_no
            )
            source = str(raw_row["source"]).strip()
            notes = str(raw_row["notes"]).strip()

            rows.append(
                Row(
                    path=resolved_path,
                    key_true=key_true,
                    camelot_true=camelot_true,
                    bpm_true=bpm_true,
                    energy_true=energy_true,
                    source=source,
                    notes=notes,
                    missing=missing,
                )
            )

    return rows
