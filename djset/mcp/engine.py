"""The engine surface. One API, driven by the CLI, the desktop shell and the tutor.

Every function here reads or writes the real store — there is no separate "assistant" copy of
the truth. The MCP server is a thin binding over these calls; so is the CLI. If a behaviour is
not in this module, the tutor cannot explain it, because the tutor only knows what it can query.

Mutating calls come in pairs: `*_propose` computes a change and stores it as a reviewable
proposal; `*_apply` performs it. Nothing changes on a proposal alone, so a caller (human or
model) can be shown exactly what would happen before it happens, and can refuse.

Errors are returned as data, never raised across the boundary:

    {"ok": false, "error": {"code": "...", "message": "...", "fix": "...", "detail": {...}}}

An MCP client is often a language model; "failed" is useless to it. Every error says what was
wrong, what the valid range was, and what to try instead.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from djset import __version__ as cli_version
from djset.mix import project as project_mod
from djset.mix.export import FORMATS, export_plan
from djset.mix.sequence import SequenceError, sequence as run_sequence
from djset.mix.transition import KINDS
from djset.mix.render import render as _render
from djset.mix.timeline import BeatGrid
from djset.store import db as db_mod
from djset.store import queries

DEFAULT_DB = Path.home() / ".local/share/djset/library.db"
STATE_DIR = Path.home() / ".local/share/djset"

# Ranking rule of v_attribute_resolved, in the order it is applied. Kept here as data so
# `track.explain` can say *which* criterion decided a winner instead of paraphrasing.
RANKING_RULE = [
    ("verification_status", "human_verified > machine_verified > unverified > disputed"),
    ("provenance", "measured > lookup > inferred"),
    ("confidence", "higher wins"),
    ("measured_at", "newer wins"),
    ("attr_id", "deterministic tie-break"),
]

_RENDER_JOBS: dict[str, dict[str, Any]] = {}
_JOB_LOCK = threading.Lock()


# --------------------------------------------------------------------------- errors


def err(code: str, message: str, fix: str | None = None, **detail: Any) -> dict:
    return {
        "ok": False,
        "error": {"code": code, "message": message, "fix": fix, "detail": detail or {}},
    }


def ok(data: Any) -> dict:
    return {"ok": True, "data": data, "cli_version": cli_version}


# --------------------------------------------------------------------------- store


def open_store(path: str | Path | None = None) -> sqlite3.Connection:
    """Open the library. A missing store is a state, not a crash — the caller gets a message."""
    p = Path(path) if path else Path(os.environ.get("DJSET_DB", DEFAULT_DB))
    if not p.exists():
        raise FileNotFoundError(str(p))
    conn = db_mod.connect(p)
    conn.row_factory = sqlite3.Row
    return conn


def _store_or_error(path: str | Path | None = None) -> tuple[sqlite3.Connection | None, dict | None]:
    try:
        return open_store(path), None
    except FileNotFoundError as exc:
        return None, err(
            "empty-library",
            f"No library at {exc}. Nothing has been ingested yet.",
            "Run: djset db init && djset scan <folder> && djset analyze --all",
            path=str(exc),
        )
    except sqlite3.Error as exc:
        return None, err("store-error", f"Could not open the library: {exc}", "Check the file is a djset database", path=str(path))


# --------------------------------------------------------------------------- library


def library_stats(conn: sqlite3.Connection) -> dict:
    """Counts over the real store. An empty store returns zeros, never an error."""
    def one(sql: str, *args: Any) -> int:
        row = conn.execute(sql, args).fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    tracks = one("SELECT COUNT(*) FROM recording")
    with_bpm = one(
        "SELECT COUNT(DISTINCT recording_id) FROM v_attribute_resolved WHERE name = 'bpm'"
    )
    with_key = one(
        "SELECT COUNT(DISTINCT recording_id) FROM v_attribute_resolved WHERE name = 'camelot'"
    )
    analysed = one("SELECT COUNT(DISTINCT recording_id) FROM attribute")
    projects = one("SELECT COUNT(*) FROM mix_project")
    renders = one("SELECT COUNT(*) FROM render")
    seconds = conn.execute(
        "SELECT SUM(a.duration_ms) FROM asset a WHERE a.missing_since IS NULL"
    ).fetchone()
    return ok(
        {
            "tracks": tracks,
            "analysed": analysed,
            "with_bpm": with_bpm,
            "with_key": with_key,
            "projects": projects,
            "renders": renders,
            "hours": round((float(seconds[0]) if seconds and seconds[0] else 0.0) / 3_600_000, 2),
            "empty": tracks == 0,
        }
    )


def library_search(
    conn: sqlite3.Connection,
    *,
    text: str | None = None,
    bpm_min: float | None = None,
    bpm_max: float | None = None,
    camelot: str | None = None,
    key: str | None = None,
    artist: str | None = None,
    limit: int = 50,
) -> dict:
    """Search over v_attribute_resolved. Filters compose; absent filters do not constrain."""
    if limit < 1 or limit > 500:
        return err("bad-limit", f"limit must be between 1 and 500, got {limit}", "Use limit=50")
    if bpm_min is not None and bpm_max is not None and bpm_min > bpm_max:
        return err(
            "bad-range",
            f"bpm_min ({bpm_min}) is greater than bpm_max ({bpm_max})",
            "Swap the bounds",
        )

    rows = conn.execute(
        """
        SELECT r.recording_id, r.title, r.artist,
               (SELECT a.path FROM asset a WHERE a.recording_id = r.recording_id
                 AND a.missing_since IS NULL ORDER BY a.asset_id LIMIT 1) AS path,
               (SELECT value_json FROM v_attribute_resolved v
                 WHERE v.recording_id = r.recording_id AND v.name = 'bpm' LIMIT 1) AS bpm_json,
               (SELECT value_json FROM v_attribute_resolved v
                 WHERE v.recording_id = r.recording_id AND v.name = 'camelot' LIMIT 1) AS camelot_json,
               (SELECT value_json FROM v_attribute_resolved v
                 WHERE v.recording_id = r.recording_id AND v.name = 'key' LIMIT 1) AS key_json,
               (SELECT value_json FROM v_attribute_resolved v
                 WHERE v.recording_id = r.recording_id AND v.name = 'energy' LIMIT 1) AS energy_json,
               (SELECT value_json FROM v_attribute_resolved v
                 WHERE v.recording_id = r.recording_id AND v.name = 'beat_grid' LIMIT 1) AS grid_json
          FROM recording r
         ORDER BY r.artist, r.title
        """
    ).fetchall()

    out = []
    for row in rows:
        bpm = _val(row["bpm_json"])
        camelot_v = _val(row["camelot_json"])
        key_v = _val(row["key_json"])
        energy = _val(row["energy_json"])
        if text:
            hay = f"{row['title'] or ''} {row['artist'] or ''}".lower()
            if text.lower() not in hay:
                continue
        if artist and (row["artist"] or "").lower() != artist.lower():
            continue
        if bpm_min is not None and (bpm is None or bpm < bpm_min):
            continue
        if bpm_max is not None and (bpm is None or bpm > bpm_max):
            continue
        if camelot and str(camelot_v) != camelot.upper():
            continue
        if key and str(key_v).lower() != key.lower():
            continue
        out.append(
            {
                "recording_id": row["recording_id"],
                "title": row["title"],
                "artist": row["artist"],
                "path": row["path"],
                "bpm": bpm,
                # The tempo comes off a 20 ms beat grid; say so here rather than letting a
                # caller assume the number is exact. bpm is refined, bpm_coarse is the grid.
                "bpm_coarse": _val_grid(row["grid_json"], "bpm_coarse"),
                "bpm_resolution_cents": _resolution_cents(_val_grid(row["grid_json"], "period_s"),
                                                          _val_grid(row["grid_json"], "period_resolution_s")),
                "camelot": camelot_v,
                "key": key_v,
                "energy": energy,
            }
        )
        if len(out) >= limit:
            break
    return ok({"count": len(out), "tracks": out, "limit": limit})


def _val(value_json: str | None) -> Any:
    if not value_json:
        return None
    try:
        v = json.loads(value_json)
    except json.JSONDecodeError:
        return None
    if isinstance(v, dict) and "value" in v:
        v = v["value"]
    if isinstance(v, dict) and "name" in v:
        return v["name"]
    return v


# --------------------------------------------------------------------------- explain


def track_explain(conn: sqlite3.Connection, recording_id: str, attribute: str) -> dict:
    """The evidence chain for one value: every observation, which won, and why.

    This is the teaching feature. It is a database query, so it cannot drift from the engine's
    behaviour — if the tutor says a track reads 10A, this is the same row the renderer used.
    """
    track = queries.get_track(conn, recording_id)
    if track is None:
        return err(
            "unknown-track",
            f"No recording {recording_id!r} in this library.",
            "Call library.search first and use a recording_id it returns.",
        )

    resolved = queries.get_attributes(conn, recording_id)
    if attribute not in resolved:
        return err(
            "unknown-attribute",
            f"Recording {recording_id!r} has no resolved {attribute!r}.",
            f"Known attributes: {', '.join(sorted(resolved)) or 'none — run djset analyze'}",
            known=sorted(resolved),
        )

    meta = conn.execute(
        "SELECT title, artist FROM recording WHERE recording_id = ?", (recording_id,)
    ).fetchone()

    winner = resolved[attribute]
    observations = queries.get_all_observations(conn, recording_id, attribute)

    # Which criterion actually separated the winner from the runners-up? With a single
    # observation nothing competed, and saying "nothing competed" is the honest answer — a
    # tutor that reports a criterion there is inventing a contest.
    decided_by = {"criterion": "sole-observation", "rule": "only one live observation exists"}
    if len(observations) > 1:
        for criterion, rule in RANKING_RULE:
            keys = {_rank_key(o, criterion) for o in observations}
            if len(keys) > 1:
                decided_by = {"criterion": criterion, "rule": rule}
                break

    return ok(
        {
            "recording_id": recording_id,
            "title": meta["title"] if meta else None,
            "artist": meta["artist"] if meta else None,
            "attribute": attribute,
            "value": winner.value,
            "confidence": winner.confidence,
            "source": winner.source,
            "provenance": winner.provenance.value
            if hasattr(winner.provenance, "value")
            else winner.provenance,
            "verification_status": winner.verification_status,
            "decided_by": decided_by,
            "resolution": _tempo_resolution(conn, recording_id, attribute, winner.value),
            "observations": observations,
            "disagreement": len({json.dumps(o["value"], sort_keys=True) for o in observations}) > 1,
            "ranking_rule": [{"criterion": c, "rule": r} for c, r in RANKING_RULE],
            "note": (
                "One observation: nothing disagreed."
                if len(observations) <= 1
                else "Multiple live observations; the winner is chosen by the ranking rule above."
            ),
        }
    )


def _val_grid(grid_json: Any, key: str) -> Any:
    """One field out of a beat_grid value, or None. The grid nests under {"value": {...}}."""
    try:
        value = json.loads(grid_json)["value"] if isinstance(grid_json, str) else grid_json
        return value.get(key) if isinstance(value, dict) else None
    except (ValueError, KeyError, TypeError):
        return None


def _resolution_cents(period_s: Any, resolution_s: Any) -> float | None:
    """How finely the period is known, in cents. None when the grid does not say."""
    if not period_s or not resolution_s:
        return None
    return round(1200.0 * math.log2(1.0 + float(resolution_s) / float(period_s)), 2)


def _tempo_resolution(conn: sqlite3.Connection, recording_id: str, attribute: str, winner_value: Any) -> dict | None:
    """The caveat on a tempo, stated in the same breath as the value.

    beat_this places beats on a 50 Hz frame grid, so the median interval lands on a 20 ms
    lattice and 60/(0.02*n) can be 20-40 cents from the truth while looking exact. The reported
    bpm is refined over a gapless run; this block says what the grid itself claimed and how far
    apart they are, so no reader has to guess which one they are looking at.
    """
    if attribute != "bpm":
        return None
    row = conn.execute(
        """SELECT value_json FROM v_attribute_resolved
            WHERE recording_id = ? AND name = 'beat_grid' LIMIT 1""",
        (recording_id,),
    ).fetchone()
    if row is None:
        return None
    coarse = _val_grid(row["value_json"], "bpm_coarse")
    period_s = _val_grid(row["value_json"], "period_s")
    res_s = _val_grid(row["value_json"], "period_resolution_s")
    step_s = _val_grid(row["value_json"], "grid_quantisation_s")
    n_used = _val_grid(row["value_json"], "refined_over_intervals")
    if coarse is None:
        return None

    cents_from_coarse = None
    if winner_value and coarse:
        cents_from_coarse = round(1200.0 * math.log2(float(winner_value) / float(coarse)), 1)

    return {
        "grid_step_ms": round(float(step_s) * 1000.0, 1) if step_s else None,
        "coarse_value": coarse,
        "coarse_label": "the raw 20 ms beat grid; do not quote this as the tempo",
        "reported_minus_coarse_cents": cents_from_coarse,
        "reported_resolution_ms": round(float(res_s) * 1000.0, 3) if res_s else None,
        "reported_resolution_cents": _resolution_cents(period_s, res_s),
        "averaged_over_intervals": n_used,
        "note": (
            "Beats sit on a 20 ms grid, so a single inter-beat interval cannot be more precise "
            "than that. The reported tempo is averaged over one gapless run, which is why it can "
            "differ from the coarse value by tens of cents."
        ),
    }


def _rank_key(obs: dict, criterion: str) -> Any:
    if criterion == "verification_status":
        order = {"human_verified": 0, "machine_verified": 1, "unverified": 2, "disputed": 3}
        return order.get(obs.get("verification_status"), 4)
    if criterion == "provenance":
        order = {"measured": 0, "lookup": 1, "inferred": 2}
        return order.get(obs.get("provenance"), 3)
    if criterion == "confidence":
        return -(obs.get("confidence") or 0.0)
    if criterion == "measured_at":
        return obs.get("measured_at") or ""
    return obs.get("attr_id") or ""


# --------------------------------------------------------------------------- projects


def project_inspect(conn: sqlite3.Connection, project_id: str) -> dict:
    """Ordered tracks, transitions and the tempo map as stored — not as re-computed."""
    try:
        plan = project_mod.load_plan(conn, project_id)
    except KeyError:
        return err(
            "unknown-project",
            f"No mix project {project_id!r}.",
            "Call project.list to see project ids, or project.sequence to make one.",
        )
    params_by_index = _transition_params(conn, project_id)
    rebuilt = project_mod.plan_from_snapshot(conn, project_id)
    tempo = rebuilt["tempo"] if isinstance(rebuilt, dict) else None
    tracks = []
    for i, item in enumerate(plan["order"]):
        attrs = queries.get_attributes(conn, item["recording_id"])
        tracks.append(
            {
                "index": i,
                "recording_id": item["recording_id"],
                "title": item.get("title"),
                "bpm": item.get("bpm"),
                "camelot": item.get("camelot"),
                "start_beat": item.get("start_beat"),
                "n_beats": item.get("n_beats"),
                "bpm_resolved": _val_attr(attrs, "bpm"),
                "camelot_resolved": _val_attr(attrs, "camelot"),
            }
        )
    return ok(
        {
            "project": dict(plan["project"]),
            "tracks": tracks,
            "transitions": [
                {
                    "from_index": t.from_index,
                    "to_index": t.to_index,
                    "kind": t.kind,
                    "duration_bars": t.duration_bars,
                    "tempo_ratio": _ratio(plan["order"], t.from_index, t.to_index),
                    "params": params_by_index.get(t.from_index, {}),
                }
                for t in plan["transitions"]
            ],
            "tempo_map": [
                {"b0": s.b0, "b1": s.b1, "bpm0": s.bpm0, "bpm1": s.bpm1, "shape": s.shape}
                for s in (tempo.segments if tempo is not None else [])
            ],
            "duration_s": getattr(tempo, "total_seconds", None),
        }
    )


def _transition_params(conn: sqlite3.Connection, project_id: str) -> dict[int, dict]:
    """The five-part tuple as stored (curve/strength/curves/fx) — Transition objects hold the
    parsed curves, but callers want the JSON that produced them."""
    out: dict[int, dict] = {}
    for row in conn.execute(
        "SELECT from_index, params_json FROM mix_transition WHERE project_id = ?", (project_id,)
    ):
        try:
            out[row[0]] = json.loads(row[1]) if row[1] else {}
        except json.JSONDecodeError:
            out[row[0]] = {}
    return out


def _ratio(order: list[dict], i: int, j: int) -> float | None:
    try:
        a, b = order[i].get("bpm"), order[j].get("bpm")
        return round(b / a, 6) if a and b else None
    except (IndexError, TypeError):
        return None


def _val_attr(attrs: dict, name: str) -> Any:
    a = attrs.get(name)
    if a is None:
        return None
    v = a.value
    if isinstance(v, dict) and "name" in v:
        return v["name"]
    return v


def project_list(conn: sqlite3.Connection) -> dict:
    rows = conn.execute(
        "SELECT project_id, name, created_at, updated_at FROM mix_project ORDER BY created_at DESC"
    ).fetchall()
    return ok({"count": len(rows), "projects": [dict(r) for r in rows]})


def project_sequence(
    conn: sqlite3.Connection,
    *,
    mode: str = "mood",
    weights: dict[str, float] | None = None,
    length: int | None = None,
    seed: int = 7,
    name: str | None = None,
    allow_tempo_jump: bool = False,
    max_bpm_jump_cents: float = 137.0,
) -> dict:
    """Compute an ordered set and store it as a *proposal*. Nothing is written to the mix."""
    w = dict(weights or {})
    unknown = set(w) - {"key", "bpm", "energy"}
    if unknown:
        return err(
            "bad-weight",
            f"Unknown weight(s): {', '.join(sorted(unknown))}",
            "Valid keys: key, bpm, energy",
            valid=["key", "bpm", "energy"],
        )
    for k, v in w.items():
        if not isinstance(v, (int, float)) or v < 0 or v > 1:
            return err(
                "bad-weight",
                f"weight {k}={v!r} is not in 0..1",
                "Weights are fractions; they are normalised to sum to 1",
                valid={"min": 0.0, "max": 1.0},
            )
    if w and sum(w.values()) <= 0:
        return err("bad-weight", "All weights are zero", "Give at least one weight a positive value")

    cands = project_mod.candidates_from_library(conn)
    if not cands:
        return err(
            "empty-library",
            "There are no analysed tracks to sequence.",
            "Run: djset scan <folder> && djset analyze --all",
        )
    try:
        result = run_sequence(
            cands,
            mode=mode,
            key_weight=w.get("key", 0.55),
            bpm_weight=w.get("bpm", 0.30),
            energy_weight=w.get("energy", 0.15),
            length=length,
            seed=seed,
            max_bpm_jump_cents=max_bpm_jump_cents,
            allow_tempo_jump=allow_tempo_jump,
        )
    except SequenceError as exc:
        return err("cannot-sequence", str(exc), "Try allow_tempo_jump=true or a larger set")

    order = result["order"]
    proposal = {
        "kind": "sequence",
        "name": name or f"{mode} set",
        "mode": mode,
        "weights": weights,
        "seed": seed,
        "allow_tempo_jump": allow_tempo_jump,
        "order": [
            {
                "recording_id": c.recording_id,
                "asset_id": c.asset_id,
                "title": c.title,
                "artist": getattr(c, "artist", None),
                "bpm": c.bpm,
                "camelot": c.camelot,
                "duration_s": c.duration_s,
            }
            for c in order
        ],
        "warnings": result.get("warnings", []),
        "excluded": result.get("excluded", []),
        "score": result.get("score"),
    }
    pid = _store_proposal(proposal)
    return ok(
        {
            "proposal_id": pid,
            "applied": False,
            "next": f'project.apply(proposal_id="{pid}") to commit it',
            **{k: proposal[k] for k in ("name", "mode", "warnings", "score")},
            "order": proposal["order"],
        }
    )


def project_apply(conn: sqlite3.Connection, proposal_id: str) -> dict:
    """Turn a stored proposal into a real project. Snapshots first, so it can be undone."""
    proposal, error = _load_proposal(proposal_id)
    if error:
        return error
    assert proposal is not None
    if proposal["kind"] != "sequence":
        return err("wrong-proposal", f"Proposal {proposal_id} is a {proposal['kind']}", "Use transition.apply")

    ids = {c.recording_id: c for c in project_mod.candidates_from_library(conn)}
    order = []
    for item in proposal["order"]:
        c = ids.get(item["recording_id"])
        if c is None:
            return err(
                "missing-track",
                f"Recording {item['recording_id']} is no longer in the library",
                "Re-run project.sequence against the current library",
            )
        order.append(c)

    grids = {}
    for c in order:
        attrs = queries.get_attributes(conn, c.recording_id)
        grid_attr = attrs["beat_grid"].value if "beat_grid" in attrs else None
        grids[c.recording_id] = BeatGrid.from_attribute(grid_attr, c.bpm, c.duration_s)

    placements, tempo, _ = project_mod.plan_placements(order, grids, transition_bars=8.0)
    transitions = project_mod.build_transitions(order, placements, 8.0)
    saved = project_mod.save_plan(conn, proposal["name"], order, placements, tempo, transitions)
    project_id = saved["project_id"]
    _snapshot(conn, project_id, reason=f"apply {proposal_id}")
    return ok(
        {
            "project_id": project_id,
            "applied": True,
            "tracks": len(order),
            "duration_s": tempo.total_seconds,
            "undo": f'undo(project_id="{project_id}")',
        }
    )


# --------------------------------------------------------------------------- transitions


def transition_inspect(conn: sqlite3.Connection, project_id: str, index: int) -> dict:
    try:
        plan = project_mod.load_plan(conn, project_id)
    except KeyError:
        return err("unknown-project", f"No mix project {project_id!r}", "Call project.list")
    trs = plan["transitions"]
    if not trs:
        return err("no-transitions", "This project has no transitions", "Sequence and apply a set first")
    if index < 0 or index >= len(trs):
        return err(
            "index-out-of-range",
            f"index {index} is outside 0..{len(trs) - 1}",
            f"Use 0..{len(trs) - 1}",
            valid={"min": 0, "max": len(trs) - 1},
        )
    t = trs[index]
    params = _transition_params(conn, project_id).get(t.from_index, {})
    a = plan["order"][t.from_index] if t.from_index < len(plan["order"]) else {}
    b = plan["order"][t.to_index] if t.to_index < len(plan["order"]) else {}
    return ok(
        {
            "index": index,
            "from": {"index": t.from_index, "title": a.get("title"), "bpm": a.get("bpm")},
            "to": {"index": t.to_index, "title": b.get("title"), "bpm": b.get("bpm")},
            "kind": t.kind,
            "duration_bars": t.duration_bars,
            "tempo_ratio": _ratio(plan["order"], t.from_index, t.to_index),
            "params": params,
            "valid_kinds": sorted(KINDS),
        }
    )


def transition_edit(
    conn: sqlite3.Connection,
    project_id: str,
    index: int,
    *,
    kind: str | None = None,
    duration_bars: float | None = None,
    params: dict | None = None,
) -> dict:
    """Propose a transition change. Returns a diff; nothing is written until transition.apply."""
    from djset.mix.transition import KINDS

    got = transition_inspect(conn, project_id, index)
    if not got["ok"]:
        return got
    current = got["data"]
    new = {
        "kind": kind if kind is not None else current["kind"],
        "duration_bars": duration_bars if duration_bars is not None else current["duration_bars"],
        "params": {**current["params"], **(params or {})},
    }
    if new["kind"] not in KINDS:
        return err(
            "bad-kind",
            f"{new['kind']!r} is not a transition kind",
            f"Valid kinds: {', '.join(sorted(KINDS))}",
            valid=sorted(KINDS),
        )
    if new["duration_bars"] < 0:
        return err(
            "bad-duration",
            f"duration_bars must be >= 0, got {new['duration_bars']}",
            "A cut is 0; a blend is usually 4-16 bars",
            valid={"min": 0, "max": 64},
        )
    if new["kind"] != "cut" and new["duration_bars"] == 0:
        return err(
            "bad-duration",
            f"{new['kind']!r} needs a positive duration; only 'cut' is instant",
            "Use duration_bars >= 1, or kind='cut'",
            valid={"min": 1, "max": 64},
        )
    proposal = {
        "kind": "transition",
        "project_id": project_id,
        "index": index,
        "before": {k: current[k] for k in ("kind", "duration_bars", "params")},
        "after": new,
    }
    pid = _store_proposal(proposal)
    return ok({"proposal_id": pid, "applied": False, "diff": proposal, "next": "transition.apply"})


def transition_apply(conn: sqlite3.Connection, proposal_id: str) -> dict:
    proposal, error = _load_proposal(proposal_id)
    if error:
        return error
    assert proposal is not None
    if proposal["kind"] != "transition":
        return err("wrong-proposal", f"Proposal {proposal_id} is a {proposal['kind']}", "Use project.apply")
    project_id, index, after = proposal["project_id"], proposal["index"], proposal["after"]
    _snapshot(conn, project_id, reason=f"transition {index}")
    with conn:
        conn.execute(
            "UPDATE mix_transition SET kind = ?, duration_bars = ?, params_json = ? "
            "WHERE project_id = ? AND from_index = ?",
            (after["kind"], after["duration_bars"], json.dumps(after["params"]), project_id, index),
        )
    return ok({"applied": True, "project_id": project_id, "index": index, "undo": f'undo(project_id="{project_id}")'})


# --------------------------------------------------------------------------- render


def mix_render(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    out: str | None = None,
    formats: list[str] | None = None,
    keylock: str | None = None,
    wait: bool = False,
) -> dict:
    """Start a render. Returns a job id; render.status reports progress and the measurements."""
    try:
        project_mod.load_plan(conn, project_id)
    except KeyError:
        return err("unknown-project", f"No mix project {project_id!r}", "Call project.list")

    requested = formats or ["wav24"]
    unknown = [f for f in requested if f not in FORMATS]
    if unknown:
        return err(
            "bad-format",
            f"Unknown format(s): {', '.join(unknown)}",
            f"Valid formats: {', '.join(sorted(FORMATS))}",
            valid=sorted(FORMATS),
        )
    if keylock is not None and keylock not in ("repitch", "stretch"):
        return err("bad-keylock", f"keylock {keylock!r} is not supported", "Use 'repitch' or 'stretch'")

    # The render runs on its own thread, and SQLite connections cannot cross threads, so the
    # worker opens its own — against *this* store, not whatever the default happens to be.
    db_path = next(
        (r[2] for r in conn.execute("PRAGMA database_list").fetchall() if r[1] == "main"), None
    )

    job_id = uuid.uuid4().hex[:12]
    out_dir = Path(out) if out else STATE_DIR / "renders" / job_id
    with _JOB_LOCK:
        _RENDER_JOBS[job_id] = {
            "job_id": job_id,
            "project_id": project_id,
            "state": "queued",
            "out": str(out_dir),
            "formats": requested,
            "keylock": keylock,
            "started_at": time.time(),
            "result": None,
            "error": None,
        }

    def work() -> None:
        conn2 = open_store(db_path)
        try:
            with _JOB_LOCK:
                _RENDER_JOBS[job_id]["state"] = "rendering"
            out_dir.mkdir(parents=True, exist_ok=True)
            plan = project_mod.load_plan(conn2, project_id)
            keylock_eff = keylock or plan["project"].get("keylock") or "repitch"
            master = out_dir / "master.wav"
            result = _render(conn2, project_id, master, keylock=keylock_eff)
            exported = []
            if formats:
                exported = export_plan(
                    conn2,
                    project_id,
                    out_dir,
                    formats=requested,
                    title=plan["project"].get("name") or "mix",
                )
            with _JOB_LOCK:
                _RENDER_JOBS[job_id].update(
                    state="done",
                    finished_at=time.time(),
                    result={
                        "duration_s": result.duration_s,
                        "lufs": result.lufs,
                        "peak_db": result.peak_db,
                        "true_peak_db": result.true_peak_db,
                        "clipped_samples": result.clipped_samples,
                        "checksum": result.checksum,
                        "keylock": result.keylock,
                        "master": str(master),
                        "exported": exported,
                    },
                )
        except Exception as exc:  # noqa: BLE001 - surfaced through render.status
            with _JOB_LOCK:
                _RENDER_JOBS[job_id].update(state="failed", error=f"{type(exc).__name__}: {exc}")
        finally:
            conn2.close()

    if wait:
        work()
    else:
        threading.Thread(target=work, daemon=True).start()
    return ok({"job_id": job_id, "state": _RENDER_JOBS[job_id]["state"], "out": str(out_dir)})


def render_status(job_id: str) -> dict:
    with _JOB_LOCK:
        job = _RENDER_JOBS.get(job_id)
        if job is None:
            return err("unknown-job", f"No render job {job_id!r}", "Start one with mix.render")
        snapshot = dict(job)
    if snapshot["state"] == "failed":
        return err("render-failed", snapshot["error"] or "render failed", "Check the project renders with djset mix build")
    return ok(snapshot)


# --------------------------------------------------------------------------- undo


def undo(conn: sqlite3.Connection, project_id: str) -> dict:
    """Restore the most recent snapshot of a project. Copy-on-write: nothing is destroyed."""
    snaps = sorted((STATE_DIR / "undo").glob(f"{project_id}-*.json"))
    if not snaps:
        return err(
            "nothing-to-undo",
            f"No snapshot exists for project {project_id!r}",
            "Snapshots are written on every apply, transition edit and render",
        )
    latest = snaps[-1]
    payload = json.loads(latest.read_text())
    with conn:
        conn.execute("DELETE FROM mix_transition WHERE project_id = ?", (project_id,))
        conn.execute(
            "UPDATE mix_project SET order_json = ?, updated_at = ? WHERE project_id = ?",
            (json.dumps(payload["order"]), db_mod.utcnow(), project_id),
        )
        # Re-insert the rows exactly as they were, column for column. Reconstructing them from
        # a summary would silently drop whatever the schema grew since the snapshot was taken.
        for row in payload["transitions"]:
            cols = list(row)
            conn.execute(
                f"INSERT INTO mix_transition({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [row[c] for c in cols],
            )
    latest.unlink()
    return ok({"restored": project_id, "from": latest.name, "remaining_snapshots": len(snaps) - 1})


def _snapshot(conn: sqlite3.Connection, project_id: str, *, reason: str) -> Path:
    plan = project_mod.load_plan(conn, project_id)
    d = STATE_DIR / "undo"
    d.mkdir(parents=True, exist_ok=True)
    n = len(list(d.glob(f"{project_id}-*.json")))
    path = d / f"{project_id}-{n:03d}.json"
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM mix_transition WHERE project_id = ? ORDER BY from_index", (project_id,)
    )]
    path.write_text(
        json.dumps(
            {
                "reason": reason,
                "taken_at": db_mod.utcnow(),
                "order": plan["order"],
                "transitions": rows,
            },
            indent=1,
        )
    )
    return path


# --------------------------------------------------------------------------- proposals


def _proposal_dir() -> Path:
    d = STATE_DIR / "proposals"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _store_proposal(proposal: dict) -> str:
    pid = uuid.uuid4().hex[:12]
    (_proposal_dir() / f"{pid}.json").write_text(json.dumps(proposal, indent=1))
    return pid


def _load_proposal(pid: str) -> tuple[dict | None, dict | None]:
    path = _proposal_dir() / f"{pid}.json"
    if not path.exists():
        return None, err(
            "unknown-proposal",
            f"No proposal {pid!r}",
            "Proposals expire when the process that made them exits; re-run the propose call",
        )
    return json.loads(path.read_text()), None


def proposals_list() -> dict:
    files = sorted(_proposal_dir().glob("*.json"))
    out = []
    for f in files:
        data = json.loads(f.read_text())
        out.append({"proposal_id": f.stem, "kind": data.get("kind"), "name": data.get("name")})
    return ok({"count": len(out), "proposals": out})


# --------------------------------------------------------------------------- live context


def context_push(conn: sqlite3.Connection, context: dict) -> dict:
    """Record what the user is looking at, so 'what does this do?' resolves to the right object."""
    path = STATE_DIR / "context.json"
    payload = {**context, "pushed_at": db_mod.utcnow()}
    # Only keep what resolves against the store: a stale id would make the tutor explain
    # a track that no longer exists.
    rid = payload.get("recording_id")
    if rid and queries.get_track(conn, rid) is None:
        return err(
            "unknown-track",
            f"recording_id {rid!r} is not in the library",
            "Push a recording_id from library.search",
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1))
    return ok({"context": payload})


def context_get() -> dict:
    path = STATE_DIR / "context.json"
    if not path.exists():
        return ok({"context": None, "note": "No selection has been pushed yet."})
    return ok({"context": json.loads(path.read_text())})
