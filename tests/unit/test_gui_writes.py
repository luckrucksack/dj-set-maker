"""The console's write paths, without a server or a speaker.

These tests exist because the GUI is allowed to *drive* the project but never to have its own
opinion about how the project stores things. So each test points at the same functions the CLI
uses and checks the file on disk, not the return value: the ledger must grow by exactly one
line with the same schema as the line before it, and the earlier bytes must still be there.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from djset.gui import actions, data
from djset.store import db

EXISTING = {
    "schema": 1,
    "kind": "keep",
    "lead": "goodbye-horses",
    "bed": "tricky-hell",
    "at": "2026-12-07T10:01:15+00:00",
    "why": "Holy shit goodbye horses vs Hell sounds amazing! Keeper! Fuck yeah!",
    "meta": {"slot": "08"},
}


@pytest.fixture()
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A private data root, so nothing here can touch his real ledger or library."""
    ledger = tmp_path / "taste" / "ledger.jsonl"
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps(EXISTING, sort_keys=True) + "\n")

    monkeypatch.setattr(data, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(data, "LEDGER", ledger)
    monkeypatch.setattr(data, "CATALOG_DB", tmp_path / "library" / "catalog.db")
    monkeypatch.setattr(data, "PROJECT_DB", tmp_path / "library.db")
    monkeypatch.setattr(data, "PEAK_CACHE", tmp_path / "gui" / "peaks")
    return tmp_path


def _project(root: Path) -> Path:
    path = root / "library.db"
    db.init_db(path)
    conn = sqlite3.connect(path)
    order = [
        {"title": "bauhaus-bela", "bpm": 120.0, "camelot": "8A", "energy": 0.4, "start_beat": 0},
        {"title": "tricky-hell", "bpm": 124.0, "camelot": "9A", "energy": 0.6, "start_beat": 192},
    ]
    now = "2026-12-11T00:00:00+00:00"
    with conn:
        conn.execute(
            "INSERT INTO mix_project (project_id, name, order_json, master_tempo, transition_bars,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            ("p1", "a test set", json.dumps(order), 122.0, 8.0, now, now),
        )
        conn.execute(
            "INSERT INTO mix_transition (transition_id, project_id, from_index, to_index, start_bar,"
            " length_bars, duration_bars, kind, curve, params_json, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("t1", "p1", 0, 1, 48.0, 8.0, 8.0, "crossfade", "crossfade", "{}", now),
        )
    conn.close()
    return path


# ------------------------------------------------------------------- verdicts


def test_verdict_appends_one_line_and_leaves_the_rest_alone(root: Path) -> None:
    before = (root / "taste" / "ledger.jsonl").read_bytes()
    out = actions.verdict(kind="keep", lead="blondie-heart-glass", bed="tricky-hell", why="it lands")

    after = (root / "taste" / "ledger.jsonl").read_bytes()
    assert after.startswith(before), "the earlier bytes must be untouched — append-only means append-only"
    assert out["recorded_as"] == "keep"
    assert out["counts"]["keep"] == 2, "the fixture line is a keep; the new one makes two"

    lines = [json.loads(line) for line in after.decode().splitlines() if line.strip()]
    assert len(lines) == 2
    new = lines[-1]
    # Same schema as a CLI line: every required field, and nothing the reader does not know.
    # `meta` is optional and omitted when empty, which is the schema's own behaviour, not a gap.
    assert {"schema", "kind", "lead", "bed", "at"} <= set(new)
    assert set(new) <= set(lines[0]), "a GUI verdict must not introduce a field the CLI never writes"
    assert new["kind"] == "keep"
    assert new["lead"] == "blondie-heart-glass"
    assert new["why"] == "it lands"
    assert new["schema"] == 1


def test_potential_is_recorded_as_shown_not_invented(root: Path) -> None:
    out = actions.verdict(kind="potential", lead="a", bed="b")
    assert out["recorded_as"] == "shown"
    last = json.loads((root / "taste" / "ledger.jsonl").read_text().splitlines()[-1])
    assert last["kind"] == "shown", "the ledger has two verdicts and a shown; it has no 'potential'"


def test_unknown_verdict_is_refused(root: Path) -> None:
    with pytest.raises(ValueError, match="unknown verdict"):
        actions.verdict(kind="maybe", lead="a", bed="b")


def test_a_verdict_needs_both_sides(root: Path) -> None:
    with pytest.raises(ValueError):
        actions.verdict(kind="keep", lead="only-one", bed="")


# -------------------------------------------------------------------- sessions


def test_tempo_edit_lands_in_the_project_store(root: Path) -> None:
    _project(root)
    out = actions.session_edit(project_id="p1", op="tempo", master_tempo=124.5)
    assert out["session"]["master_tempo"] == 124.5
    conn = sqlite3.connect(root / "library.db")
    got = conn.execute("SELECT master_tempo FROM mix_project WHERE project_id='p1'").fetchone()[0]
    conn.close()
    assert got == 124.5, "the GUI must write the real store, not a copy of it"


def test_tempo_outside_the_range_is_refused(root: Path) -> None:
    _project(root)
    with pytest.raises(ValueError, match="between 20 and 400"):
        actions.session_edit(project_id="p1", op="tempo", master_tempo=900.0)


def test_junction_length_recomputes_start_bar_from_the_snapshot(root: Path) -> None:
    _project(root)
    actions.session_edit(project_id="p1", op="transition", from_index=0, length_bars=4.0)
    conn = sqlite3.connect(root / "library.db")
    row = conn.execute(
        "SELECT start_bar, length_bars, duration_bars FROM mix_transition WHERE from_index=0"
    ).fetchone()
    conn.close()
    # the second placement starts at beat 192, so bar 48 — not a number this code invented
    assert row == (48.0, 4.0, 4.0)


def test_junction_kind_is_checked_against_the_schema(root: Path) -> None:
    _project(root)
    actions.session_edit(project_id="p1", op="transition_kind", from_index=0, kind="filter")
    conn = sqlite3.connect(root / "library.db")
    got = conn.execute("SELECT kind FROM mix_transition WHERE from_index=0").fetchone()[0]
    conn.close()
    assert got == "filter"
    with pytest.raises(ValueError, match="unknown transition kind"):
        actions.session_edit(project_id="p1", op="transition_kind", from_index=0, kind="wobble")


def test_unknown_project_is_an_error_not_an_empty_write(root: Path) -> None:
    _project(root)
    with pytest.raises(KeyError):
        actions.session_edit(project_id="nope", op="tempo", master_tempo=120.0)


# --------------------------------------------------------------- derived values


def test_camelot_neighbours_come_from_the_wheel() -> None:
    got = {(k["key"], k["why"]) for k in data.compatible("8A")}
    assert got == {("8A", "same"), ("7A", "adjacent"), ("9A", "adjacent"), ("8B", "relative")}


def test_the_wheel_wraps() -> None:
    got = {k["key"] for k in data.compatible("12B")}
    assert got == {"12B", "11B", "1B", "12A"}


def test_no_key_means_no_guesses() -> None:
    assert data.compatible("") == []
    assert data.compatible("unknown") == []


def test_a_render_token_cannot_walk_out_of_the_renders_directory(root: Path) -> None:
    assert actions.render_file("../ledger.jsonl") is None
    assert actions.render_file("sub/dir.wav") is None
    assert actions.render_file("/etc/passwd") is None
    assert actions.render_file("no-such-render.wav") is None


def test_display_name_splits_a_written_label() -> None:
    got = data.display_name("Herb Alpert — Whipped Cream")
    assert got["artist"] == "Herb Alpert"
    assert got["title"] == "Whipped Cream"
