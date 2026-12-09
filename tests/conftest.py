from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator

import pytest

from djset.cli import main as cli_main
from djset.config import Config
from djset.store import db


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Put the slow lane behind a marker so the inner loop can skip it.

    Measured on 2026-12-09 (``pytest --durations=30``): the suite's whole cost is real audio
    I/O — renders, encodes, tag writes — and it lives under ``tests/integration`` and
    ``tests/acceptance``. The six slowest single tests were 12–15 s each and all of them were
    integration; every unit file finished in well under a second.

    So the lane is drawn by directory, not by decorating forty tests one at a time. The marker
    is a *lane*, not a verdict on a test's worth: CI runs the full suite, and the full suite is
    the gate (``docs/software-survey-doctrine.md`` P3). ``pytest -m "not slow"`` is the loop you
    can afford to run on every edit.
    """
    for item in items:
        path = str(item.fspath)
        if "/integration/" in path or "/acceptance/" in path:
            item.add_marker(pytest.mark.slow)


@pytest.fixture(scope="session", autouse=True)
def _isolated_renders_index(tmp_path_factory: pytest.TempPathFactory):
    """Keep the machine-wide render slot registry out of the tests.

    The registry is one file for the whole machine, keyed by slot number, so a test that renders
    a slot writes into the *real* one unless told otherwise. That is exactly what happened: a
    pytest run registered "a", "b", "out", "p0" and "p1" into
    ~/Music/djset-mashups/renders.json, and the cleanup nearly took slot 05 with it.
    """
    import os

    path = tmp_path_factory.mktemp("renders-index") / "renders.json"
    previous = os.environ.get("DJSET_RENDERS_INDEX")
    os.environ["DJSET_RENDERS_INDEX"] = str(path)
    yield path
    if previous is None:
        os.environ.pop("DJSET_RENDERS_INDEX", None)
    else:
        os.environ["DJSET_RENDERS_INDEX"] = previous


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    """Return the path to tests/fixtures, generating the audio if it is not there.

    The WAV fixtures are synthesised, not committed: AGENTS.md forbids committing audio, and a
    suite that only runs on the machine where the files happened to be left behind is not a
    suite. `make_fixtures` is deterministic, so a fresh clone produces the same samples.

    The guard names the *derived* encodings too, not just the WAVs. Checking only for
    `prog_am_120.wav` meant a tree that had the WAVs but not the mp3/m4a/flac never rebuilt
    them, and four tests failed with `FileNotFoundError` in names that never mention fixtures.
    """
    import subprocess
    import sys

    path = Path(__file__).resolve().parent / "fixtures"
    required = ["prog_am_120.wav", "click128.mp3", "click128.m4a", "a_minor.flac"]
    if not all((path / name).exists() for name in required):
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parent / "make_fixtures.py")],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                "building the audio fixtures failed, so the suite cannot run:\n"
                f"{proc.stdout}\n{proc.stderr}"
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


@pytest.fixture(scope="session", autouse=True)
def _isolated_beds_index(tmp_path_factory: pytest.TempPathFactory):
    """Keep the machine-wide *bed* registry out of the tests, for the same reason as renders.

    `clean-bed` registers every bed it writes so a bed a published render was made from cannot be
    silently replaced. A test that cleans a bed writes into the real registry unless told
    otherwise, which would then refuse a real batch's bed for looking like a test fixture.
    """
    import os

    path = tmp_path_factory.mktemp("beds-index") / "beds.json"
    previous = os.environ.get("DJSET_BEDS_INDEX")
    os.environ["DJSET_BEDS_INDEX"] = str(path)
    yield path
    if previous is None:
        os.environ.pop("DJSET_BEDS_INDEX", None)
    else:
        os.environ["DJSET_BEDS_INDEX"] = previous
