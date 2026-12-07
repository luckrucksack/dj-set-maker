from __future__ import annotations

import json
import math
from pathlib import Path
import sqlite3
import sys
import types
from typing import Any

from djset.config import Config
from djset.errors import DbCorrupt, DbNotFound, UsageError
from djset.store import db

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def mirex_weighted(
    detected: tuple[int, str] | None,
    truth: tuple[int, str] | None,
) -> float:
    """Compute the MIREX key score from (pitch_class, mode) pairs."""
    if detected is None or truth is None:
        return 0.0

    d_pc = int(detected[0]) % 12
    d_mode = str(detected[1]).strip().lower()
    t_pc = int(truth[0]) % 12
    t_mode = str(truth[1]).strip().lower()

    if d_pc == t_pc and d_mode == t_mode:
        return 1.0
    if d_mode == t_mode and (d_pc - t_pc) % 12 in (5, 7):
        return 0.5
    if d_mode != t_mode and d_pc == t_pc:
        return 0.3
    if (
        (t_mode == "major" and d_mode == "minor" and d_pc == (t_pc - 3) % 12)
        or (t_mode == "minor" and d_mode == "major" and d_pc == (t_pc + 3) % 12)
    ):
        return 0.2
    return 0.0


def _average_ranks(values: list[float]) -> list[float]:
    n = len(values)
    indexed = sorted(enumerate(values), key=lambda item: item[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i + 1
        while j < n and indexed[j][1] == indexed[i][1]:
            j += 1
        avg_rank = (i + j - 1) / 2.0 + 1.0
        for k in range(i, j):
            ranks[indexed[k][0]] = avg_rank
        i = j
    return ranks


def spearman_rho(xs: list[float], ys: list[float]) -> float | None:
    """Compute Spearman rank correlation in pure stdlib, or None if undefined."""
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    rx = _average_ranks([float(x) for x in xs])
    ry = _average_ranks([float(y) for y in ys])
    mean_x = sum(rx) / len(rx)
    mean_y = sum(ry) / len(ry)
    dx = [x - mean_x for x in rx]
    dy = [y - mean_y for y in ry]
    denom = math.sqrt(sum(a * a for a in dx) * sum(b * b for b in dy))
    if denom <= 0.0:
        return None
    return round(sum(a * b for a, b in zip(dx, dy)) / denom, 6)


def _fmt_pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100.0:.1f}%"


def _fmt_float(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def markdown(result: dict[str, Any]) -> str:
    """Format a benchmark result dict as a compact Markdown summary table."""
    key_m = result.get("key", {})
    bpm_m = result.get("bpm", {})
    energy_m = result.get("energy", {})
    cues_m = result.get("cues", {})
    missing = int(result.get("missing", 0))

    lines = [
        "| Metric | Value |",
        "|---|---|",
        f"| Manifest | `{result.get('manifest', '')}` |",
        f"| Evaluated tracks (n) | {result.get('n', 0)} |",
        f"| Missing tracks (excluded) | {missing} |",
        f"| Key exact | {_fmt_pct(key_m.get('exact'))} |",
        f"| Key MIREX weighted | {_fmt_float(key_m.get('mirex'))} |",
        f"| BPM within 2% | {_fmt_pct(bpm_m.get('within2pct'))} |",
        f"| BPM octave errors | {bpm_m.get('octave_errors', 0)} |",
        f"| Energy Spearman | {_fmt_float(energy_m.get('spearman'))} |",
        f"| Cues on downbeat (<=50ms) | {_fmt_pct(cues_m.get('on_downbeat'))} |",
        f"| Mean cue count | {_fmt_float(cues_m.get('mean_count'), 2)} |",
    ]
    if missing > 0:
        lines.append("")
        lines.append(
            f"Note: {missing} missing row(s) excluded from metric denominators."
        )
    return "\n".join(lines)


def _load_report(cfg: Config, run_id: str) -> dict[str, Any]:
    if not cfg.db_path.is_file():
        raise DbNotFound(
            f"Database not found at {cfg.db_path}. Run `djset db init` first."
        )
    try:
        conn = db.connect(cfg.db_path)
    except sqlite3.DatabaseError as exc:
        raise DbCorrupt(f"Failed to open database at {cfg.db_path}: {exc}") from exc
    try:
        db.check_schema(conn)
    except sqlite3.DatabaseError as exc:
        raise DbCorrupt(f"Database error at {cfg.db_path}: {exc}") from exc
    finally:
        conn.close()

    bench_dir = _REPO_ROOT / "bench"
    if run_id == "latest":
        report_path = bench_dir / "latest.json"
    elif Path(run_id).is_file():
        report_path = Path(run_id)
    else:
        report_path = bench_dir / f"{run_id}.json"

    if not report_path.is_file():
        raise UsageError(f"Benchmark report not found for run_id={run_id!r}")

    return json.loads(report_path.read_text(encoding="utf-8"))


class _CallableReportModule(types.ModuleType):
    def __call__(self, cfg: Config, run_id: str) -> dict[str, Any]:
        return _load_report(cfg, run_id)


sys.modules[__name__].__class__ = _CallableReportModule
