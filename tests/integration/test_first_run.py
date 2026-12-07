"""First run with no subcommand: a state, a sentence, and the next command.

An empty library is a normal state. It must not crash, must not render silence, and must not
pretend there is music — it says what it has and what to do next.
"""

from __future__ import annotations

import pytest

from djset.cli import main
from djset.store import db
from tests.mixlib import seed_library


@pytest.fixture()
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "lib.db"  # the name seed_library creates
    monkeypatch.setenv("DJSET_DB", str(path))
    return path


def test_no_store_yet_names_the_path_and_the_first_command(db_path, capsys) -> None:
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "No library yet at" in out
    assert "djset db init" in out
    assert "djset scan" in out


def test_an_empty_store_is_a_state_not_an_error(db_path, capsys) -> None:
    db.init_db(db_path)
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "is empty" in out
    assert "djset scan" in out
    assert "Traceback" not in out


def test_a_populated_store_reports_counts_and_the_next_step(db_path, fixtures_dir, capsys) -> None:
    seed_library(db_path.parent, fixtures_dir, ["prog_am_120.wav", "prog_c_128.wav"])
    assert db_path.exists()
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "2 tracks" in out
    assert "djset sequence" in out


def test_a_corrupt_store_is_reported_not_traced(db_path, capsys) -> None:
    db_path.write_bytes(b"not a database")
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "could not be read" in out
    assert "Traceback" not in out
