from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from djset.analyze.base import params_hash
from djset.analyze.energy import ENERGY_WEIGHTS, EnergyAnalyzer
from djset.errors import SchemaVersionMismatch
from djset.ingest.probe import content_hash
from djset.store import db


def test_content_hash_deterministic(tmp_path: Path) -> None:
    """Test 18: same file twice yields same hash; 1-byte change yields different hash."""
    target = tmp_path / "sample.bin"
    payload = bytearray(b"djset-audio-payload-0123456789")
    target.write_bytes(payload)

    h1 = content_hash(target)
    h2 = content_hash(target)
    assert h1 == h2

    payload[5] ^= 0xFF
    target.write_bytes(payload)
    h3 = content_hash(target)
    assert h3 != h1


def test_params_hash_changes_with_weights(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test 19: mutating ENERGY_WEIGHTS changes params_hash."""
    h1 = params_hash(EnergyAnalyzer.params)
    monkeypatch.setitem(ENERGY_WEIGHTS, "lufs", 0.35)
    h2 = params_hash(EnergyAnalyzer.params)
    assert h2 != h1


def test_schema_version_mismatch(
    db_conn: sqlite3.Connection,
    run_cli,
) -> None:
    """Test 20: an unknown schema_version raises SchemaVersionMismatch and the CLI exits 3.

    A version far above anything the code knows is used, so this test does not need editing
    every time the schema advances.
    """
    db_conn.execute(
        "UPDATE schema_meta SET value = '999' WHERE key = 'schema_version'"
    )
    db_conn.commit()

    with pytest.raises(SchemaVersionMismatch) as exc_info:
        db.check_schema(db_conn)
    assert exc_info.value.exit_code == 3

    code, payload = run_cli(["db", "info", "--json"])
    assert code == 3
    assert payload is not None
    assert payload["ok"] is False
    assert payload["errors"][0]["code"] == "schema-version"
