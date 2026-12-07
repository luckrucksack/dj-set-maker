from __future__ import annotations

from pathlib import Path
import shutil
import sqlite3

import pytest

from djset.analyze.chords import ChordsAnalyzer
from djset.analyze.cues import CuesAnalyzer
from djset.analyze.energy import EnergyAnalyzer
from djset.analyze.executor import run_batch
from djset.analyze.key import KeyAnalyzer
from djset.analyze.probe import ProbeAnalyzer
from djset.analyze.tempo import TempoAnalyzer
from djset.bench.report import markdown
from djset.bench.run import run_bench
from djset.config import Config
from djset.ingest.scan import scan
from djset.store import queries
from djset.types import Provenance

_SPEC_3_3_ALLOWED: dict[str, set[Provenance]] = {
    "duration_s": {Provenance.MEASURED},
    "sample_rate": {Provenance.MEASURED},
    "channels": {Provenance.MEASURED},
    "format": {Provenance.MEASURED},
    "bpm": {Provenance.MEASURED},
    "bpm_raw": {Provenance.MEASURED},
    "bpm_confidence": {Provenance.MEASURED},
    "beat_grid": {Provenance.MEASURED},
    "chords": {Provenance.MEASURED},
    "chord_pace": {Provenance.INFERRED},
    "key": {Provenance.MEASURED, Provenance.INFERRED},
    "camelot": {Provenance.MEASURED, Provenance.INFERRED},
    "key_confidence": {Provenance.MEASURED, Provenance.INFERRED},
    "key_from_tag": {Provenance.LOOKUP},
    "primary_progression": {Provenance.INFERRED},
    "sections": {Provenance.MEASURED},
    "cues": {Provenance.INFERRED},
    "lufs": {Provenance.MEASURED},
    "spectral_flux": {Provenance.MEASURED},
    "pulse_clarity": {Provenance.MEASURED},
    "onset_density": {Provenance.MEASURED},
    "hf_ratio": {Provenance.MEASURED},
    "energy": {Provenance.INFERRED},
    "energy_profile": {Provenance.INFERRED},
}


def test_analyze_writes_all_attrs_with_provenance(
    db_conn: sqlite3.Connection,
    cfg: Config,
    fixtures_dir: Path,
    tmp_path: Path,
) -> None:
    """Test 29: every produced attr is in §3.3 vocabulary with an allowed provenance."""
    pytest.importorskip("torch")
    pytest.importorskip("beat_this")
    pytest.importorskip("lv_chordia")

    lib_dir = tmp_path / "attrs_prov"
    lib_dir.mkdir()
    shutil.copy2(fixtures_dir / "prog_am_120.wav", lib_dir / "prog_am_120.wav")

    scan(db_conn, [lib_dir])
    tracks = queries.list_tracks(db_conn)
    assert len(tracks) == 1
    tid = tracks[0].track_id

    batch = run_batch(db_conn, cfg, [tid])
    assert batch.tracks[0].status == "ok"
    assert batch.tracks[0].analyzers["structure"] == "skipped"

    attrs = queries.get_attributes(db_conn, tid)
    expected_produced = {
        "duration_s",
        "sample_rate",
        "channels",
        "format",
        "bpm",
        "bpm_raw",
        "bpm_confidence",
        "beat_grid",
        "chords",
        "chord_pace",
        "key",
        "camelot",
        "key_confidence",
        "primary_progression",
        "cues",
        "lufs",
        "spectral_flux",
        "pulse_clarity",
        "onset_density",
        "hf_ratio",
        "energy_profile",
    }
    assert expected_produced.issubset(attrs.keys())

    for name, attr in attrs.items():
        assert name in _SPEC_3_3_ALLOWED, f"Unexpected attr outside §3.3: {name}"
        assert attr.provenance in _SPEC_3_3_ALLOWED[name]

    assert attrs["key"].value["name"] == "A minor"
    assert attrs["camelot"].value == "8A"
    assert attrs["primary_progression"].value == "i-VI-III-VII"
    assert attrs["bpm"].value == pytest.approx(120.0, rel=1e-3)


