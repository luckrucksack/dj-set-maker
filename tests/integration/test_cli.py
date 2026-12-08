from __future__ import annotations

import io
import os
from pathlib import Path
import shutil
import sqlite3

import pytest

from djset.analyze import models as models_mod
from djset.config import Config
from djset.store import db, queries

_ENVELOPE_KEYS = {
    "ok",
    "command",
    "cli_version",
    "schema_version",
    "data",
    "warnings",
    "errors",
}


def test_json_envelope_shape(
    tmp_path: Path,
    fixtures_dir: Path,
    run_cli,
) -> None:
    """Test 23: every command with --json emits the standard envelope keys."""
    pytest.importorskip("torch")
    pytest.importorskip("beat_this")
    pytest.importorskip("lv_chordia")

    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    wav_dst = lib_dir / "prog_am_120.wav"
    shutil.copy2(fixtures_dir / "prog_am_120.wav", wav_dst)

    manifest = tmp_path / "manifest.csv"
    manifest.write_text(
        "path,key_true,camelot_true,bpm_true,energy_true,source,notes\n"
        f"{wav_dst},A minor,8A,120,,synthetic,envelope test\n",
        encoding="utf-8",
    )

    code, payload = run_cli(["db", "init", "--json"])
    assert code == 0 and set(payload.keys()) == _ENVELOPE_KEYS and payload["ok"] is True

    code, payload = run_cli(["db", "info", "--json"])
    assert code == 0 and set(payload.keys()) == _ENVELOPE_KEYS and payload["ok"] is True

    code, payload = run_cli(["scan", str(lib_dir), "--json"])
    assert code == 0 and set(payload.keys()) == _ENVELOPE_KEYS and payload["ok"] is True
    track_id = payload["data"]["tracks"][0]["track_id"]

    code, payload = run_cli(["analyze", "--all", "--json"])
    assert code == 0 and set(payload.keys()) == _ENVELOPE_KEYS and payload["ok"] is True

    code, payload = run_cli(["show", track_id, "--json"])
    assert code == 0 and set(payload.keys()) == _ENVELOPE_KEYS and payload["ok"] is True

    code, payload = run_cli(["models", "list", "--json"])
    assert code == 0 and set(payload.keys()) == _ENVELOPE_KEYS and payload["ok"] is True

    code, payload = run_cli(["models", "fetch", "skey", "--json"])
    assert code == 1 and set(payload.keys()) == _ENVELOPE_KEYS and payload["ok"] is False

    code, payload = run_cli(["bench", "run", "--manifest", str(manifest), "--json"])
    assert code == 0 and set(payload.keys()) == _ENVELOPE_KEYS and payload["ok"] is True

    code, payload = run_cli(["bench", "report", "latest", "--json"])
    assert code == 0 and set(payload.keys()) == _ENVELOPE_KEYS and payload["ok"] is True


def test_db_init_creates_schema(db_path: Path, run_cli) -> None:
    """Test 24: db init creates the v2 tables and records the current schema version."""
    code, payload = run_cli(["db", "init", "--json"])
    assert code == 0
    assert payload["ok"] is True
    assert payload["data"]["schema_version"] == db.SCHEMA_VERSION

    conn = db.connect(db_path)
    try:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        views = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'view'"
            ).fetchall()
        }
        assert {
            "schema_meta",
            "recording",
            "asset",
            "release",
            "release_track",
            "recording_relation",
            "identity_evidence",
            "attribute",
            "v_attribute_resolved",
            "analysis_run",
            "job",
            "library_stats",
            "cue",
            "model_licence",
            "mix_set",
            "mix_set_item",
            "mix_project",
            "mix_transition",
            "render",
        }.issubset(tables | views)
        ver = conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()["value"]
        assert ver == str(db.SCHEMA_VERSION)
    finally:
        conn.close()


def test_scan_three_formats(
    tmp_path: Path,
    fixtures_dir: Path,
    db_path: Path,
    run_cli,
) -> None:
    """Test 25: scanning 3 audio formats records 3 tracks with accurate format."""
    lib_dir = tmp_path / "three_formats"
    lib_dir.mkdir()
    shutil.copy2(fixtures_dir / "prog_am_120.wav", lib_dir / "prog_am_120.wav")
    shutil.copy2(fixtures_dir / "click128.mp3", lib_dir / "click128.mp3")
    shutil.copy2(fixtures_dir / "a_minor.flac", lib_dir / "a_minor.flac")

    assert run_cli(["db", "init", "--json"])[0] == 0
    code, payload = run_cli(["scan", str(lib_dir), "--json"])
    assert code == 0
    assert payload["data"]["added"] == 3

    conn = db.connect(db_path)
    try:
        tracks = queries.list_tracks(conn)
        assert len(tracks) == 3
        by_name = {t.path.name: t.format for t in tracks}
        assert by_name == {
            "prog_am_120.wav": "wav",
            "click128.mp3": "mp3",
            "a_minor.flac": "flac",
        }
    finally:
        conn.close()


