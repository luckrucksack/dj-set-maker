"""Everything the GUI writes, through the same code the CLI uses.

The rule this module exists to enforce: the front end may *drive* the project but it may not
have its own opinion about how the project stores things. A verdict goes through
:func:`djset.taste.ledger.append` (append-only, durable, the schema the replay reads); a
session edit is an UPDATE against the same columns :func:`djset.mix.project.load_plan` reads;
a render goes through :func:`djset.effects.engine.apply_file`, which is the function
``djset effects apply`` calls. If a write path ever drifts, it drifts in one file with a test
pointed at it.

Nothing here invents a value. When a source is missing the answer is an error string, never a
plausible-looking render.
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

from djset.taste import ledger as taste_ledger

from . import data

#: The three buttons the console offers, mapped onto the ledger's own vocabulary. "potential"
#: is not a fourth verdict — the ledger has two, and a pairing that was put in front of him and
#: left undecided is exactly what ``shown`` records. Inventing a kind here would put a value in
#: his file that :func:`djset.taste.ledger.replay` does not understand.
KINDS = {"keep": "keep", "reject": "reject", "potential": "shown"}

TRANSITION_KINDS = ("cut", "crossfade", "beat_blend", "filter", "echo_out")

_render_lock = threading.Lock()
_renders: dict[str, dict[str, Any]] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------------- verdicts


def verdict(
    *,
    kind: str,
    lead: str,
    bed: str,
    why: str = "",
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append one verdict to the taste ledger. Append-only: earlier bytes are never rewritten."""
    kind = (kind or "").strip().lower()
    if kind not in KINDS:
        raise ValueError(f"unknown verdict {kind!r}; expected one of {sorted(KINDS)}")
    event = taste_ledger.append(
        data.LEDGER,
        kind=cast(Any, KINDS[kind]),
        lead=lead,
        bed=bed,
        why=why,
        meta=dict(meta or {}),
    )
    return {
        "ok": True,
        "event": event.to_json(),
        "recorded_as": KINDS[kind],
        "counts": data.taste()["counts"],
        "ledger": str(data.LEDGER),
    }


# -------------------------------------------------------------------------- sessions


def _project() -> sqlite3.Connection:
    if not data.PROJECT_DB.is_file():
        raise FileNotFoundError(f"no project store at {data.PROJECT_DB}")
    conn = sqlite3.connect(data.PROJECT_DB)
    conn.row_factory = sqlite3.Row
    return conn


