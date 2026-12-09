"""Proof runs delete themselves — including when they fail, which is when they leak.

The failure this file exists for: ``bench/real_proof.py`` rendered into ``/tmp/djset-proof``
and left it there, and five forgotten runs reached 2.69 GB. So the tests are about the two
moments that actually cost disk — the normal exit and the raised exception — plus the two
ways a cleanup goes wrong instead of right: it deletes a run somebody protected, or a symlink
inside the root turns it into a deletion outside the root.

Sizes are checked with real files written to ``tmp_path``, not with mocks: the whole point of
``os.lstat`` here is behaviour, and a mock would only prove the mock.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from djset import proofs
from djset.cli import main as cli_main


def write(path: Path, size: int = 4096) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def test_run_directory_is_created_then_removed(tmp_path, capsys):
    with proofs.ProofRun("real-proof", root=tmp_path) as run:
        assert run.path is not None and run.path.is_dir()
        assert run.path.parent == tmp_path
        assert run.path.name.endswith("-real-proof")
        write(run.path / "mix.wav24", 8192)
        created = run.path

    assert not created.exists(), "the run directory outlived the proof"
    out = capsys.readouterr().out
    assert "released" in out and "8.0 KB" in out


def test_exception_still_removes_the_run(tmp_path):
    created: Path | None = None
    with pytest.raises(RuntimeError, match="render died"):
        with proofs.ProofRun("crash", root=tmp_path) as run:
            created = run.path
            write(run.path / "half.wav", 4096)
            raise RuntimeError("render died")

    assert created is not None and not created.exists(), "a crashed proof leaked its renders"


def test_keep_preserves_the_run(tmp_path, capsys):
    with proofs.ProofRun("listening", keep=True, keep_reason="A/B for Chris", root=tmp_path) as run:
        write(run.path / "mix.wav", 4096)
        kept = run.path

    assert kept.is_dir(), "keep=True was asked for and the directory was deleted anyway"
    assert (kept / "mix.wav").exists()
    out = capsys.readouterr().out
    assert "kept" in out and "A/B for Chris" in out


def test_env_flag_preserves_the_run(tmp_path, monkeypatch):
    monkeypatch.setenv(proofs.ENV_KEEP, "1")
    with proofs.ProofRun("env", root=tmp_path) as run:
        kept = run.path
    assert kept.is_dir()

    monkeypatch.setenv(proofs.ENV_KEEP, "0")
    with proofs.ProofRun("env-off", root=tmp_path) as run:
        dropped = run.path
    assert not dropped.exists(), "DJSET_KEEP_PROOFS=0 must mean delete"


def test_size_never_follows_a_symlink(tmp_path):
    outside = write(tmp_path / "outside" / "big.bin", 65536)
    with proofs.ProofRun("sized", keep=True, root=tmp_path / "root") as run:
        write(run.path / "mix.wav", 1024)
        os.symlink(outside, run.path / "link-to-outside")

    assert proofs.dir_bytes(run.path) == 1024, "the measurement walked out of the tree"
    assert outside.exists()


def test_list_runs_reports_newest_first(tmp_path):
    old = tmp_path / "20200101T000000Z-old"
    new = tmp_path / "20260101T000000Z-new"
    write(old / "a.wav", 1024)
    write(new / "b.wav", 2048)
    os.utime(old, (1_600_000_000, 1_600_000_000))

    runs = proofs.list_runs(tmp_path)

    assert [p.name for p, _, _ in runs] == [new.name, old.name]
    assert [size for _, size, _ in runs] == [2048, 1024]
    assert runs[0][2] < runs[1][2], "age_hours must increase as runs get older"


def test_purge_removes_an_old_run_but_spares_a_protected_one(tmp_path):
    doomed = tmp_path / "20200101T000000Z-doomed"
    spared = tmp_path / "20200101T000000Z-spared"
    write(doomed / "mix.wav", 4096)
    write(spared / "mix.wav", 2048)

    result = proofs.purge_runs(tmp_path, protect=[spared])

    assert result["removed"] == [str(doomed)]
    assert result["bytes"] == 4096
    assert [row["reason"] for row in result["skipped"]] == ["protected"]
    assert not doomed.exists() and spared.exists()


def test_purge_refuses_a_path_that_resolves_outside_the_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    precious = write(tmp_path / "precious" / "keeper.wav", 4096)
    os.symlink(tmp_path / "precious", root / "looks-like-a-run")

    result = proofs.purge_runs(root)

    assert result["removed"] == []
    assert result["skipped"] == [
        {"path": str(root / "looks-like-a-run"), "reason": "resolves outside the root"}
    ]
    assert precious.exists(), "purge followed a symlink out of the root"


def test_purge_honours_the_age_threshold_and_dry_run(tmp_path):
    fresh = tmp_path / "20260101T000000Z-fresh"
    write(fresh / "mix.wav", 4096)

    dry = proofs.purge_runs(tmp_path, dry_run=True)
    assert dry["removed"] == [str(fresh)] and dry["bytes"] == 4096 and dry["dry_run"] is True
    assert fresh.exists(), "a dry run deleted something"

    young = proofs.purge_runs(tmp_path, older_than_hours=24)
    assert young["removed"] == []
    assert "younger than 24h" in young["skipped"][0]["reason"]

    real = proofs.purge_runs(tmp_path)
    assert real["removed"] == [str(fresh)] and not fresh.exists()


def test_cli_lists_and_purges_through_the_environment_root(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(proofs.ENV_ROOT, str(tmp_path))
    write(tmp_path / "20260101T000000Z-kept" / "mix.flac24", 4096)

    assert cli_main(["proofs", "list"]) == 0
    listed = capsys.readouterr().out
    assert "proof runs under" in listed and "4.0 KB" in listed

    assert cli_main(["proofs", "purge", "--dry-run"]) == 0
    assert "would remove 1" in capsys.readouterr().out
    assert (tmp_path / "20260101T000000Z-kept").exists()

    assert cli_main(["proofs", "purge"]) == 0
    assert "removed 1" in capsys.readouterr().out
    assert not (tmp_path / "20260101T000000Z-kept").exists()
