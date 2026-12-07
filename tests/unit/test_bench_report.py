from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from djset.bench.manifest import MANIFEST_HEADER, read_manifest
from djset.bench.report import markdown, mirex_weighted, spearman_rho
from djset.bench.run import run_bench
from djset.config import Config
from djset.errors import UsageError


def test_mirex_weighted_scores() -> None:
    """Verify standard MIREX key weighting rules."""
    assert mirex_weighted((9, "minor"), (9, "minor")) == 1.0
    assert mirex_weighted((4, "minor"), (9, "minor")) == 0.5
    assert mirex_weighted((2, "minor"), (9, "minor")) == 0.5
    assert mirex_weighted((9, "major"), (9, "minor")) == 0.3
    assert mirex_weighted((0, "major"), (9, "minor")) == 0.2
    assert mirex_weighted((9, "minor"), (0, "major")) == 0.2
    assert mirex_weighted((1, "major"), (9, "minor")) == 0.0
    assert mirex_weighted(None, (9, "minor")) == 0.0


def test_manifest_keeps_missing_and_validates_header(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    """Missing files stay in manifest with missing=True; invalid header raises UsageError."""
    manifest = tmp_path / "m.csv"
    manifest.write_text(
        ",".join(MANIFEST_HEADER)
        + "\n"
        + f"{fixtures_dir / 'prog_am_120.wav'},A minor,8A,120,5,manual,ok\n"
        + "/nonexistent/missing_track.wav,C major,8B,128,,manual,missing\n",
        encoding="utf-8",
    )
    rows = read_manifest(manifest)
    assert len(rows) == 2
    assert rows[0].missing is False
    assert rows[0].energy_true == 5
    assert rows[1].missing is True
    assert rows[1].energy_true is None

    bad_manifest = tmp_path / "bad.csv"
    bad_manifest.write_text("path,key,bpm\na.wav,C major,120\n", encoding="utf-8")
    with pytest.raises(UsageError):
        read_manifest(bad_manifest)


def test_bench_excludes_missing_rows_from_denominators(
    db_conn: sqlite3.Connection,
    cfg: Config,
    fixtures_dir: Path,
    tmp_path: Path,
) -> None:
    """Missing rows are counted under missing and excluded from n and metric denominators."""
    pytest.importorskip("torch")
    pytest.importorskip("beat_this")
    pytest.importorskip("lv_chordia")

    manifest = tmp_path / "with_missing.csv"
    manifest.write_text(
        ",".join(MANIFEST_HEADER)
        + "\n"
        + f"{fixtures_dir / 'prog_am_120.wav'},A minor,8A,120,,synthetic,present\n"
        + "/nonexistent/does_not_exist.wav,C major,8B,128,,synthetic,absent\n",
        encoding="utf-8",
    )
    result = run_bench(db_conn, cfg, manifest)
    assert result["n"] == 1
    assert result["missing"] == 1
    assert result["key"]["exact"] == pytest.approx(1.0)
    assert result["bpm"]["within2pct"] == pytest.approx(1.0)
    assert "missing" in result["note"].lower()
    assert len(result["rows"]) == 2
    assert result["rows"][1]["missing"] is True
    assert result["rows"][1]["status"] == "missing"

    md = markdown(result)
    assert "Missing tracks (excluded) | 1" in md
    assert "excluded from metric denominators" in md


def test_spearman_rho_pure_stdlib() -> None:
    """Spearman rank correlation matches monotonic and constant edge cases."""
    assert spearman_rho([1, 2, 3, 4], [2, 4, 6, 8]) == pytest.approx(1.0)
    assert spearman_rho([1, 2, 3, 4], [8, 6, 4, 2]) == pytest.approx(-1.0)
    assert spearman_rho([1, 1, 1], [1, 2, 3]) is None
