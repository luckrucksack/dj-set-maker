"""Building and persisting a mix project.

The project row is the source of truth (SPEC §3.2): it snapshots its own order, so editing a
90-minute cut cannot silently rewrite the 45-minute one. Everything the renderer needs is in
`order_json` plus the `mix_transition` rows — a render never re-runs the sequencer.

Tempo policy: each track plays at **its own tempo**, and tempo only moves during a
transition. That is what a DJ does — you do not repitch a whole record to a house number, you
nudge it to meet the next one. It also means the repitch artefacts are confined to the few
bars where both tracks are audible, instead of smeared across the whole set.
"""

from __future__ import annotations

import json
import math
import uuid

from djset.mix.sequence import Candidate
from djset.mix.timeline import BeatGrid, Placement, TempoMap, TempoSegment
from djset.mix.transition import Transition, harmonic_relation, repitch_cents
from djset.store import queries
from djset.store.db import utcnow

DEFAULT_TRANSITION_BARS = 8
MIN_BODY_BARS = 8


def _pct_rank(values: list[float]) -> list[float]:
    """Percentile rank in [0, 1]; ties share their average rank."""
    n = len(values)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg / max(1, n - 1)
        i = j + 1
    return ranks


def candidates_from_library(conn, limit: int | None = None) -> list[Candidate]:
    """Read every analysed track, with its three energy numbers."""
    out: list[Candidate] = []
    for track in queries.list_tracks(conn):
        attrs = queries.get_attributes(conn, track.recording_id)
        if "bpm" not in attrs:
            continue  # unanalysed tracks cannot be sequenced
        bpm = float(attrs["bpm"].value)
        camelot = attrs["camelot"].value if "camelot" in attrs else None
        lufs = float(attrs["lufs"].value) if "lufs" in attrs else None
        onset = float(attrs["onset_density"].value) if "onset_density" in attrs else None
        flux = float(attrs["spectral_flux"].value) if "spectral_flux" in attrs else None
        clarity = float(attrs["pulse_clarity"].value) if "pulse_clarity" in attrs else None
        sections = attrs["energy_profile"].value if "energy_profile" in attrs else []
        out.append(
            Candidate(
                recording_id=track.recording_id,
                asset_id=track.asset_id or "",
                path=str(track.path),
                title=track.path.stem if track.path else track.recording_id,
                bpm=bpm,
                camelot=camelot,
                duration_s=track.duration_s,
                lufs=lufs,
                onset_density=onset,
                spectral_flux=flux,
                pulse_clarity=clarity,
                bpm_confidence=float(attrs["bpm_confidence"].value) if "bpm_confidence" in attrs else None,
                key_confidence=float(attrs["key_confidence"].value) if "key_confidence" in attrs else None,
                sections=sections if isinstance(sections, list) else [],
            )
        )
    if not out:
        return out

    # Raw acoustic energy: loudness dominates, with onset density and spectral flux as
    # supporting evidence. These are measurements, not a genre opinion.
    for c in out:
        parts, weights = [], []
        if c.lufs is not None:
            parts.append(1.0 / (1.0 + math.exp(-(c.lufs + 14.0) / 3.0)))
            weights.append(0.6)
        if c.onset_density is not None:
            parts.append(min(1.0, c.onset_density / 8.0))
            weights.append(0.25)
        if c.spectral_flux is not None:
            parts.append(min(1.0, c.spectral_flux / 0.08))
            weights.append(0.15)
        c.energy_raw = round(sum(p * w for p, w in zip(parts, weights)) / sum(weights), 4) if parts else 0.5

    # Library-relative score: where this track sits among the tracks you actually have.
    ranks = _pct_rank([c.energy_raw or 0.5 for c in out])
    for c, rank in zip(out, ranks):
        c.energy_score = round(rank, 4)
    return out[:limit] if limit else out


