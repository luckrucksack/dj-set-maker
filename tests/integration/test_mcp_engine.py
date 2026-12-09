"""The engine surface, exercised against a real store.

Every assertion here reads back from SQLite or from the files the renderer wrote. Nothing is
mocked, because the whole point of the surface is that the tutor's answers are database
answers — a mock would prove the mock.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from djset.mcp import engine
from djset.store import db, queries
from djset.types import Attribute, Provenance
from tests.mixlib import seed_library


@pytest.fixture()
def state(tmp_path, monkeypatch):
    """Keep proposals, snapshots and job state out of the real ~/.local/share/djset."""
    d = tmp_path / "state"
    d.mkdir()
    monkeypatch.setattr(engine, "STATE_DIR", d)
    return d


@pytest.fixture()
def store(tmp_path, fixtures_dir, state):
    conn, cands = seed_library(
        tmp_path / "lib", fixtures_dir, ["prog_am_120.wav", "prog_fsm_124.wav", "prog_c_128.wav"]
    )
    return conn, cands


# --------------------------------------------------------------- empty library is a state


def test_stats_on_an_empty_store_returns_zeros_not_an_error(tmp_path) -> None:
    db.init_db(tmp_path / "empty.db")
    conn = db.connect(tmp_path / "empty.db")
    result = engine.library_stats(conn)
    assert result["ok"] is True
    assert result["data"]["tracks"] == 0
    assert result["data"]["empty"] is True
    assert result["data"]["hours"] == 0.0


def test_a_missing_store_says_what_to_do(tmp_path, state) -> None:
    conn, error = engine._store_or_error(tmp_path / "nope.db")
    assert conn is None
    assert error["ok"] is False
    assert error["error"]["code"] == "empty-library"
    assert "djset db init" in error["error"]["fix"]


def test_search_on_an_empty_store_is_empty_not_an_error(tmp_path) -> None:
    db.init_db(tmp_path / "empty.db")
    conn = db.connect(tmp_path / "empty.db")
    result = engine.library_search(conn)
    assert result["ok"] is True
    assert result["data"]["count"] == 0


# --------------------------------------------------------------- library


def test_search_filters_compose(store) -> None:
    conn, _ = store
    everything = engine.library_search(conn)
    assert everything["data"]["count"] == 3

    fast = engine.library_search(conn, bpm_min=123.0)
    assert fast["data"]["count"] == 2
    assert all(t["bpm"] >= 123.0 for t in fast["data"]["tracks"])

    narrowed = engine.library_search(conn, bpm_min=123.0, bpm_max=125.0)
    assert narrowed["data"]["count"] == 1

    assert engine.library_search(conn, text="zzzz")["data"]["count"] == 0


def test_search_rejects_an_inverted_range(store) -> None:
    conn, _ = store
    result = engine.library_search(conn, bpm_min=140, bpm_max=120)
    assert result["ok"] is False
    assert result["error"]["code"] == "bad-range"
    assert "Swap" in result["error"]["fix"]


# --------------------------------------------------------------- explain


def test_explain_returns_every_observation_and_the_criterion_that_decided(store) -> None:
    conn, cands = store
    rid = cands[0].recording_id

    # A second, disagreeing observation with lower confidence — the winner must still be the
    # higher-confidence one, and the answer must say confidence decided it.
    winner = queries.get_attributes(conn, rid)["bpm"]
    queries.upsert_attribute(
        conn,
        rid,
        Attribute(
            name="bpm",
            value=float(winner.value) + 3.0,
            provenance=Provenance.INFERRED,
            source="manual:0.0.1:guess",
            confidence=0.10,
            analyzer="manual",
        ),
    )

    result = engine.track_explain(conn, rid, "bpm")
    assert result["ok"] is True
    data = result["data"]
    assert data["value"] == winner.value
    assert data["disagreement"] is True
    assert len(data["observations"]) == 2
    assert {o["source"] for o in data["observations"]} == {winner.source, "manual:0.0.1:guess"}
    # The measured observation wins on provenance, which outranks confidence: the answer has
    # to say *which* rule decided, not merely report a number.
    assert data["decided_by"]["criterion"] == "provenance"


def test_explain_refuses_a_track_that_is_not_in_the_store(store) -> None:
    conn, _ = store
    result = engine.track_explain(conn, "no-such-recording", "bpm")
    assert result["ok"] is False
    assert result["error"]["code"] == "unknown-track"
    assert "library.search" in result["error"]["fix"]


def test_explain_lists_the_attributes_that_do_exist(store) -> None:
    conn, cands = store
    result = engine.track_explain(conn, cands[0].recording_id, "nonsense")
    assert result["ok"] is False
    assert result["error"]["code"] == "unknown-attribute"
    assert "bpm" in result["error"]["detail"]["known"]


# --------------------------------------------------------------- propose / apply


def test_sequence_is_only_a_proposal(store) -> None:
    conn, _ = store
    before = conn.execute("SELECT COUNT(*) FROM mix_project").fetchone()[0]
    result = engine.project_sequence(conn, mode="mood")
    assert result["ok"] is True
    assert result["data"]["applied"] is False
    assert result["data"]["proposal_id"]
    after = conn.execute("SELECT COUNT(*) FROM mix_project").fetchone()[0]
    assert after == before, "a proposal must not create a project"


def test_apply_creates_a_project_that_inspect_reads_back(store) -> None:
    conn, _ = store
    proposal = engine.project_sequence(conn, mode="mood", name="test set")
    applied = engine.project_apply(conn, proposal["data"]["proposal_id"])
    assert applied["ok"] is True
    project_id = applied["data"]["project_id"]

    inspected = engine.project_inspect(conn, project_id)
    assert inspected["ok"] is True
    assert len(inspected["data"]["tracks"]) == applied["data"]["tracks"]
    assert inspected["data"]["transitions"], "a 3-track set has transitions"
    assert inspected["data"]["tempo_map"], "the tempo map must be stored, not guessed"
    assert inspected["data"]["duration_s"] > 0


def test_applying_an_unknown_proposal_is_a_clean_error(store) -> None:
    conn, _ = store
    result = engine.project_apply(conn, "deadbeef")
    assert result["ok"] is False
    assert result["error"]["code"] == "unknown-proposal"


def test_transition_edit_proposes_then_applies(store) -> None:
    conn, _ = store
    proposal = engine.project_sequence(conn, mode="mood")
    project_id = engine.project_apply(conn, proposal["data"]["proposal_id"])["data"]["project_id"]

    before = engine.transition_inspect(conn, project_id, 0)["data"]
    edit = engine.transition_edit(conn, project_id, 0, kind="cut")
    assert edit["ok"] is True
    assert edit["data"]["diff"]["before"]["kind"] == before["kind"]
    # Still unchanged in the store.
    assert engine.transition_inspect(conn, project_id, 0)["data"]["kind"] == before["kind"]

    applied = engine.transition_apply(conn, edit["data"]["proposal_id"])
    assert applied["ok"] is True
    assert engine.transition_inspect(conn, project_id, 0)["data"]["kind"] == "cut"


def test_transition_edit_validates_the_kind_and_the_range(store) -> None:
    conn, _ = store
    proposal = engine.project_sequence(conn, mode="mood")
    project_id = engine.project_apply(conn, proposal["data"]["proposal_id"])["data"]["project_id"]

    bad_kind = engine.transition_edit(conn, project_id, 0, kind="teleport")
    assert bad_kind["ok"] is False
    assert bad_kind["error"]["code"] == "bad-kind"
    assert "cut" in bad_kind["error"]["fix"]

    bad_dur = engine.transition_edit(conn, project_id, 0, duration_bars=-2)
    assert bad_dur["ok"] is False
    assert bad_dur["error"]["code"] == "bad-duration"

    zero_blend = engine.transition_edit(conn, project_id, 0, kind="crossfade", duration_bars=0)
    assert zero_blend["ok"] is False
    assert zero_blend["error"]["code"] == "bad-duration"

    out_of_range = engine.transition_inspect(conn, project_id, 99)
    assert out_of_range["ok"] is False
    assert out_of_range["error"]["detail"]["valid"]["max"] == 1


def test_undo_restores_the_previous_transition(store) -> None:
    conn, _ = store
    proposal = engine.project_sequence(conn, mode="mood")
    project_id = engine.project_apply(conn, proposal["data"]["proposal_id"])["data"]["project_id"]
    original = engine.transition_inspect(conn, project_id, 0)["data"]["kind"]

    edit = engine.transition_edit(conn, project_id, 0, kind="cut")
    engine.transition_apply(conn, edit["data"]["proposal_id"])
    assert engine.transition_inspect(conn, project_id, 0)["data"]["kind"] == "cut"

    undone = engine.undo(conn, project_id)
    assert undone["ok"] is True
    assert engine.transition_inspect(conn, project_id, 0)["data"]["kind"] == original


def test_undo_without_a_snapshot_says_so(store) -> None:
    conn, _ = store
    result = engine.undo(conn, "no-such-project")
    assert result["ok"] is False
    assert result["error"]["code"] == "nothing-to-undo"


# --------------------------------------------------------------- render


def test_render_returns_a_job_and_status_reports_measurements(store, tmp_path) -> None:
    conn, _ = store
    proposal = engine.project_sequence(conn, mode="mood")
    project_id = engine.project_apply(conn, proposal["data"]["proposal_id"])["data"]["project_id"]

    started = engine.mix_render(conn, project_id, out=str(tmp_path / "out"), wait=True)
    assert started["ok"] is True
    job_id = started["data"]["job_id"]

    status = engine.render_status(job_id)
    assert status["ok"] is True
    assert status["data"]["state"] == "done"
    result = status["data"]["result"]
    assert result["duration_s"] > 0
    assert result["checksum"]
    assert result["true_peak_db"] <= 0.0
    assert result["clipped_samples"] == 0
    assert (tmp_path / "out" / "master.wav").exists()


def test_render_rejects_an_unknown_format(store) -> None:
    conn, _ = store
    proposal = engine.project_sequence(conn, mode="mood")
    project_id = engine.project_apply(conn, proposal["data"]["proposal_id"])["data"]["project_id"]
    result = engine.mix_render(conn, project_id, formats=["vinyl"])
    assert result["ok"] is False
    assert result["error"]["code"] == "bad-format"
    assert "wav24" in result["error"]["fix"]


def test_render_status_of_an_unknown_job(store) -> None:
    result = engine.render_status("nope")
    assert result["ok"] is False
    assert result["error"]["code"] == "unknown-job"


# --------------------------------------------------------------- live context


def test_context_push_rejects_a_track_that_is_not_in_the_store(store) -> None:
    conn, _ = store
    result = engine.context_push(conn, {"recording_id": "ghost"})
    assert result["ok"] is False
    assert result["error"]["code"] == "unknown-track"


def test_context_push_and_get_round_trip(store) -> None:
    conn, cands = store
    rid = cands[0].recording_id
    pushed = engine.context_push(conn, {"recording_id": rid, "cursor_beat": 12.5})
    assert pushed["ok"] is True
    got = engine.context_get()
    assert got["data"]["context"]["recording_id"] == rid
    assert got["data"]["context"]["cursor_beat"] == 12.5


# --------------------------------------------------------------- the MCP binding


def test_every_tool_is_registered_on_the_server() -> None:
    pytest.importorskip(
        "mcp", reason="the MCP SDK is not a declared dependency of this project yet"
    )
    from djset.mcp.server import server

    tools = asyncio.run(server.list_tools())
    names = {t.name for t in tools}
    expected = {
        "library_stats",
        "library_search",
        "track_explain",
        "project_list",
        "project_inspect",
        "project_sequence",
        "project_apply",
        "transition_inspect",
        "transition_edit",
        "transition_apply",
        "mix_render",
        "render_status",
        "undo",
        "proposals_list",
        "context_push",
        "context_get",
    }
    assert expected <= names


def test_tool_call_through_the_server_reaches_the_store(store, monkeypatch, tmp_path) -> None:
    """Not a mock: the tool is invoked through MCP and its answer is read back from SQLite."""
    pytest.importorskip(
        "mcp", reason="the MCP SDK is not a declared dependency of this project yet"
    )
    from djset.mcp import server as server_mod

    # The server runs tools on its own worker thread, so it must open its own connection:
    # SQLite objects cannot cross threads. That is the real call path, not a shortcut.
    db_path = tmp_path / "lib" / "lib.db"
    assert db_path.exists()
    monkeypatch.setattr(server_mod, "_conn", lambda: (engine.open_store(db_path), None))
    result = asyncio.run(server_mod.server.call_tool("library_stats", {}))
    payload = json.loads(result.content[0].text)
    assert payload["ok"] is True
    assert payload["data"]["tracks"] == 3


# --------------------------------------------------------------- tempo is not exact, and says so


def test_explain_on_bpm_reports_the_coarse_grid_value_beside_the_tempo(store) -> None:
    """The tempo comes off a 20 ms beat grid. A tutor that quotes it as exact is lying.

    52 of 55 real tracks sat on that lattice; joydivision-lwtua read 150.000 against 146.81
    from its own grid. The surface must carry both numbers and label which is which.
    """
    conn, cands = store
    rid = cands[0].recording_id

    result = engine.track_explain(conn, rid, "bpm")
    assert result["ok"] is True
    data = result["data"]
    resolution = data["resolution"]
    assert resolution is not None, "bpm must carry its resolution"
    assert resolution["grid_step_ms"] == 20.0
    assert resolution["coarse_value"] is not None
    assert "do not quote this" in resolution["coarse_label"]
    assert resolution["reported_resolution_ms"] is not None
    assert resolution["reported_resolution_cents"] is not None
    # The refined tempo is known to a few cents, not to an exact-looking decimal.
    assert resolution["reported_resolution_cents"] < 10.0
    # And the two are not the same number dressed twice: one is the lattice, one is the fit.
    assert resolution["reported_minus_coarse_cents"] is not None


def test_explain_on_a_non_tempo_attribute_has_no_resolution_block(store) -> None:
    conn, cands = store
    result = engine.track_explain(conn, cands[0].recording_id, "camelot")
    assert result["ok"] is True
    assert result["data"]["resolution"] is None


def test_search_rows_carry_the_coarse_tempo_too(store) -> None:
    """Anything that filters or displays by bpm gets the caveat with the number."""
    conn, _ = store
    rows = engine.library_search(conn)["data"]["tracks"]
    assert rows
    for row in rows:
        if row["bpm"] is None:
            continue
        assert "bpm_coarse" in row
        assert "bpm_resolution_cents" in row
        if row["bpm_coarse"] is not None:
            # Same tempo to within a few cents — they describe one track, not two.
            assert abs(row["bpm"] - row["bpm_coarse"]) / row["bpm_coarse"] < 0.05
