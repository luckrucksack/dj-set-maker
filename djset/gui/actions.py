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

import json
import os
import sqlite3
import subprocess
import sys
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


# --------------------------------------------------------------------------- mashups

_mashup_lock = threading.Lock()
_mashups: dict[str, dict[str, Any]] = {}


def _mashup_root() -> Path:
    """Where the studio's renders live. Read through ``data.DATA_ROOT`` at call time so a test
    pointed at a private root cannot write into his real library."""
    return data.DATA_ROOT / "gui" / "mashups"


def _mashup_index() -> Path:
    return _mashup_root() / "index.jsonl"


def mashup_render(
    *,
    lead_id: str,
    bed_id: str,
    flavor: str,
    seconds: float | None = None,
    duck: float = 0.0,
    bed_under: float = 3.0,
    lead_in_full: bool = True,
) -> dict[str, Any]:
    """Start a pairing render in the background and return its job record immediately.

    The work is ``djset mashup build``, run as a subprocess of the same interpreter. That is
    deliberate: the studio's whole point is a *pairing* — the tempo gate, the stretch limit, the
    phrase offset, the plan — and a second implementation of any of it inside the GUI would be a
    second answer to the same question. The subprocess is the CLI, so the GUI cannot drift from
    it, and the plan JSON beside the WAV is the evidence the page reads back.

    ``lead_in_full`` renders the lead's own mix as the top layer. With no separator installed
    that is the only honest pairing this machine can produce, and the plan says so in
    ``source_measurements.separation.kind`` rather than letting a listener assume an isolated
    voice. ``flavor`` is carried on the job and in the index; the pairing build does not apply a
    flavour rack, and the page says which of the two objects a render is.
    """
    lead = data.track_path(lead_id)
    if lead is None:
        raise FileNotFoundError(f"no audio on disk for lead {lead_id}")
    bed = data.track_path(bed_id)
    if bed is None:
        raise FileNotFoundError(f"no audio on disk for bed {bed_id}")
    if lead_id == bed_id:
        raise ValueError("a pairing needs two different tracks")

    job = uuid.uuid4().hex[:10]
    record: dict[str, Any] = {
        "job": job,
        "state": "running",
        "stage": "starting",
        "started": _now(),
        "lead_id": lead_id,
        "bed_id": bed_id,
        "flavor": flavor,
        "lead_in_full": bool(lead_in_full),
    }
    with _mashup_lock:
        _mashups[job] = record
    threading.Thread(
        target=_run_mashup,
        args=(job, lead, bed, lead_id, bed_id, flavor, seconds, duck, bed_under, lead_in_full),
        daemon=True,
    ).start()
    return dict(record)


def mashup_status(job: str | None = None) -> dict[str, Any]:
    with _mashup_lock:
        if job:
            record = _mashups.get(job)
            if record is None:
                return {"job": job, "state": "unknown"}
            out = dict(record)
        else:
            latest = sorted(_mashups.values(), key=lambda r: r["started"])[-5:]
            return {"jobs": [dict(r) for r in latest]}
    if out.get("state") == "running" and out.get("started"):
        out["elapsed_s"] = _elapsed(out["started"])
    return out


def _elapsed(started: str) -> float:
    try:
        began = datetime.fromisoformat(started)
    except ValueError:
        return 0.0
    return round((datetime.now(timezone.utc) - began).total_seconds(), 1)