def session_edit(
    *,
    project_id: str,
    op: str,
    master_tempo: float | None = None,
    from_index: int | None = None,
    length_bars: float | None = None,
    kind: str | None = None,
) -> dict[str, Any]:
    """Change one thing in the real project store, then hand back the re-read session.

    Deliberately narrow. Tempo and one junction's length and kind are exact single-column
    writes. Re-ordering is *not* offered: every transition's ``start_bar`` is derived from the
    placements in ``order_json``, and recomputing that from the outside would be this module
    inventing a timeline. Better a small edit that is true than a big one that silently moves
    his set around.
    """
    op = (op or "").strip().lower()
    conn = _project()
    try:
        with conn:
            row = conn.execute(
                "SELECT order_json, master_tempo, transition_bars FROM mix_project WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"no mix project {project_id!r}")
            if op == "tempo":
                if master_tempo is None or not (20.0 <= float(master_tempo) <= 400.0):
                    raise ValueError("master tempo must be between 20 and 400 BPM")
                conn.execute(
                    "UPDATE mix_project SET master_tempo = ?, updated_at = ? WHERE project_id = ?",
                    (float(master_tempo), _now(), project_id),
                )
            elif op in ("transition", "transition_kind"):
                if from_index is None:
                    raise ValueError("a transition edit needs from_index")
                tr = conn.execute(
                    "SELECT from_index, to_index, length_bars, kind FROM mix_transition "
                    "WHERE project_id = ? AND from_index = ?",
                    (project_id, int(from_index)),
                ).fetchone()
                if tr is None:
                    raise KeyError(f"no transition at {from_index}")
                snapshot = _snapshot(row["order_json"])
                to_index = int(tr["to_index"])
                if to_index >= len(snapshot):
                    raise KeyError(f"transition {from_index} points past the end of the session")
                start_beat = float(snapshot[to_index].get("start_beat") or 0.0)
                if op == "transition":
                    if length_bars is None or not (0.5 <= float(length_bars) <= 64.0):
                        raise ValueError("transition length must be 0.5 to 64 bars")
                    conn.execute(
                        "UPDATE mix_transition SET length_bars = ?, duration_bars = ?, start_bar = ? "
                        "WHERE project_id = ? AND from_index = ?",
                        (float(length_bars), float(length_bars), start_beat / 4.0, project_id, int(from_index)),
                    )
                else:
                    if kind not in TRANSITION_KINDS:
                        raise ValueError(f"unknown transition kind {kind!r}")
                    conn.execute(
                        "UPDATE mix_transition SET kind = ? WHERE project_id = ? AND from_index = ?",
                        (kind, project_id, int(from_index)),
                    )
            else:
                raise ValueError(f"unknown session edit {op!r}; expected tempo, transition or transition_kind")
    finally:
        conn.close()
    return {"ok": True, "session": data.session()}


def _snapshot(order_json: str | None) -> list[dict[str, Any]]:
    import json

    try:
        out = json.loads(order_json or "[]")
    except ValueError:
        return []
    return out if isinstance(out, list) else []


# --------------------------------------------------------------------------- renders


def render(
    *,
    bed_id: str,
    flavor: str,
    lead_id: str | None = None,
    seconds: float | None = None,
) -> dict[str, Any]:
    """Start a render in the background and return its job record straight away.

    The render is the flavour rack applied to the *bed* — ``apply_file``, the same function
    ``djset effects apply`` calls. A true pairing render needs the lead's vocal separated
    first; when no separator is installed the job says so in words and still delivers the bed,
    because half a pairing he can hear beats an error he cannot.
    """
    job = uuid.uuid4().hex[:10]
    record: dict[str, Any] = {
        "job": job,
        "state": "running",
        "started": _now(),
        "bed_id": bed_id,
        "lead_id": lead_id,
        "flavor": flavor,
    }
    with _render_lock:
        _renders[job] = record
    threading.Thread(
        target=_run_render, args=(job, bed_id, lead_id, flavor, seconds), daemon=True
    ).start()
    return dict(record)


def render_status(job: str | None = None) -> dict[str, Any]:
    with _render_lock:
        if job:
            return dict(_renders.get(job) or {"job": job, "state": "unknown"})
        latest = sorted(_renders.values(), key=lambda r: r["started"])[-5:]
        return {"jobs": [dict(r) for r in latest]}


def _run_render(job: str, bed_id: str, lead_id: str | None, flavor: str, seconds: float | None) -> None:
    def done(**fields: Any) -> None:
        with _render_lock:
            _renders[job].update(fields)

    try:
        from djset.effects.engine import apply_file
        from djset.effects.flavors import load_flavor

        path = data.track_path(bed_id)
        if path is None:
            done(state="failed", error=f"no audio on disk for {bed_id}")
            return
        chain = load_flavor(flavor)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        out = data.DATA_ROOT / "gui" / "renders" / f"{bed_id}-{flavor}-{stamp}.wav"
        report = apply_file(path, out, chain, sr=None, fmt="wav24", verify=True)

        blocked = None
        try:
            from djset.mashup.pipeline import separator_status

            sep = separator_status()
            if not (sep.get("installed") and sep.get("model_present")):
                blocked = (
                    "the lead's vocal cannot be separated on this machine (no separator binary "
                    "or model installed), so this is the bed through the flavour, not the pairing"
                )
        except Exception:  # the note is a courtesy; the render stands without it
            blocked = None

        master = report.master
        done(
            state="done",
            out=str(out),
            # by filename, not by job id, so the link still works after a restart
            url=f"/api/render/file/{out.name}",
            bytes=out.stat().st_size,
            seconds=round(float(report.duration_s), 2),
            lufs_out=round(float(master.lufs_out), 2) if master.lufs_out is not None else None,
            true_peak_out=round(float(master.true_peak_out), 2) if master.true_peak_out is not None else None,
            gain_db=round(float(master.gain_db), 2),
            modules=[m.as_dict() for m in report.modules],
            verified=report.verified,
            warnings=list(report.warnings),
            blocked=blocked,
            lead_id=lead_id,
        )
    except Exception as exc:  # a failed render is reported, never swallowed
        done(state="failed", error=f"{type(exc).__name__}: {exc}")


def headphones(device: str | None = None, usb_profile: str | None = None) -> dict[str, Any]:
    """Record which device he is listening on, and which earcup EQ profile he has selected.

    Both are *his* statements, so both are written to the console's own settings file and
    neither is presented as something the machine read. The USB-C profiles are chosen with the
    system button on the earcup and the Mac cannot see them — a control that claimed to detect
    that would be inventing a value.

    Returns the freshly resolved block, so the page renders what was actually stored rather
    than what it hoped it stored.
    """
    from ..headphones import catalogue as hp_catalogue
    from ..headphones import load_profile

    values: dict[str, Any] = {}
    if device is not None:
        entry = next((e for e in hp_catalogue.devices() if e.id == device), None)
        if entry is None:
            raise ValueError(f"no such device in the catalogue: {device!r}")
        values["device"] = entry.id

    if usb_profile is not None:
        target = values.get("device") or data.gui_settings().get("device")
        profile = load_profile(target) if target else None
        options = list(getattr(profile, "usb_profiles", ()) or ()) if profile else []
        if usb_profile not in options:
            raise ValueError(
                f"{target or 'that device'} has no USB-C profile {usb_profile!r}"
                f" (options: {', '.join(options) or 'none'})"
            )
        values["usb_profile"] = usb_profile

    if values:
        _write_settings(values)
    return data.headphones(device=values.get("device"), usb_profile=values.get("usb_profile"))


def _write_settings(values: dict[str, Any]) -> None:
    """Atomic replace of the console's settings file, preserving every other key."""
    import json

    path = data.settings_path()
    doc = data.gui_settings()
    doc.update(values)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    tmp.replace(path)


def render_file(token: str) -> Path | None:
    """Resolve a finished render from either a job id or its filename.

    The job registry lives in memory, so a link built from a job id dies with the process — the
    WAV is still on disk and the page still points at it, which is a dead download button the
    morning after a render. Accepting the filename as well makes the link outlive the server.

    Only a bare filename inside the renders directory is ever resolved: no separators, no parent
    traversal, `.wav` only. A token that fails any of those is not an error message, it is a 404.
    """
    with _render_lock:
        record = _renders.get(token)
    if record and record.get("state") == "done" and record.get("out"):
        path = Path(record["out"])
        if path.is_file():
            return path
    name = Path(token).name
    if name != token or not name.endswith(".wav"):
        return None
    candidate = data.DATA_ROOT / "gui" / "renders" / name
    return candidate if candidate.is_file() else None