def test_scan_ignores_unsupported(
    tmp_path: Path,
    fixtures_dir: Path,
    db_path: Path,
    run_cli,
) -> None:
    """Test 26: .txt file is ignored, unsupported==1, and no track row is created for it."""
    lib_dir = tmp_path / "with_txt"
    lib_dir.mkdir()
    shutil.copy2(fixtures_dir / "prog_am_120.wav", lib_dir / "prog_am_120.wav")
    shutil.copy2(fixtures_dir / "notes.txt", lib_dir / "notes.txt")

    assert run_cli(["db", "init", "--json"])[0] == 0
    code, payload = run_cli(["scan", str(lib_dir), "--json"])
    assert code == 0
    assert payload["data"]["added"] == 1
    assert payload["data"]["unsupported"] == 1

    conn = db.connect(db_path)
    try:
        tracks = queries.list_tracks(conn)
        assert len(tracks) == 1
        assert tracks[0].path.name == "prog_am_120.wav"
    finally:
        conn.close()


def test_scan_idempotent(
    tmp_path: Path,
    fixtures_dir: Path,
    run_cli,
) -> None:
    """Test 27: second scan of unchanged directory yields added==0."""
    lib_dir = tmp_path / "idempotent"
    lib_dir.mkdir()
    shutil.copy2(fixtures_dir / "prog_am_120.wav", lib_dir / "prog_am_120.wav")

    assert run_cli(["db", "init", "--json"])[0] == 0
    code1, p1 = run_cli(["scan", str(lib_dir), "--json"])
    assert code1 == 0 and p1["data"]["added"] == 1

    code2, p2 = run_cli(["scan", str(lib_dir), "--json"])
    assert code2 == 0
    assert p2["data"]["added"] == 0
    assert p2["data"]["updated"] == 0
    assert p2["data"]["skipped"] == 1


def test_scan_detects_mtime_change(
    tmp_path: Path,
    fixtures_dir: Path,
    db_path: Path,
    run_cli,
) -> None:
    """Test 28: touching a file triggers updated==1 while keeping stored attributes."""
    lib_dir = tmp_path / "mtime_test"
    lib_dir.mkdir()
    target = lib_dir / "prog_am_120.wav"
    shutil.copy2(fixtures_dir / "prog_am_120.wav", target)

    assert run_cli(["db", "init", "--json"])[0] == 0
    code1, p1 = run_cli(["scan", str(lib_dir), "--json"])
    assert code1 == 0 and p1["data"]["added"] == 1
    tid = p1["data"]["tracks"][0]["track_id"]

    # Populate probe attributes on the track before touching mtime.
    code_an, _ = run_cli(["analyze", tid, "--analyzer", "probe", "--json"])
    assert code_an == 0

    stat = target.stat()
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))

    code2, p2 = run_cli(["scan", str(lib_dir), "--json"])
    assert code2 == 0
    assert p2["data"]["updated"] == 1
    assert p2["data"]["added"] == 0

    conn = db.connect(db_path)
    try:
        attrs = queries.get_attributes(conn, tid)
        assert "duration_s" in attrs
        assert "format" in attrs
    finally:
        conn.close()


def test_licence_gate_refuses(cfg: Config, run_cli) -> None:
    """Test 34: models fetch skey without --accept-licence exits 1 and leaves models/ empty."""
    assert run_cli(["db", "init", "--json"])[0] == 0
    code, payload = run_cli(["models", "fetch", "skey", "--json"])
    assert code == 1
    assert payload["ok"] is False
    assert payload["errors"][0]["code"] == "licence-not-accepted"
    assert not cfg.models_dir.exists() or list(cfg.models_dir.iterdir()) == []


