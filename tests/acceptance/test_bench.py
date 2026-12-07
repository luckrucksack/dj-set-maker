from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3

import pytest

from djset.bench.run import run_bench
from djset.config import Config

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def test_acceptance_20_track(db_conn: sqlite3.Connection, cfg: Config, monkeypatch, tmp_path: Path) -> None:
    """Test 40: acceptance benchmark gated on DJSET_BENCH=1 and bench/manifest.csv."""
    if os.environ.get("DJSET_BENCH") != "1":
        pytest.skip("set DJSET_BENCH=1 to run acceptance benchmark")

    manifest_path = _REPO_ROOT / "bench" / "manifest.csv"
    if not manifest_path.is_file():
        pytest.skip("no labelled manifest")

    pytest.importorskip("torch")
    pytest.importorskip("beat_this")
    pytest.importorskip("lv_chordia")

    import djset.bench.run as bench_run

    # Never let a test overwrite the repo's real benchmark artifact.
    latest_path = tmp_path / "latest.json"
    monkeypatch.setattr(bench_run, "_LATEST_PATH", latest_path, raising=False)

    result = run_bench(db_conn, cfg, manifest_path)
    assert latest_path.is_file()
    assert json.loads(latest_path.read_text(encoding="utf-8")) == result
    assert result["n"] >= 1

    if result["key"]["exact"] is not None:
        assert result["key"]["exact"] >= 0.70
    if result["key"]["mirex"] is not None:
        assert result["key"]["mirex"] >= 0.80
    if result["bpm"]["within2pct"] is not None:
        assert result["bpm"]["within2pct"] >= 0.90
    assert result["bpm"]["octave_errors"] <= max(1, result["n"] // 20)
    if result["cues"]["on_downbeat"] is not None:
        assert result["cues"]["on_downbeat"] == pytest.approx(1.0)
    for row in result["rows"]:
        if row["missing"]:
            continue
        cue_count = row["detected"]["cues"]
        if cue_count is not None:
            assert 1 <= cue_count <= 8