def _run_mashup(
    job: str,
    lead: Path,
    bed: Path,
    lead_id: str,
    bed_id: str,
    flavor: str,
    seconds: float | None,
    duck: float,
    bed_under: float,
    lead_in_full: bool,
) -> None:
    def stage(**fields: Any) -> None:
        with _mashup_lock:
            _mashups[job].update(fields)

    root = _mashup_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        out = root / f"{lead_id}-{bed_id}-{flavor}-{stamp}.wav"
        plan_path = out.with_suffix(".json")

        cmd = [
            sys.executable, "-m", "djset", "mashup", "build",
            "--lead-file", str(lead),
            "--bed-file", str(bed),
            "--out", str(out),
            "--plan", str(plan_path),
            "--bed-under", f"{bed_under:g}",
            "--duck", f"{duck:g}",
        ]
        if lead_in_full:
            cmd.append("--lead-in-full")
        if seconds:
            cmd += ["--seconds", f"{seconds:g}"]

        # The tool environment puts a Python 3.14 site-packages on PYTHONPATH; inherited, it
        # shadows this venv's numpy and the render dies on an import that has nothing to do with
        # the audio. The subprocess gets the environment minus that variable.
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        repo = Path(__file__).resolve().parents[2]
        stage(stage="rendering", out=str(out))
        proc = subprocess.run(
            cmd, capture_output=True, text=True, env=env, cwd=str(repo), timeout=900
        )
        if proc.returncode != 0 or not out.is_file():
            # The CLI's own words, not a rewrite of them: a gate refusal names the measurement
            # that failed, and that is the sentence he needs to read.
            message = _failure_message(proc.stderr) or _last_line(proc.stdout) or (
                "the build wrote no file"
            )
            stage(state="failed", stage="failed", error=message)
            return

        plan: dict[str, Any] = {}
        if plan_path.is_file():
            try:
                plan = json.loads(plan_path.read_text())
            except ValueError:
                plan = {}
        summary = _plan_summary(plan)
        record = {
            "state": "done",
            "stage": "done",
            "out": str(out),
            "plan": str(plan_path) if plan_path.is_file() else None,
            "url": f"/api/mashup/file/{out.name}",
            "bytes": out.stat().st_size,
            **summary,
            "lead_id": lead_id,
            "bed_id": bed_id,
            "flavor": flavor,
        }
        stage(**record)
        _append_mashup_index(job, record)
    except subprocess.TimeoutExpired:
        stage(state="failed", stage="failed", error="the build ran past 15 minutes and was stopped")
    except Exception as exc:  # a failed render is reported, never swallowed
        stage(state="failed", stage="failed", error=f"{type(exc).__name__}: {exc}")


def _last_line(text: str) -> str:
    for line in reversed([ln.strip() for ln in (text or "").splitlines()]):
        if line:
            return line
    return ""


def _failure_message(text: str) -> str:
    """The line that says what failed, not the line that comes last.

    The CLI writes ``error[usage]: <what>`` and then, for a gate refusal, the remedies underneath.
    Taking the last line of that stream reports the remedy and drops the measurement, which is the
    one sentence worth reading. So a line that opens with ``error[`` wins; anything else — a
    traceback, a bare message — falls back to the last non-empty line as before.
    """
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for line in lines:
        if line.startswith("error["):
            return line
    return _last_line(text)


def _plan_summary(plan: dict[str, Any]) -> dict[str, Any]:
    """The handful of plan figures the page shows, read by their real names.

    Anything the plan does not carry comes back absent rather than defaulted — a null loudness
    and a missing key are different facts, and only one of them is the plan's fault.
    """
    src = plan.get("source_measurements") or {}
    sep = src.get("separation") or {}
    rel = src.get("tempo_relation") or {}
    bed = plan.get("bed") or {}
    gate = plan.get("bed_lock_gate") or {}
    out: dict[str, Any] = {
        "name": plan.get("name"),
        "master_bpm": plan.get("master_bpm"),
        "duration_s": plan.get("duration_s"),
        "lufs": plan.get("lufs"),
        "true_peak_db": plan.get("true_peak_db"),
        "lra": plan.get("lra"),
        "bed_lock_passed": gate.get("passed"),
        "bed_lock_residual_ms": gate.get("residual_ms"),
        "bed_fitted_bpm": bed.get("fitted_bpm"),
        "bed_gain_db": bed.get("gain_db"),
        "stretch_pct": rel.get("stretch_pct"),
        "ratio_label": rel.get("ratio_label"),
        "top_layer": sep.get("kind"),
        "top_layer_note": sep.get("model"),
        "silence_gaps": plan.get("silence_gaps"),
        "clipped_samples": plan.get("clipped_samples"),
        "checksum": plan.get("checksum"),
    }
    return {k: v for k, v in out.items() if v is not None}