def test_licence_gate_records(
    cfg: Config,
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli,
) -> None:
    """Test 35: models fetch skey --accept-licence records verbatim clause in model_licence."""
    assert run_cli(["db", "init", "--json"])[0] == 0

    class _FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=60: _FakeResponse(b"fake-skey-weights"),
    )

    code, payload = run_cli(["models", "fetch", "skey", "--accept-licence", "--json"])
    assert code == 0
    assert payload["ok"] is True
    assert payload["data"]["accepted"] is True

    conn = db.connect(db_path)
    try:
        licences = queries.get_model_licences(conn)
        assert "skey" in licences
        assert licences["skey"]["clause"] == models_mod.MODELS["skey"]["clause"]
        assert (cfg.models_dir / "skey.pt").is_file()
    finally:
        conn.close()


def test_skey_not_default(
    tmp_path: Path,
    fixtures_dir: Path,
    run_cli,
) -> None:
    """Test 36: key source ends in chord_profile or chroma_profile unless S-KEY accepted."""
    pytest.importorskip("torch")
    pytest.importorskip("beat_this")
    pytest.importorskip("lv_chordia")

    lib_dir = tmp_path / "skey_check"
    lib_dir.mkdir()
    shutil.copy2(fixtures_dir / "prog_am_120.wav", lib_dir / "prog_am_120.wav")

    assert run_cli(["db", "init", "--json"])[0] == 0
    _, scan_payload = run_cli(["scan", str(lib_dir), "--json"])
    tid = scan_payload["data"]["tracks"][0]["track_id"]

    assert run_cli(["analyze", tid, "--json"])[0] == 0
    code, show_payload = run_cli(["show", tid, "--json"])
    assert code == 0
    key_source = show_payload["data"]["attrs"]["key"]["source"]
    assert key_source.endswith(("chord_profile", "chroma_profile"))


def test_show_json_roundtrip(
    tmp_path: Path,
    fixtures_dir: Path,
    db_path: Path,
    run_cli,
) -> None:
    """Test 37: show --json attrs and cues match stored DB rows exactly."""
    pytest.importorskip("torch")
    pytest.importorskip("beat_this")
    pytest.importorskip("lv_chordia")

    lib_dir = tmp_path / "roundtrip"
    lib_dir.mkdir()
    shutil.copy2(fixtures_dir / "prog_am_120.wav", lib_dir / "prog_am_120.wav")

    assert run_cli(["db", "init", "--json"])[0] == 0
    _, scan_payload = run_cli(["scan", str(lib_dir), "--json"])
    tid = scan_payload["data"]["tracks"][0]["track_id"]
    assert run_cli(["analyze", tid, "--json"])[0] == 0

    code, show_payload = run_cli(["show", tid, "--json"])
    assert code == 0
    shown_attrs = show_payload["data"]["attrs"]
    shown_cues = show_payload["data"]["cues"]

    conn = db.connect(db_path)
    try:
        db_attrs = queries.get_attributes(conn, tid)
        db_cues = queries.get_cues(conn, tid)
    finally:
        conn.close()

    assert set(shown_attrs.keys()) == set(db_attrs.keys())
    for name, attr in db_attrs.items():
        assert shown_attrs[name] == {
            "value": attr.value,
            "provenance": attr.provenance.value,
            "source": attr.source,
            "confidence": attr.confidence,
        }
    assert shown_cues == db_cues


# --------------------------------------------------- global options before the loop finder


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["loops"], 0),
        (["loops", "--all"], 0),
        (["--db", "x.db", "loops"], 2),
        (["--db=x.db", "loops"], 1),
        (["--json", "loops", "--all"], 1),
        (["scan", "some/dir"], 0),
        (["--help"], None),
        ([], None),
    ],
)
def test_command_index_finds_the_command_word(argv: list[str], expected: int | None) -> None:
    """`--db path loops` must find `loops`, and must not mistake a path for the command."""
    from djset.cli import _command_index

    assert _command_index(argv) == expected


def test_a_global_option_before_loops_still_reaches_the_loop_finder(tmp_path: Path, capsys) -> None:
    """Regression: `djset --db x loops --all` used to die in argparse with 'unrecognized arguments'."""
    from djset.cli import main

    db_path = tmp_path / "proj.db"
    assert main(["db", "init", "--db", str(db_path)]) == 0
    capsys.readouterr()

    code = main(["--db", str(db_path), "loops", "--all"])
    printed = capsys.readouterr()
    text = printed.out + printed.err

    assert "unrecognized arguments" not in text, text
    # The finder's own refusal, not argparse's: the delegation happened.
    assert "beat grid" in text or "TRACK_ID" in text, text
    assert code != 0