def test_analyze_cached_second_run(
    db_conn: sqlite3.Connection,
    cfg: Config,
    fixtures_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test 30: second run uses cache and adds 0 analysis_run rows."""
    pytest.importorskip("torch")
    pytest.importorskip("beat_this")
    pytest.importorskip("lv_chordia")

    lib_dir = tmp_path / "cached"
    lib_dir.mkdir()
    shutil.copy2(fixtures_dir / "prog_am_120.wav", lib_dir / "prog_am_120.wav")
    scan(db_conn, [lib_dir])
    tid = queries.list_tracks(db_conn)[0].track_id

    run_batch(db_conn, cfg, [tid])
    rows_after_first = db_conn.execute(
        "SELECT run_id, analyzer, started_at FROM analysis_run WHERE recording_id = ? ORDER BY analyzer",
        (tid,),
    ).fetchall()
    count_first = len(rows_after_first)
    assert count_first == 7

    calls: list[str] = []
    for cls in (ProbeAnalyzer, TempoAnalyzer, ChordsAnalyzer, KeyAnalyzer, CuesAnalyzer, EnergyAnalyzer):
        monkeypatch.setattr(cls, "run", lambda self, ctx, _n=cls.name: calls.append(_n) or {})

    run_batch(db_conn, cfg, [tid], force=False)
    rows_after_second = db_conn.execute(
        "SELECT run_id, analyzer, started_at FROM analysis_run WHERE recording_id = ? ORDER BY analyzer",
        (tid,),
    ).fetchall()
    assert len(rows_after_second) == count_first
    # run_id is the real check: a cache hit reuses the existing row instead of inserting one.
    # started_at is NOT compared, because an analyzer that never succeeds (structure, whose
    # weights are not installed) is legitimately re-attempted on every run and so its
    # timestamp moves. Asserting otherwise would be asserting a bug.
    assert [r["run_id"] for r in rows_after_second] == [r["run_id"] for r in rows_after_first]
    assert calls == []


def test_analyze_force_reruns(
    db_conn: sqlite3.Connection,
    cfg: Config,
    fixtures_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test 31: --force re-executes every available analyzer and updates analysis_run."""
    pytest.importorskip("torch")
    pytest.importorskip("beat_this")
    pytest.importorskip("lv_chordia")

    lib_dir = tmp_path / "force_rerun"
    lib_dir.mkdir()
    shutil.copy2(fixtures_dir / "prog_am_120.wav", lib_dir / "prog_am_120.wav")
    scan(db_conn, [lib_dir])
    tid = queries.list_tracks(db_conn)[0].track_id

    run_batch(db_conn, cfg, [tid])

    executed: list[str] = []
    for cls in (ProbeAnalyzer, TempoAnalyzer, ChordsAnalyzer, KeyAnalyzer, CuesAnalyzer, EnergyAnalyzer):
        orig_run = cls.run

        def _wrapped(self, ctx, _orig=orig_run, _name=cls.name):
            executed.append(_name)
            return _orig(self, ctx)

        monkeypatch.setattr(cls, "run", _wrapped)

    batch2 = run_batch(db_conn, cfg, [tid], force=True)
    assert executed == ["probe", "tempo", "chords", "key", "cues", "energy"]
    assert batch2.tracks[0].analyzers["structure"] == "skipped"
    run_rows = db_conn.execute(
        "SELECT analyzer, status FROM analysis_run WHERE recording_id = ?",
        (tid,),
    ).fetchall()
    assert {r["analyzer"] for r in run_rows} == {
        "probe",
        "tempo",
        "chords",
        "key",
        "structure",
        "cues",
        "energy",
    }


def test_upstream_failed_skips_dependent(
    db_conn: sqlite3.Connection,
    cfg: Config,
    fixtures_dir: Path,
    tmp_path: Path,
) -> None:
    """Test 32: tempo error on silence_2s.wav skips dependent analyzers, and key
    refuses to invent a key for silent audio."""
    pytest.importorskip("torch")
    pytest.importorskip("beat_this")

    lib_dir = tmp_path / "silence_dir"
    lib_dir.mkdir()
    shutil.copy2(fixtures_dir / "silence_2s.wav", lib_dir / "silence_2s.wav")
    scan(db_conn, [lib_dir])
    tid = queries.list_tracks(db_conn)[0].track_id

    batch = run_batch(db_conn, cfg, [tid])
    statuses = batch.tracks[0].analyzers
    assert statuses["tempo"] == "error"
    assert statuses["chords"] == "skipped"
    assert statuses["structure"] == "skipped"
    assert statuses["cues"] == "skipped"
    assert statuses["energy"] == "skipped"
    # Silence has no key; the analyzer must error rather than emit a fabricated one.
    assert statuses["key"] == "error"

    rows = {
        r["analyzer"]: (r["status"], r["error_code"])
        for r in db_conn.execute(
            "SELECT analyzer, status, error_code FROM analysis_run WHERE recording_id = ?",
            (tid,),
        ).fetchall()
    }
    assert rows["tempo"][0] == "error"
    for dep_name in ("chords", "cues", "energy"):
        assert rows[dep_name] == ("skipped", "upstream-failed")
    assert rows["key"] == ("error", "decode-error")


def test_analyzer_error_isolated(
    tmp_path: Path,
    fixtures_dir: Path,
    run_cli,
) -> None:
    """Test 33: chords error on click128.wav keeps track status='ok' and CLI exits 2."""
    pytest.importorskip("torch")
    pytest.importorskip("beat_this")
    pytest.importorskip("lv_chordia")

    lib_dir = tmp_path / "click_dir"
    lib_dir.mkdir()
    shutil.copy2(fixtures_dir / "click128.wav", lib_dir / "click128.wav")

    assert run_cli(["db", "init", "--json"])[0] == 0
    assert run_cli(["scan", str(lib_dir), "--json"])[0] == 0

    code, payload = run_cli(["analyze", "--all", "--json"])
    assert code == 2
    assert payload["ok"] is False
    track_entry = payload["data"]["tracks"][0]
    assert track_entry["status"] == "ok"
    assert track_entry["analyzers"]["chords"] == "error"
    assert track_entry["analyzers"]["tempo"] == "ok"
    assert track_entry["analyzers"]["key"] == "ok"
    assert any(err["analyzer"] == "chords" for err in payload["errors"])


def test_determinism(
    db_conn: sqlite3.Connection,
    cfg: Config,
    fixtures_dir: Path,
    tmp_path: Path,
) -> None:
    """Test 38: analyzing the same track twice with --force yields identical output_json."""
    pytest.importorskip("torch")
    pytest.importorskip("beat_this")
    pytest.importorskip("lv_chordia")

    lib_dir = tmp_path / "det_dir"
    lib_dir.mkdir()
    shutil.copy2(fixtures_dir / "prog_am_120.wav", lib_dir / "prog_am_120.wav")
    scan(db_conn, [lib_dir])
    tid = queries.list_tracks(db_conn)[0].track_id

    run_batch(db_conn, cfg, [tid], force=True)
    first_outputs = {
        r["analyzer"]: r["output_json"]
        for r in db_conn.execute(
            "SELECT analyzer, output_json FROM analysis_run WHERE recording_id = ?",
            (tid,),
        ).fetchall()
    }

    run_batch(db_conn, cfg, [tid], force=True)
    second_outputs = {
        r["analyzer"]: r["output_json"]
        for r in db_conn.execute(
            "SELECT analyzer, output_json FROM analysis_run WHERE recording_id = ?",
            (tid,),
        ).fetchall()
    }

    assert first_outputs == second_outputs
    assert first_outputs["tempo"] is not None
    assert first_outputs["key"] is not None


def test_bench_report_fixture(
    db_conn: sqlite3.Connection,
    cfg: Config,
    fixtures_dir: Path,
    tmp_path: Path,
) -> None:
    """Test 39: 5-row manifest produces report JSON with all metric keys and n=5."""
    pytest.importorskip("torch")
    pytest.importorskip("beat_this")
    pytest.importorskip("lv_chordia")

    manifest = tmp_path / "manifest_5.csv"
    manifest.write_text(
        "\n".join(
            [
                "path,key_true,camelot_true,bpm_true,energy_true,source,notes",
                f"{fixtures_dir / 'prog_am_120.wav'},A minor,8A,120,,synthetic,am",
                f"{fixtures_dir / 'prog_c_128.wav'},C major,8B,128,,synthetic,c",
                f"{fixtures_dir / 'prog_fsm_124.wav'},F# minor,11A,124,,synthetic,fsm",
                f"{fixtures_dir / 'click128.wav'},,,128,,synthetic,click128",
                f"{fixtures_dir / 'click90.wav'},,,90,,synthetic,click90",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = run_bench(db_conn, cfg, manifest)
    assert result["n"] == 5
    assert result["missing"] == 0
    assert set(result["key"].keys()) == {"exact", "mirex"}
    assert set(result["bpm"].keys()) == {"within2pct", "octave_errors"}
    assert set(result["energy"].keys()) == {"spearman"}
    assert set(result["cues"].keys()) == {"on_downbeat", "mean_count"}
    assert len(result["rows"]) == 5

    assert result["key"]["exact"] == pytest.approx(1.0)
    assert result["key"]["mirex"] == pytest.approx(1.0)
    assert result["bpm"]["within2pct"] == pytest.approx(1.0)
    assert result["bpm"]["octave_errors"] == 0
    assert result["cues"]["on_downbeat"] == pytest.approx(1.0)

    md = markdown(result)
    assert "| Key exact |" in md
    assert "100.0%" in md