def _append_mashup_index(job: str, record: dict[str, Any]) -> None:
    """One line per finished render, so A/B survives a restart.

    The job registry is memory, and a pairing is judged across days. The index is append-only
    and holds only what the page needs to offer a previous take beside this one.
    """
    root = _mashup_root()
    root.mkdir(parents=True, exist_ok=True)
    entry = {
        "job": job,
        "at": _now(),
        "lead_id": record.get("lead_id"),
        "bed_id": record.get("bed_id"),
        "flavor": record.get("flavor"),
        "out": record.get("out"),
        "url": record.get("url"),
        "lufs": record.get("lufs"),
        "true_peak_db": record.get("true_peak_db"),
        "duration_s": record.get("duration_s"),
        "top_layer": record.get("top_layer"),
        "stretch_pct": record.get("stretch_pct"),
        "master_bpm": record.get("master_bpm"),
    }
    with _mashup_lock, open(_mashup_index(), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def mashup_renders(lead_id: str | None = None, bed_id: str | None = None) -> dict[str, Any]:
    """Finished renders, newest first, optionally narrowed to one pairing."""
    path = _mashup_index()
    rows: list[dict[str, Any]] = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if lead_id and row.get("lead_id") != lead_id:
                continue
            if bed_id and row.get("bed_id") != bed_id:
                continue
            rows.append(row)
    rows.reverse()
    # A render whose file was removed is not a render that can be listened to.
    live = [r for r in rows if r.get("out") and Path(str(r["out"])).is_file()]
    return {"count": len(live), "renders": live[:12], "gone": len(rows) - len(live)}


def mashup_file(token: str) -> Path | None:
    """Resolve a finished mashup by filename. Same traversal rule as the render resolver."""
    name = Path(token).name
    if name != token or not name.endswith(".wav"):
        return None
    candidate = _mashup_root() / name
    return candidate if candidate.is_file() else None


# ----------------------------------------------------------------------------- sets

#: What a set edit may do to the order. Adding a track is deliberately absent: the project store
#: holds recordings with assets, the library catalogue holds preview files, and the two share no
#: path on this machine, so an "add" would write a row whose audio the renderer cannot open. An
#: order edit only moves rows that already carry their own asset, which is a true operation.
SET_OPS = ("move_up", "move_down", "remove")


def _write_order(
    conn: sqlite3.Connection,
    project_id: str,
    order: list[dict[str, Any]],
    default_len: float,
    keylock: str,
    carried: dict[int, tuple[float, str]],
) -> list[dict[str, Any]]:
    """Lay an order back on the grid and write it, transitions included.

    ``start_beat`` is arithmetic, not an opinion: a placement starts one transition shorter than
    the previous one's length. Re-deriving it is exact — checked against the real 41-track
    project, where the recurrence reproduces every stored ``start_beat`` with a residual of 0.0.

    A junction belongs to the track it leaves, so its length and kind travel with that track
    through a move. Re-planning the whole set from the material would silently discard the
    transition lengths and kinds he set by hand in this view, which is the one thing an order
    edit must not do.
    """
    from djset.mix.project import build_transitions, write_transitions
    from djset.mix.sequence import Candidate
    from djset.mix.timeline import BeatGrid, Placement

    cands: list[Any] = []
    placements: list[Any] = []
    kinds: list[str] = []
    start = 0.0
    for i, item in enumerate(order):
        bpm = float(item.get("bpm") or 0.0)
        if bpm <= 0:
            raise ValueError(f"{item.get('title')!r} has no tempo; it cannot be beatmatched")
        duration_s = item.get("duration_s")
        grid = BeatGrid.from_attribute(None, bpm, duration_s)
        n_beats = float(item.get("n_beats") or grid.n_beats or 0.0)
        length, kind = carried.get(i, (default_len, "crossfade"))
        cands.append(
            Candidate(
                recording_id=str(item.get("recording_id") or ""),
                asset_id=str(item.get("asset_id") or ""),
                path=str(item.get("path") or ""),
                title=str(item.get("title") or ""),
                bpm=bpm,
                camelot=item.get("camelot"),
                duration_s=duration_s,
                energy_score=item.get("energy"),
            )
        )
        placements.append(
            Placement(
                index=i,
                recording_id=str(item.get("recording_id") or ""),
                asset_id=str(item.get("asset_id") or ""),
                path=str(item.get("path") or ""),
                bpm=bpm,
                grid=grid,
                start_beat=round(start, 6),
                n_beats=n_beats,
                in_beat=float(item.get("in_beat") or 0.0),
                duration_s=duration_s,
            )
        )
        if i < len(order) - 1:
            if n_beats <= length * 4.0:
                raise ValueError(
                    f"{item.get('title')!r} is too short to overlap the next track "
                    f"({n_beats:.0f} beats against a {length:g}-bar transition)"
                )
            kinds.append(kind)
            start += n_beats - length * 4.0

    transitions = build_transitions(cands, placements, default_len, keylock=keylock, kinds=kinds)
    snapshot = [
        {
            "recording_id": p.recording_id,
            "asset_id": p.asset_id,
            "path": p.path,
            "bpm": p.bpm,
            "camelot": cands[i].camelot,
            "title": cands[i].title,
            "energy": round(cands[i].energy, 4),
            "start_beat": p.start_beat,
            "n_beats": p.n_beats,
            "in_beat": p.in_beat,
            "duration_s": p.duration_s,
            "source": order[i].get("source") or "full",
        }
        for i, p in enumerate(placements)
    ]
    now = _now()
    with conn:
        conn.execute(
            "UPDATE mix_project SET order_json = ?, updated_at = ? WHERE project_id = ?",
            (json.dumps(snapshot), now, project_id),
        )
        conn.execute("DELETE FROM mix_transition WHERE project_id = ?", (project_id,))
        write_transitions(conn, project_id, placements, transitions, now)
    return snapshot


def _load_order(
    conn: sqlite3.Connection, project_id: str
) -> tuple[list[dict[str, Any]], float, dict[int, tuple[float, str]]]:
    row = conn.execute(
        "SELECT order_json, transition_bars, keylock FROM mix_project WHERE project_id = ?",
        (project_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"no mix project {project_id!r}")
    order = _snapshot(row["order_json"])
    if not order:
        raise ValueError("this project has no placements to edit")
    carried = {
        int(t["from_index"]): (float(t["length_bars"]), str(t["kind"]))
        for t in conn.execute(
            "SELECT from_index, length_bars, kind FROM mix_transition WHERE project_id = ?",
            (project_id,),
        )
    }
    return order, float(row["transition_bars"] or 8.0), carried


def set_edit(*, project_id: str, op: str, index: int) -> dict[str, Any]:
    """Move or remove one placement.

    Adding a track is deliberately not an op here. The project store holds recordings with
    assets, the pool holds preview files, and on this machine the two share no path at all, so an
    "add" would write a row whose audio the renderer cannot open. A preview enters a set by
    repointing an existing entry to it, which is a different, verifiable act.
    """
    op = (op or "").strip().lower()
    if op not in SET_OPS:
        raise ValueError(
            f"unknown set edit {op!r}; expected one of {list(SET_OPS)} — a track enters a set by "
            f"repointing an entry to a preview, not by inserting a row"
        )
    conn = _project()
    try:
        order, default_len, carried = _load_order(conn, project_id)
        index = int(index)
        if not 0 <= index < len(order):
            raise KeyError(f"no placement at {index}")
        rows = list(order)
        if op == "remove":
            if len(rows) <= 2:
                raise ValueError(
                    "a mix needs at least two tracks; this one would be left with fewer"
                )
            rows.pop(index)
        else:
            target = index - 1 if op == "move_up" else index + 1
            if not 0 <= target < len(rows):
                raise ValueError("that placement is already at the end of the set")
            rows[index], rows[target] = rows[target], rows[index]
        row = conn.execute("SELECT keylock FROM mix_project WHERE project_id = ?", (project_id,)).fetchone()
        _write_order(conn, project_id, rows, default_len, str(row["keylock"] or "repitch"), carried)
    finally:
        conn.close()
    return {"ok": True, "op": op, "session": data.session()}


def set_repoint(*, project_id: str, index: int, path: str | None = None) -> dict[str, Any]:
    """Point one set entry at a playable preview, on an explicit click.

    The target must be a file inside the preview pool — a repoint is not a general file import.
    Its real duration is measured from the file, because the whole point of the change is that a
    preview is thirty seconds where the full track was five minutes, and the set's arithmetic has
    to be computed from what is actually there. The entry keeps its tempo: the work is the same
    work, and the pool holds no per-file analysis for most of it.

    A match is offered, never applied. Forty of the forty-one entries in the live set have no
    preview at all — the set is 90s alt-rock and the pool is lounge and exotica — so the honest
    answer for most rows is "no preview of this work in the pool", and this call says so.
    """
    conn = _project()
    try:
        order, default_len, carried = _load_order(conn, project_id)
        index = int(index)
        if not 0 <= index < len(order):
            raise KeyError(f"no placement at {index}")
        entry = dict(order[index])
        if path:
            target = Path(path).resolve()
            root = data.PREVIEWS.resolve()
            if root not in target.parents or not target.is_file():
                raise ValueError(f"{path} is not a file in the preview pool")
        else:
            hit = data.match_preview(
                data.display_name(entry.get("title") or "")["artist"],
                data.display_name(entry.get("title") or "")["title"],
            )
            if hit is None:
                raise ValueError(
                    f"no preview of {entry.get('title')!r} in the pool — nothing to repoint to"
                )
            target = Path(hit["path"])
        # ffprobe, not libsndfile: the pool is m4a, which libsndfile cannot open, and a repoint
        # that guessed a duration would put the wrong number into every junction after it.
        from djset.library.scan import ffprobe as ffprobe_media

        media = ffprobe_media(target)
        duration = (media or {}).get("duration_s")
        if not duration:
            raise ValueError(f"cannot read a duration from {target.name}; it will not repoint")
        entry["path"] = str(target)
        entry["duration_s"] = round(float(duration), 3)
        entry["source"] = "preview"
        rows = list(order)
        rows[index] = entry
        row = conn.execute("SELECT keylock FROM mix_project WHERE project_id = ?", (project_id,)).fetchone()
        _write_order(conn, project_id, rows, default_len, str(row["keylock"] or "repitch"), carried)
    finally:
        conn.close()
    return {"ok": True, "repointed": index, "session": data.session()}


_set_exports: dict[str, dict[str, Any]] = {}


def set_export(*, project_id: str, formats: list[str] | None = None) -> dict[str, Any]:
    """Render the set and deliver it through ``djset.mix.export``, in the background.

    The same function ``djset mix export`` calls, on the same project store. A set whose audio is
    gone fails here with the renderer's own words rather than producing files of silence.
    """
    if not data.PROJECT_DB.is_file():
        raise FileNotFoundError(f"no project store at {data.PROJECT_DB}")
    job = uuid.uuid4().hex[:10]
    record: dict[str, Any] = {
        "job": job,
        "state": "running",
        "stage": "starting",
        "started": _now(),
        "project_id": project_id,
    }
    with _mashup_lock:
        _set_exports[job] = record
    threading.Thread(
        target=_run_export,
        args=(job, project_id, formats or ["wav24", "mp3_320"]),
        daemon=True,
    ).start()
    return dict(record)


def export_status(job: str | None = None) -> dict[str, Any]:
    with _mashup_lock:
        if job:
            record = _set_exports.get(job)
            if record is None:
                return {"job": job, "state": "unknown"}
            out = dict(record)
        else:
            latest = sorted(_set_exports.values(), key=lambda r: r["started"])[-5:]
            return {"jobs": [dict(r) for r in latest]}
    if out.get("state") == "running" and out.get("started"):
        out["elapsed_s"] = _elapsed(out["started"])
    return out


def _run_export(job: str, project_id: str, formats: list[str]) -> None:
    def stage(**fields: Any) -> None:
        with _mashup_lock:
            _set_exports[job].update(fields)

    try:
        from djset.mix.export import export_plan

        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        out_dir = data.DATA_ROOT / "gui" / "exports" / f"{project_id[:8]}-{stamp}"
        out_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(data.PROJECT_DB)
        conn.row_factory = sqlite3.Row
        try:
            stage(stage="rendering", out=str(out_dir))
            result = export_plan(conn, project_id, out_dir, formats)
        finally:
            conn.close()
        stage(
            state="done",
            stage="done",
            out=str(out_dir),
            files=[
                {
                    "path": f["path"],
                    "name": Path(f["path"]).name,
                    "format": f["format"],
                    "size_bytes": f["size_bytes"],
                }
                for f in result.get("files", [])
            ],
            cuesheet=result.get("cuesheet"),
            chapters=result.get("chapters"),
            duration_s=(result.get("master") or {}).get("duration_s"),
        )
    except Exception as exc:  # reported, never swallowed
        stage(state="failed", stage="failed", error=f"{type(exc).__name__}: {exc}")


def export_file(job: str, name: str) -> Path | None:
    """Resolve one exported file inside the job's own output directory.

    Only a file this job wrote, inside the directory this job created, is servable. The name is
    reduced to its basename first, so a crafted ``../`` cannot climb out of the job's folder.
    """
    with _mashup_lock:
        record = _set_exports.get(job)
        out = record.get("out") if record else None
    if not out:
        return None
    root = Path(str(out)).resolve()
    candidate = (root / Path(name).name).resolve()
    if root not in candidate.parents or not candidate.is_file():
        return None
    return candidate