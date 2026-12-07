from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator

import pytest

from djset.cli import main as cli_main
from djset.config import Config
from djset.store import db


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    """Return the path to tests/fixtures, generating the audio if it is not there.

    The WAV fixtures are synthesised, not committed: AGENTS.md forbids committing audio, and a
    suite that only runs on the machine where the files happened to be left behind is not a
    suite. `make_fixtures` is deterministic, so a fresh clone produces the same samples.
    """
    import subprocess
    import sys

    path = Path(__file__).resolve().parent / "fixtures"
    if not (path / "prog_am_120.wav").exists():
        subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parent / "make_fixtures.py")],
            check=True,
            capture_output=True,
        )
    return path


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """Return an isolated temporary SQLite database path."""
    return tmp_path / "library.db"


@pytest.fixture
def cfg(tmp_path: Path, db_path: Path) -> Config:
    """Return a Config isolated to tmp_path for DB and models directory."""
    return Config.resolve(db_path=db_path, models_dir=tmp_path / "models")


@pytest.fixture
def db_conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Initialize a temporary SQLite DB and yield an open connection."""
    db.init_db(db_path)
    conn = db.connect(db_path)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def run_cli(
    db_path: Path,
    cfg: Config,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    """Return a helper run_cli(args) -> (exit_code, parsed_json) using isolated DB/models."""
    monkeypatch.setenv("DJSET_DB", str(db_path))
    monkeypatch.setenv("DJSET_MODELS_DIR", str(cfg.models_dir))

    def _run(args: list[str]) -> tuple[int, Any]:
        capsys.readouterr()
        code = cli_main(list(args))
        captured = capsys.readouterr()
        out = captured.out.strip()
        if "--json" in args:
            assert out, f"Expected JSON stdout for args={args!r}, stderr={captured.err!r}"
            return code, json.loads(out)
        if out:
            try:
                return code, json.loads(out)
            except json.JSONDecodeError:
                return code, None
        return code, None

    return _run
