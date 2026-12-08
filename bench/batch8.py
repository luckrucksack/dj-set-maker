"""Build a batch of preview-sourced mashups from one spec file, end to end.

Why a driver and not ten hand-runs. Every render in this batch goes through the same seven
steps — ensure the two previews are analysed, mine a loop from the bed with `djset.loops`, cut
that loop out of the *cleaned* bed, tile it to length, render, measure, and re-render to prove
determinism — and a hand-run means ten chances to do step 4 before step 3. The order matters:
a tiled bed must be cleaned as a stem *before* tiling, because tiling first repeats the ghost of
the voice at every loop point and leaves the fit no single reference to work from
(`djset/mashup/loopbed.py`, `docs/deboxing.md`).

The spec is a JSON list. Each entry is one pairing and carries the two preview names (as they
sit in the previews directory), the code, and whether the bed needs its vocal removed. The
driver writes a per-render plan JSON next to the audio, the same shape batch 7 used, so the
numbers can be audited without re-running anything.

    python bench/batch8.py specs.json [--only CODE] [--dry-run]

Nothing here writes inside the repo. Audio goes to the output directory, loop WAVs to the
durable loops directory, plans beside the audio.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from djset.loops.propose import propose_for_track  # noqa: E402
from djset.mashup.bedclean import clean_bed  # noqa: E402
from djset.mashup.build import (  # noqa: E402
    Layer,
    MashupSpec,
    build_mashup,
    layer_clock,
    measure,
)
from djset.mashup.loopbed import (  # noqa: E402
    raw_wrap_residue,
    seam_metrics,
    tile_from_proposal,
)
from djset.store import queries  # noqa: E402

PREVIEWS = Path.home() / ".local/share/djset/library/previews"
STORE = Path.home() / ".local/share/djset/library/previews-store.db"
OUT = Path.home() / "Music/djset-mashups/out/batch8"
M4A = OUT / "m4a"
LOOPS = Path.home() / ".local/share/djset/loops/batch8"
STEMS = Path.home() / ".local/share/djset/library/batch8-stems"
SR = 44100


# ----------------------------------------------------------------------------- store plumbing


def _cli(*args: str, tolerant: bool = False) -> dict:
    """Run the project CLI and return its JSON envelope's `data`.

    `tolerant` keeps going when the envelope reports per-track analyzer errors: one preview that
    cannot supply chords must not stop a batch of ten that never asked for chords.
    """
    cmd = [sys.executable, "-m", "djset", "--db", str(STORE), *args, "--json"]
    proc = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
    try:
        env = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:  # pragma: no cover - surfaced loudly
        raise SystemExit(f"CLI produced no envelope: {proc.stdout[-2000:]} {proc.stderr[-2000:]}") from exc
    if not env.get("ok") and not tolerant:
        raise SystemExit(f"CLI failed: {env.get('errors')}")
    return env.get("data") or {}


def ensure_analysed(names: list[str]) -> dict[str, str]:
    """Scan and analyse the named previews; return {name: track_id}.

    Only the three analyzers a pairing needs are run. `--all` also runs chords, and a preview
    whose harmony is too sparse to chord-track fails the envelope without affecting the grid.
    """
    paths = [str(PREVIEWS / f"{n}.m4a") for n in names]
    for p in paths:
        if not Path(p).exists():
            raise SystemExit(f"missing preview: {p}")
    _cli("scan", *paths)
    # The root `analyze` command takes a repeatable `--analyzer NAME`; `--analyzers` is the
    # `library analyze` spelling and is rejected here. Passing the wrong one with `tolerant=True`
    # turns the whole analysis into a silent no-op -- tracks come back with no attributes at all
    # and the next stage reports "no beat grid" instead of naming the bad flag.
    data = _cli("analyze", "--all", "--analyzer", "tempo", "--analyzer", "key",
                "--analyzer", "energy", tolerant=True)
    if data.get("errors"):
        raise SystemExit(f"analyze reported errors: {data['errors'][:3]}")
    out = {}
    for n, p in zip(names, paths):
        rec = queries.find_by_path(_conn(), p)
        if rec is None:
            raise SystemExit(f"scan did not register {p}")
        out[n] = rec.track_id
    return out


_conn_cache = {}


def _conn():
    import sqlite3

    if "c" not in _conn_cache:
        _conn_cache["c"] = sqlite3.connect(STORE)
        _conn_cache["c"].row_factory = sqlite3.Row
    return _conn_cache["c"]


def track_by_path(name: str) -> str:
    p = str(PREVIEWS / f"{name}.m4a")
    rec = queries.find_by_path(_conn(), p)
    if rec is None:
        raise SystemExit(f"{name} is not in the store")
    return rec.track_id


def grid_of(track_id: str) -> dict:
    attrs = queries.get_attributes(_conn(), track_id)
    if "beat_grid" not in attrs:
        raise SystemExit(f"no beat grid for {track_id[:8]}")
    v = attrs["beat_grid"].value
    return v if isinstance(v, dict) else json.loads(v)


# ----------------------------------------------------------------------------- bed preparation


def separate_bed(name: str, path: Path) -> tuple[Path, Path]:
    """htdemucs two-stem split: returns (instrumental, vocal) WAV paths."""
    dest = STEMS / name
    no_vocals, vocals = dest / "no_vocals.wav", dest / "vocals.wav"
    if no_vocals.exists() and vocals.exists():
        return no_vocals, vocals
    dest.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [sys.executable, "-m", "demucs", "-n", "htdemucs", "--two-stems=vocals",
         "-o", str(dest), str(path)],
        check=True, capture_output=True,
    )
    produced = dest / "htdemucs" / path.stem
    shutil.copyfile(produced / "no_vocals.wav", no_vocals)
    shutil.copyfile(produced / "vocals.wav", vocals)
    shutil.rmtree(dest / "htdemucs")
    return no_vocals, vocals


def load_stereo(path: Path) -> np.ndarray:
    audio, sr = sf.read(str(path), dtype="float32", always_2d=True)
    if sr != SR:
        raise SystemExit(f"{path} is {sr} Hz, expected {SR}")
    return audio


def best_lead_start(beats: list[float], t0: float, period: float, seconds: float,
                    min_render: float = 18.0) -> tuple[float | None, dict]:
    """The bar line whose excerpt sits best on the lead's own grid, measured against that grid.

    The planner enters the lead at its first downbeat. On a preview with a loose intro that beat
    can sit tens of milliseconds off the lattice the rest of the record holds, and a constant
    offset is the one error that does not average out: the whole vocal plays late against the bed
    and it reads as the entry being unplaced.

    The measurement therefore uses the *global* lattice (`t0 + k*period`), not a lattice fitted to
    the excerpt itself. Fitting the excerpt to itself scores a window that is internally steady but
    uniformly 40 ms off the grid as perfect, which is precisely the error to avoid -- an earlier
    version of this did exactly that and the warning it was written to clear came back unchanged.
    """
    if len(beats) < 8:
        return None, {"reason": "too few beats"}
    # A better entry is not worth a shorter render. A 30 s preview asked for 27 s of lead has no
    # spare window at all, and moving the entry into the last 12 s turns a placement fix into a
    # truncated song. So only bar lines that leave at least `min_render` seconds are considered;
    # below that the trade stops being worth it and the planner's own default entry is used,
    # warning and all. `min_render` defaults to 18 s -- long enough to be a mix rather than a
    # fragment -- and an earlier 12 s floor produced a placed but 13.5 s MOON-DISCO.
    need = min(seconds, min_render)
    last = beats[-1]
    cands = []
    for i in range(0, len(beats), 4):
        start = beats[i]
        if last - start < need:
            continue
        end = min(start + seconds, last)
        sel = [b for b in beats if start - 0.02 <= b <= end + 0.02]
        if len(sel) < 4:
            continue
        k = [round((b - t0) / period) for b in sel]
        r = np.array([b - (t0 + n * period) for b, n in zip(sel, k)])
        cands.append({"beat": i, "start_s": round(start, 3), "beats": len(sel),
                      "offset_ms": round(float(start - (t0 + round((start - t0) / period) * period)) * 1000, 2),
                      "residual_ms": round(float(np.sqrt(np.mean(r**2)) * 1000.0), 2)})
    if not cands:
        return None, {"reason": "no bar line leaves enough material"}
    best = min(cands, key=lambda c: c["residual_ms"])
    first = cands[0]
    # A constant offset does not average out, so do not merely choose the least-offset bar line:
    # nudge the entry onto the lattice by the measured offset. The excerpt then starts a few tens
    # of milliseconds early, which is what a DJ does with a record that will not sit, and the
    # vocal lands on the beat instead of after it. The beat index is fractional on purpose.
    corrected = best["beat"] - (best["offset_ms"] / 1000.0) / period
    return max(corrected, 0.0), {
        "chosen": best,
        "first_downbeat": first,
        "phase_nudge_ms": best["offset_ms"],
        "start_beat": round(max(corrected, 0.0), 3),
        "improvement_ms": round(first["residual_ms"] - best["residual_ms"], 2),
        "candidates": len(cands),
        "all_candidates": cands,
    }


def pick_loop(track_id: str, mono_bed: np.ndarray, seconds: float,
              bars: tuple[int, ...] = (2, 4), top: int = 4) -> tuple[dict, dict]:
    """Choose the loop by measuring the tiled result, not by trusting the tool's score.

    The tool scores a window on how well its beats sit on the grid. That is not the question a
    bed asks: a window can be perfectly on the grid and still drop its downbeat when it is tiled,
    which is audible as a hole every loop. So every candidate is tiled at the shortest crossfade
    and measured, and the winner is the one whose joints are silent *and* whose seam downbeat is
    as strong as the loop's interior ones. Longer material wins ties, because fewer joints means
    fewer chances to hear one.
    """
    cands = []
    for n_bars in bars:
        tp = propose_for_track(_conn(), track_id, bar_lengths=(n_bars,), top=top)
        for p in tp.proposals:
            cands.append({
                "start_s": p.start_s, "end_s": p.end_s, "n_bars": p.n_bars,
                "score": p.score, "rank": p.rank, "off_beat_ms": p.off_beat_ms,
                "downbeat_support": p.downbeat_support,
            })
    if not cands:
        raise SystemExit(f"no loop proposal for {track_id[:8]}")

    measured = []
    for c in cands:
        tmp = LOOPS / f"probe-{track_id[:8]}-{int(c['start_s']*1000)}.wav"
        tiled, meta = tile_from_proposal(mono_bed, SR, c, seconds, tmp, xfade_ms=4)
        s = seam_metrics(tiled, SR, meta["loop_samples"], meta["loop_beats"], meta["loop_bars"])
        tmp.unlink()
        measured.append((c, s))
    quiet = [(c, s) for c, s in measured
             if s["click_db_max"] is not None and s["click_db_max"] <= -35.0]
    pool = quiet or measured
    # Downbeat survival first, then length, then the tool's own score.
    best = max(pool, key=lambda cs: (round(cs[1]["onset_db"] or -99.0, 1), cs[0]["n_bars"], cs[0]["score"]))
    return best[0], {"onset_db": best[1]["onset_db"], "click_db_max": best[1]["click_db_max"],
                     "candidates": [{"bars": c["n_bars"], "start_s": round(c["start_s"], 3),
                                     "score": round(c["score"], 3), "onset_db": s["onset_db"],
                                     "click_db_max": s["click_db_max"]} for c, s in measured]}


# ----------------------------------------------------------------------------- one render


def build_one(entry: dict) -> dict:
    code = entry["code"]
    lead_name, bed_name = entry["lead"], entry["bed"]
    lead_id, bed_id = track_by_path(lead_name), track_by_path(bed_name)
    lead_grid, bed_grid = grid_of(lead_id), grid_of(bed_id)

    # --- bed: separate, clean, then tile (this order is not optional)
    bed_src = PREVIEWS / f"{bed_name}.m4a"
    clean_meta = None
    if entry.get("debox"):
        no_vocals, vocals = separate_bed(bed_name, bed_src)
        bed_audio = load_stereo(no_vocals)
        vocal_audio = load_stereo(vocals)
        bed_audio, clean_meta = clean_bed(bed_audio, vocal_audio, sr=SR)
    else:
        from djset.decode import decode_audio

        bed_audio = decode_audio(bed_src, SR, channels=2)

    seconds = entry.get("bed_seconds", 27.0)
    LOOPS.mkdir(parents=True, exist_ok=True)
    mono_bed = bed_audio.mean(axis=1)
    proposal, loop_choice = pick_loop(bed_id, mono_bed, seconds)

    # The crossfade length is a measurement, not a taste: sweep the joints and take the shortest
    # one that gets the click down to the floor the metric can reach without eating the downbeat.
    sweep = []
    for ms in (4, 8, 16, 32, 64):
        tmp = LOOPS / f"loop-{code}-sweep{ms}.wav"
        tiled, m_tmp = tile_from_proposal(mono_bed, SR, proposal, seconds, tmp, xfade_ms=ms)
        s = seam_metrics(tiled, SR, m_tmp["loop_samples"], m_tmp["loop_beats"], m_tmp["loop_bars"])
        sweep.append({"xfade_ms": ms, "click_db_max": s["click_db_max"],
                      "click_db_median": s["click_db_median"], "onset_db": s["onset_db"]})
        tmp.unlink()
    ok = [s for s in sweep if s["click_db_max"] <= -35.0 and s["onset_db"] >= -3.0]
    chosen = ok[0] if ok else min(sweep, key=lambda s: s["click_db_max"])

    bed_path = LOOPS / f"loop-{code}-bar{proposal['n_bars']}-x{chosen['xfade_ms']}ms.wav"
    tiled, loop_meta = tile_from_proposal(mono_bed, SR, proposal, seconds, bed_path,
                                          xfade_ms=chosen["xfade_ms"])
    # Measured on the tiled audio, which is what the metric is written for: the joints as they
    # will be heard, not the untreated source.
    seam = seam_metrics(tiled, SR, loop_meta["loop_samples"], loop_meta["loop_beats"],
                        loop_meta["loop_bars"])
    raw = raw_wrap_residue(mono_bed, SR, proposal["start_s"], proposal["end_s"])
    loop_meta.update({"seam": seam, "raw_wrap": raw, "source": bed_name,
                      "xfade_sweep": sweep, "xfade_chosen": chosen["xfade_ms"],
                      "loop_choice": loop_choice})

    # --- layers
    lead_period = float(lead_grid["period_s"])
    lead_beats = [float(b) for b in lead_grid["beats"]]
    lead_down = [float(b) for b in lead_grid.get("downbeats", [])]

    # Where to enter the lead. The planner's default is the first downbeat.
    # The search walks every bar line and keeps the best-fitting excerpt that still leaves at least
    # `min_lead_seconds` (18 s) of render. Without that floor it buys milliseconds by moving the
    # entry into the tail of a 30 s preview -- it once cut a 25 s render to 11 s, and 13.5 s even
    # with a 12 s floor -- which is placement bought with truncation, not a fix. On leads whose grid
    # does not describe the record (rubato bossa, solo acoustic) no window clears the warning at any
    # length; those were replaced, not re-entered.
    lead_clock = layer_clock(lead_beats, lead_grid.get("bpm"))

    # A beat grid can be stored at half or double the tempo the record actually plays, and the
    # analyser's own bpm is the tiebreak: St. Thomas' grid came back at 209.12 against a measured
    # 104.56, exactly one octave apart. Left alone, every grid beat becomes a rendered beat and the
    # render covers half the musical time -- 12.6 s instead of 25 s, with the vocal at half speed.
    # Fold the grid to the measured tempo before anything is placed against it.
    octaves = round(math.log2(lead_clock.bpm / float(entry["lead_bpm"])))
    if abs(octaves) >= 1:
        step = 2 ** abs(octaves)
        lead_beats = lead_beats[::step]
        lead_down = lead_down[::step] if lead_down else lead_down
        lead_period = 60.0 / (float(entry["lead_bpm"]) if octaves > 0 else lead_clock.bpm / step)
        lead_grid = {**lead_grid, "period_s": lead_period, "bpm": 60.0 / lead_period}
        lead_clock = layer_clock(lead_beats, lead_grid["bpm"])
        print(f"  {code}: grid folded {octaves:+d} octave(s) to {60.0 / lead_period:.2f} BPM")
    if entry.get("search_lead_start"):
        lead_start_beat, start_choice = best_lead_start(
            lead_beats, lead_clock.t0, lead_clock.period, seconds,
            float(entry.get("min_lead_seconds", 18.0)))
    else:
        lead_start_beat, start_choice = None, {"enabled": False}
    if lead_start_beat is not None:
        lead_down = lead_down or [lead_beats[int(round(lead_start_beat))]]
    loop_bpm = loop_meta["loop_bpm"]
    bed_period = 60.0 / loop_bpm
    n_beats = int(np.ceil(seconds / bed_period)) + 2
    bed_beats = [i * bed_period for i in range(n_beats)]
    bed_down = [bed_beats[i] for i in range(0, n_beats, 4)]

    spec = MashupSpec(
        name=code,
        lead=Layer(label=f"{entry['lead_label']}:full", path=str(PREVIEWS / f"{lead_name}.m4a"),
                   role="vocal", beats=lead_beats, downbeats=lead_down,
                   bpm_hint=float(lead_grid.get("bpm", 60.0 / lead_period)),
                   highpass_hz=entry.get("lead_highpass_hz", 150.0),
                   key=entry["lead_camelot"]),
        bed=Layer(label=f"loop-{entry['bed_label']}", path=str(bed_path), role="instrumental",
                  beats=bed_beats, downbeats=bed_down, bpm_hint=loop_bpm,
                  key=entry["bed_camelot"]),
        # Pinned to the lead's measured grid, never to a fitted lattice. Left to fit, the tempo
        # search can pick the double-time lattice on sparse material -- St. Thomas came back at
        # 209 BPM against a measured 104.56 and the render was half length and twice speed.
        master_bpm=60.0 / lead_period,
        lead_start_beat=lead_start_beat,
        seconds=seconds,
        bed_under_lead_db=entry.get("bed_under_lead_db", 3.0),
        target_lufs=-13.0,
        ceiling_db=-1.0,
        notes=entry.get("notes", ""),
    )
    OUT.mkdir(parents=True, exist_ok=True)
    out_path = OUT / entry["filename"]
    plan = build_mashup(spec, out_path)

    # --- verify by measuring the delivered file, and by rendering it twice
    audio, sr = sf.read(str(out_path), dtype="float32", always_2d=True)
    m = measure(audio, sr)  # stereo: a mono fold-down of wide stereo reads ~4 dB low
    again = OUT / (out_path.stem + ".verify.wav")
    build_mashup(spec, again)
    h1 = hashlib.sha256(out_path.read_bytes()).hexdigest()
    h2 = hashlib.sha256(again.read_bytes()).hexdigest()
    again.unlink()

    # Encode the deliverable in the same step as the render. Chris listens to the `.m4a`; a fresh
    # WAV beside a stale `.m4a` is a trap that has already caught this project once -- the WAVs were
    # re-rendered and the encodes were not, so the file he heard was the old mix.
    m4a = M4A / (out_path.stem + ".m4a")
    M4A.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["afconvert", "-f", "m4af", "-d", "aac", "-b", "256000", str(out_path), str(m4a)],
        check=True, capture_output=True,
    )

    plan.update({
        "code": code, "set": entry.get("set"), "lead_file": f"{lead_name}.m4a",
        "bed_file": f"{bed_name}.m4a", "bed_clean": clean_meta, "loop": loop_meta,
        "measured": m, "sha256": h1, "deterministic": h1 == h2,
        "wheel_distance": entry["wheel_distance"], "bpm_cents": entry["bpm_cents"],
        "master_bpm": plan.get("master_bpm"),
        "lead_start_search": start_choice,
    })
    (OUT / f"{code}.plan.json").write_text(json.dumps(plan, indent=2))
    return plan


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--only", default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    entries = json.loads(Path(args.spec).read_text())
    if args.only:
        want = {c.strip() for c in args.only.split(",") if c.strip()}
        entries = [e for e in entries if e["code"] in want]
        if not entries:
            raise SystemExit(f"no entry matches {args.only!r}")
    names = sorted({e["lead"] for e in entries} | {e["bed"] for e in entries})
    print(f"{len(entries)} pairings, {len(names)} previews")
    ids = ensure_analysed(names)
    print("analysed:", ", ".join(f"{n[:18]}={i[:8]}" for n, i in ids.items()))
    if args.dry_run:
        for e in entries:
            print(f"  {e['code']}: {e['lead']} x {e['bed']}")
        return 0
    results = []
    for e in entries:
        plan = build_one(e)
        results.append(plan)
        mm = plan["measured"]
        print(f"{plan['code']:16s} {mm['lufs']:6.2f} LUFS  {mm['true_peak_db']:5.2f} dBTP  "
              f"seam {plan['loop']['seam']['click_db_max']} dB  det={plan['deterministic']}")
    prev = {}
    if (OUT / "batch8.plan.json").exists():
        prev = {p["code"]: p for p in json.loads((OUT / "batch8.plan.json").read_text())}
    for plan in results:
        prev[plan["code"]] = plan
    order = {e["code"]: i for i, e in enumerate(json.loads(Path(args.spec).read_text()))}
    (OUT / "batch8.plan.json").write_text(
        json.dumps(sorted(prev.values(), key=lambda p: order.get(p["code"], 99)), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