def plan_placements(
    order: list[Candidate],
    grids: dict[str, BeatGrid],
    transition_bars: float = DEFAULT_TRANSITION_BARS,
    target_bpm: float | None = None,
    max_tempo_move_pct: float = 8.0,
    sync_within_cents: float = 137.0,
) -> tuple[list[Placement], TempoMap, list[float]]:
    """Lay the order on the master grid and build the tempo map.

    A track contributes `n_beats` beats; the next track starts `L` beats before it ends, so
    the two overlap for exactly the transition. Every number here is an integer or a half
    bar, so nothing lands off the grid.
    """
    if len(order) < 2:
        raise ValueError("a mix needs at least two tracks")
    beat_per_bar = 4.0

    bpms: list[float] = []
    for c in order:
        if not c.bpm:
            raise ValueError(f"track {c.title!r} has no tempo; it cannot be beatmatched")
        bpms.append(c.bpm)
    master = float(target_bpm) if target_bpm else sorted(bpms)[len(bpms) // 2]

    # A tempo move larger than this is a different record, not a mix. Report it, do not hide it.
    moves: list[float] = []
    for a, b in zip(bpms, bpms[1:]):
        moves.append(100.0 * (b - a) / a)

    placements: list[Placement] = []
    start = 0.0
    for i, cand in enumerate(order):
        grid = grids.get(cand.recording_id) or BeatGrid.from_attribute(None, cand.bpm, cand.duration_s)
        available = max(0.0, grid.n_beats)
        # A beat grid can run *past* the end of the file — beat tracking extrapolates, and on
        # the real previews here the last beat lands 405 ms after the audio stops. Laying the
        # placement out to `n_beats` therefore asks the renderer for source time that does not
        # exist: repitch holds the final sample (a constant, which is why it looks fine), and
        # the phase vocoder drops every frame that would start past the end, leaving 360 ms of
        # silence at the tail. Truncate to the audio instead.
        if cand.duration_s:
            over_s = grid.time_at_beat(available) - float(cand.duration_s)
            if over_s > 0:
                available = max(1.0, available - over_s / grid._tail_period())
        length_bars = transition_bars
        if i < len(order) - 1:
            # Never let the transition eat the track: keep a body of at least MIN_BODY_BARS.
            max_len = max(2.0, available - MIN_BODY_BARS * beat_per_bar)
            length_bars = min(length_bars, max_len / beat_per_bar)
            # ...and never ask the incoming track for more overlap than it has: a long
            # transition into a short closer used to push the last tempo segment past its
            # own start, which is an inverted segment, not a mix.
            nxt = order[i + 1]
            nxt_grid = grids.get(nxt.recording_id) or BeatGrid.from_attribute(
                None, nxt.bpm, nxt.duration_s
            )
            nxt_avail = max(0.0, nxt_grid.n_beats)
            if nxt.duration_s:
                over_next = nxt_grid.time_at_beat(nxt_avail) - float(nxt.duration_s)
                if over_next > 0:
                    nxt_avail = max(1.0, nxt_avail - over_next / nxt_grid._tail_period())
            length_bars = min(length_bars, max(1.0, nxt_avail / beat_per_bar - MIN_BODY_BARS))
            length_bars = max(1.0, round(length_bars))
            # Two records that cannot be beat-matched are not blended: they are cut. Forcing a
            # blend across 48 BPM needs a ramp, and a ramp at that size is +823 cents of
            # repitch — nearly an octave, which is a different song, not a transition.
            gap = abs(1200.0 * math.log2((order[i + 1].bpm or bpms[i]) / bpms[i]))
            if gap > sync_within_cents:
                length_bars = 0.0
        n_beats = available
        if i < len(order) - 1:
            n_beats = available
        placements.append(
            Placement(
                index=i,
                recording_id=cand.recording_id,
                asset_id=cand.asset_id,
                path=cand.path,
                bpm=cand.bpm or master,
                grid=grid,
                start_beat=start,
                n_beats=n_beats,
                in_beat=0.0,
                duration_s=cand.duration_s,
            )
        )
        if i < len(order) - 1:
            start += n_beats - length_bars * beat_per_bar
            if start <= placements[-1].start_beat:
                raise ValueError(
                    f"track {cand.title!r} is too short to overlap with the next one "
                    f"({available:.0f} beats available)"
                )

    # Tempo map: constant through each body, linear across each transition.
    segments: list[TempoSegment] = []
    cursor = 0.0
    for i, p in enumerate(placements):
        if i < len(placements) - 1:
            nxt = placements[i + 1]
            ramp_beats = (p.start_beat + p.n_beats) - nxt.start_beat
            body_end = nxt.start_beat
            segments.append(TempoSegment(cursor, body_end, p.bpm, p.bpm))
            if ramp_beats > 0:
                segments.append(TempoSegment(body_end, body_end + ramp_beats, p.bpm, nxt.bpm))
            # ramp_beats == 0 is a tempo step, not a gap: the next segment starts at the same
            # beat with a different tempo, which is exactly what a cut between two tempos is.
            cursor = body_end + ramp_beats
        else:
            segments.append(TempoSegment(cursor, p.start_beat + p.n_beats, p.bpm, p.bpm))
            cursor = p.start_beat + p.n_beats

    tempo = TempoMap(segments)
    return placements, tempo, moves


def build_transitions(
    order: list[Candidate],
    placements: list[Placement],
    transition_bars: float,
    keylock: str = "repitch",
    kinds: list[str] | None = None,
) -> list[Transition]:
    """One transition per adjacent pair, with its curves and its harmonic relation."""
    out: list[Transition] = []
    for i in range(len(placements) - 1):
        a, b = order[i], order[i + 1]
        nxt = placements[i + 1]
        ramp_beats = (placements[i].start_beat + placements[i].n_beats) - nxt.start_beat
        if ramp_beats <= 0:
            # No overlap means no beat sync: nothing is repitched and nothing is blended.
            # A cut is the honest transition when the two records share no tempo.
            kind, ratio, cents = "cut", 1.0, 0.0
        else:
            ratio = (b.bpm / a.bpm) if a.bpm and b.bpm else 1.0
            cents = repitch_cents(a.bpm, b.bpm) if keylock == "repitch" else 0.0
            kind = kinds[i] if kinds and i < len(kinds) else _pick_kind(a, b, ratio)
        out.append(
            Transition(
                from_index=i,
                to_index=i + 1,
                duration_bars=ramp_beats / 4.0,
                kind=kind,
                curve="crossfade" if kind in ("crossfade", "beat_blend", "filter") else "swap",
                strength=100,
                bass_swap_at=0.5,
                bass_gap_beats=2 if kind in ("bass_swap", "volume_swap") else 0,
                phrase_bars=int(min(ramp_beats / 4.0, 8)),
                tempo_ratio=ratio,
                tempo_from=a.bpm,
                tempo_to=b.bpm,
                harmonic=harmonic_relation(a.camelot, b.camelot, cents),
                vocal_overlap=False,
                energy_delta=round(b.energy - a.energy, 3),
                out_beat=placements[i].in_beat + placements[i].n_beats,
                in_beat=0.0,
                filter_sweep=(kind == "filter"),
            )
        )
    return out


def _pick_kind(a: Candidate, b: Candidate, ratio: float) -> str:
    """Choose a transition kind from the material, not from a coin flip.

    Small tempo moves get a plain crossfade; anything where the low end would collide gets a
    bass swap; a big tempo move gets a filter, because that is what hides the beat grid.
    """
    cents = abs(1200.0 * math.log2(ratio)) if ratio > 0 else 0.0
    if cents > 120:
        return "filter"
    same_key = a.camelot and b.camelot and a.camelot[:-1] == b.camelot[:-1]
    if same_key and cents <= 70:
        return "beat_blend"
    return "crossfade"


def save_plan(
    conn,
    name: str,
    order: list[Candidate],
    placements: list[Placement],
    tempo: TempoMap,
    transitions: list[Transition],
    keylock: str = "repitch",
    sample_rate: int = 44100,
    bit_depth: int = 24,
    target_lufs: float | None = None,
) -> dict:
    """Write a Set, a Mix Project and its transitions. Returns the ids."""
    now = utcnow()
    set_id = uuid.uuid4().hex
    project_id = uuid.uuid4().hex

    with conn:
        conn.execute(
            "INSERT INTO mix_set(set_id, name, created_at, updated_at) VALUES (?,?,?,?)",
            (set_id, name, now, now),
        )
        for i, cand in enumerate(order):
            conn.execute(
                "INSERT INTO mix_set_item(set_id, position, recording_id) VALUES (?,?,?)",
                (set_id, i, cand.recording_id),
            )
        snapshot = [
            {
                "recording_id": p.recording_id,
                "asset_id": p.asset_id,
                "path": p.path,
                "bpm": p.bpm,
                "camelot": order[i].camelot,
                "title": order[i].title,
                "energy": round(order[i].energy, 4),
                "start_beat": p.start_beat,
                "n_beats": p.n_beats,
                "in_beat": p.in_beat,
                "duration_s": p.duration_s,
            }
            for i, p in enumerate(placements)
        ]
        conn.execute(
            """INSERT INTO mix_project(project_id, name, source_set_id, order_json, master_tempo,
                    sample_rate, bit_depth, target_lufs, keylock, transition_bars, settings_json,
                    created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                project_id,
                name,
                set_id,
                json.dumps(snapshot),
                tempo.bpm_at(0.0),
                sample_rate,
                bit_depth,
                target_lufs,
                keylock,
                transitions[0].duration_bars if transitions else None,
                json.dumps({"total_beats": tempo.total_beats, "total_seconds": round(tempo.total_seconds, 3)}),
                now,
                now,
            ),
        )
        write_transitions(conn, project_id, placements, transitions, now)
    return {"set_id": set_id, "project_id": project_id}


def write_transitions(conn, project_id, placements, transitions, now=None) -> None:
    """Write one project's transitions, keyed to the placements they join.

    The single statement that turns Transition objects into rows. Reordering a set re-derives its
    junctions, and that path must write the identical columns — two INSERTs for one table drift
    the first time a column is added, and the drift is silent.
    """
    now = now or utcnow()
    for t in transitions:
        conn.execute(
            """INSERT INTO mix_transition(transition_id, project_id, from_index, to_index,
                    start_bar, length_bars, duration_bars, kind, curve, strength, fx_in, fx_out,
                    bass_swap_at, bass_gap_beats, phrase_bars, tempo_ratio, harmonic_json,
                    vocal_overlap, energy_delta, out_beat, in_beat, params_json, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                uuid.uuid4().hex,
                project_id,
                t.from_index,
                t.to_index,
                placements[t.to_index].start_beat / 4.0,
                t.duration_bars,
                t.duration_bars,
                t.kind,
                t.curve,
                t.strength,
                t.fx_in,
                t.fx_out,
                t.bass_swap_at,
                t.bass_gap_beats,
                t.phrase_bars,
                t.tempo_ratio,
                json.dumps(t.harmonic),
                1 if t.vocal_overlap else 0,
                t.energy_delta,
                t.out_beat,
                t.in_beat,
                json.dumps(t.to_params()),
                now,
            ),
        )


def load_plan(conn, project_id: str) -> dict:
    """Read a project back out of the database — the render path never re-sequences."""
    row = conn.execute("SELECT * FROM mix_project WHERE project_id = ?", (project_id,)).fetchone()
    if row is None:
        raise KeyError(f"no mix project {project_id!r}")
    snapshot = json.loads(row["order_json"])
    transitions = []
    for tr in conn.execute(
        "SELECT * FROM mix_transition WHERE project_id = ? ORDER BY from_index", (project_id,)
    ).fetchall():
        transitions.append(
            Transition.from_params(
                tr["from_index"], tr["to_index"], tr["duration_bars"], tr["kind"], json.loads(tr["params_json"])
            )
        )
    return {"project": dict(row), "order": snapshot, "transitions": transitions}


def plan_from_snapshot(conn, project_id: str) -> dict:
    """Reconstruct placements + tempo map from a stored project, for rendering."""
    data = load_plan(conn, project_id)
    placements: list[Placement] = []
    for i, item in enumerate(data["order"]):
        attrs = queries.get_attributes(conn, item["recording_id"])
        grid_attr = attrs["beat_grid"].value if "beat_grid" in attrs else None
        grid = BeatGrid.from_attribute(grid_attr, item.get("bpm"), item.get("duration_s"))
        placements.append(
            Placement(
                index=i,
                recording_id=item["recording_id"],
                asset_id=item["asset_id"],
                path=item["path"],
                bpm=item["bpm"],
                grid=grid,
                start_beat=item["start_beat"],
                n_beats=item["n_beats"],
                in_beat=item.get("in_beat", 0.0),
                duration_s=item.get("duration_s"),
            )
        )
    segments: list[TempoSegment] = []
    cursor = 0.0
    for i, p in enumerate(placements):
        if i < len(placements) - 1:
            nxt = placements[i + 1]
            ramp = (p.start_beat + p.n_beats) - nxt.start_beat
            segments.append(TempoSegment(cursor, nxt.start_beat, p.bpm, p.bpm))
            segments.append(TempoSegment(nxt.start_beat, nxt.start_beat + ramp, p.bpm, nxt.bpm))
            cursor = nxt.start_beat + ramp
        else:
            segments.append(TempoSegment(cursor, p.start_beat + p.n_beats, p.bpm, p.bpm))
            cursor = p.start_beat + p.n_beats
    return {
        "project": data["project"],
        "order": data["order"],
        "transitions": data["transitions"],
        "placements": placements,
        "tempo": TempoMap(segments),
    }