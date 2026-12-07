"""The renderer: one conductor, one code path.

There is deliberately **no separate preview path**. `render()` takes a beat span; the CLI
passes the whole project, an editor passes a window, and both get identical samples for the
same span because it is the same function. A preview that renders differently from the final
is a preview that lies, and every "it sounded fine in the editor" bug comes from that split.

Per track the order is: read -> keylock (position mapping) -> EQ (bass/mid/high, filter) ->
volume -> sum into the master. EQ comes after keylock because the filter should act on what
is actually heard, not on a source that was never played.

Memory: one track is held at a time (ClubCraft's note — mix stems before the stretcher, one
stretcher per deck). The master buffer is the only thing that scales with mix length.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import soundfile as sf

from djset.mix.dsp import apply_eq, apply_lowpass, db_to_gain, limit
from djset.mix.keylock import get_stretcher
from djset.mix.project import plan_from_snapshot

_EPS = 1e-9


@dataclass(slots=True)
class RenderResult:
    path: str
    sample_rate: int
    channels: int
    duration_s: float
    peak_db: float
    true_peak_db: float
    rms_db: float
    lufs: float | None
    clipped_samples: int
    silence_gaps: list[dict]
    sections: list[dict]
    keylock: str
    master_bpm: float
    checksum: str
    gain_reduction_db: float
    track_count: int
    beats: float
    span_beats: tuple[float, float] = (0.0, 0.0)

    def as_dict(self) -> dict:
        return {
            "path": self.path,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "duration_s": round(self.duration_s, 3),
            "peak_db": round(self.peak_db, 2),
            "true_peak_db": round(self.true_peak_db, 2),
            "rms_db": round(self.rms_db, 2),
            "lufs": None if self.lufs is None else round(self.lufs, 2),
            "clipped_samples": self.clipped_samples,
            "silence_gaps": self.silence_gaps,
            "sections": self.sections,
            "keylock": self.keylock,
            "master_bpm": round(self.master_bpm, 2),
            "checksum": self.checksum,
            "gain_reduction_db": round(self.gain_reduction_db, 2),
            "track_count": self.track_count,
            "beats": round(self.beats, 2),
            "span_beats": [round(x, 2) for x in self.span_beats],
        }


def _load_audio(path: str, sr: int) -> np.ndarray:
    """Read a file as stereo float32 at `sr` through the same decoder ingest uses.

    The renderer used to call libsndfile directly, which cannot open `.m4a` at all — so a
    library that ingested and analysed fine failed at the last step, on the format most real
    files are in. One decoder, one answer.
    """
    from djset.decode import decode_audio

    return decode_audio(path, sr, channels=2)


def _times_at_beats(grid, beats: np.ndarray) -> np.ndarray:
    """Vectorised BeatGrid.time_at_beat over an array of fractional beats."""
    n = len(grid.beats)
    if n == 0:
        return beats * grid.beat_period
    idx = np.arange(n, dtype=np.float64)
    out = np.interp(beats, idx, np.asarray(grid.beats, dtype=np.float64))
    over = beats > (n - 1)
    if np.any(over):
        out[over] = grid.beats[-1] + (beats[over] - (n - 1)) * grid._tail_period()
    under = beats < 0
    if np.any(under):
        first = grid.beats[1] - grid.beats[0] if n > 1 else grid.beat_period
        out[under] = grid.beats[0] + beats[under] * first
    return out


def _beats_vector(tempo, t: np.ndarray) -> np.ndarray:
    """beat_at() over an array, evaluated per tempo segment rather than per sample.

    Each segment is monotonic, so we locate the segment once for a whole span and apply the
    closed form. A per-sample Python loop over 15 minutes of audio would dominate the render.
    """
    out = np.empty(t.shape, dtype=np.float64)
    starts = [0.0]
    acc = 0.0
    for seg in tempo.segments:
        acc += seg.seconds_of()
        starts.append(acc)
    idx = np.searchsorted(np.array(starts[1:]), t, side="left")
    for k, seg in enumerate(tempo.segments):
        mask = idx == k
        if not np.any(mask):
            continue
        dt = t[mask] - starts[k]
        # The segment owns its own inverse, so a linear ramp and an S-curve ramp take the same
        # path here and the renderer never learns which one it is looking at.
        out[mask] = seg.b0 + seg.beats_at_offsets(dt)
    return out


def render(
    conn,
    project_id: str,
    out_path: str | Path,
    keylock: str | None = None,
    sample_rate: int | None = None,
    target_lufs: float | None = None,
    ceiling_db: float = -1.0,
    start_beat: float | None = None,
    end_beat: float | None = None,
    measure: bool = True,
) -> RenderResult:
    """Render a stored project (or one beat span of it) to a continuous WAV."""
    plan = plan_from_snapshot(conn, project_id)
    project = plan["project"]
    placements = plan["placements"]
    tempo = plan["tempo"]
    transitions = plan["transitions"]
    mode = keylock or project.get("keylock") or "repitch"
    sr = int(sample_rate or project.get("sample_rate") or 44100)

    span_a = 0.0 if start_beat is None else float(start_beat)
    span_b = tempo.total_beats if end_beat is None else float(end_beat)
    if span_b <= span_a:
        raise ValueError(f"empty render span: {span_a}..{span_b}")
    # Snap the span start to the sample grid. Otherwise every relative offset in a window
    # render is a fraction of a sample off the full render's, and the curves land one sample
    # early or late — which is invisible until you diff the two and see transients disagree.
    # Snap to whole samples *before* subtracting, and keep the offset integral. Rounding
    # (seconds_at(b) - t0) instead lets every beat land one sample differently between a
    # window render and a full one, which shifts each placement's block grid and shows up as
    # a six-sample ramp at the knee of a curve.
    t0_samples = int(round(tempo.seconds_at(span_a) * sr))
    t0 = t0_samples / sr
    total = int(round(tempo.seconds_at(span_b) * sr)) - t0_samples
    if total <= 0:
        raise ValueError("project has no duration in this span")

    stretcher = get_stretcher(mode)
    master = np.zeros((total, 2), dtype=np.float32)

    def to_sample(beat: float) -> int:
        return int(round(tempo.seconds_at(beat) * sr)) - t0_samples

    for i, placement in enumerate(placements):
        out_s = max(0, min(total, to_sample(placement.start_beat)))
        out_e = max(0, min(total, to_sample(placement.end_beat)))
        n_out = out_e - out_s
        if n_out <= 0:
            continue
        src = _load_audio(placement.path, sr)

        # Absolute source position per output sample. Nothing is accumulated, so a tempo ramp
        # cannot drift: sample k always maps to the same source instant, however long the mix.
        t_abs = (np.arange(n_out, dtype=np.float64) + out_s) / sr + t0
        beats = _beats_vector(tempo, t_abs)
        src_beats = placement.in_beat + (beats - placement.start_beat)
        src_pos = (_times_at_beats(placement.grid, src_beats) * sr).astype(np.float32)

        vol = np.ones(n_out, dtype=np.float64)
        bass = np.ones(n_out, dtype=np.float64)
        mid = np.ones(n_out, dtype=np.float64)
        high = np.ones(n_out, dtype=np.float64)
        cutoff = np.full(n_out, np.nan, dtype=np.float64)

        for tr in transitions:
            if tr.to_index == i:
                side = "in"
                start_beat = placements[tr.to_index].start_beat
            elif tr.from_index == i:
                side = "out"
                start_beat = placements[tr.to_index].start_beat
            else:
                continue
            end_beat = start_beat + tr.duration_bars * 4.0
            rs, re_ = to_sample(start_beat), to_sample(end_beat)
            a, b = max(rs, out_s), min(re_, out_e)
            if b <= a:
                continue
            region_len = max(1, re_ - rs)
            curves = tr.render_curves(region_len)
            lo, hi, off = a - out_s, b - out_s, a - rs
            seg = hi - lo
            vol[lo:hi] = curves[side]["volume"][off : off + seg]
            bass[lo:hi] = curves[side]["bass"][off : off + seg]
            mid[lo:hi] = curves[side]["mid"][off : off + seg]
            high[lo:hi] = curves[side]["high"][off : off + seg]
            lp = curves[side]["lowpass_hz"]
            if lp is not None:
                cutoff[lo:hi] = lp[off : off + seg]

        # Keylock. Both modes read the same absolute positions; only the timbre differs.
        # The frame grid is anchored to the *project* timeline, not to this buffer, so a
        # window render and a full render put their analysis frames in the same places.
        chunk = stretcher.render(src, src_pos, grid_offset=t0_samples + out_s)
        # DSP block grids are anchored to the project timeline for the same reason the
        # stretcher's frame grid is: a window render must land on the same instants as the
        # full render, or the two agree only to within one block.
        abs_lo = t0_samples + out_s
        chunk = apply_eq(chunk, sr, bass, "bass", grid_offset=abs_lo)
        chunk = apply_eq(chunk, sr, mid, "mid", grid_offset=abs_lo)
        chunk = apply_eq(chunk, sr, high, "high", grid_offset=abs_lo)
        if not np.all(np.isnan(cutoff)):
            # The filter is live only inside a filter transition; elsewhere it is bypassed by
            # a cutoff above Nyquist, which is cheaper than branching per sample.
            chunk = apply_lowpass(
                chunk, sr, np.where(np.isnan(cutoff), 18000.0, cutoff), grid_offset=abs_lo
            )

        master[out_s:out_e] += chunk * vol[:, None].astype(np.float32)

    if target_lufs is not None:
        measured = _lufs(master, sr)
        if measured is not None:
            master *= db_to_gain(target_lufs - measured)
    limited = limit(master, sr, ceiling_db=ceiling_db)
    audio = limited.audio

    # A 50 ms fade at the very end. The last track is cut at a bar line and cutting mid-wave
    # is a click; this is the one unconditional fade in the renderer.
    fade = min(int(sr * 0.05), len(audio))
    if fade > 0:
        audio[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)[:, None]

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    sf.write(out, audio, sr, subtype="PCM_24" if project.get("bit_depth") == 24 else "PCM_16")

    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    rms = float(np.sqrt(np.mean(np.square(audio, dtype=np.float64)))) if audio.size else 0.0
    clipped = int(np.count_nonzero(np.abs(audio) >= 0.999))

    return RenderResult(
        path=str(out),
        sample_rate=sr,
        channels=int(audio.shape[1]),
        duration_s=len(audio) / sr,
        peak_db=20 * math.log10(max(peak, 1e-9)),
        # Sample peak and true peak are different numbers and the difference is the point:
        # the ceiling is checked on the oversampled signal, which is what a converter sees.
        true_peak_db=limited.true_peak_db,
        rms_db=20 * math.log10(max(rms, 1e-9)),
        lufs=_lufs(audio, sr) if measure else None,
        clipped_samples=clipped,
        silence_gaps=_silence_gaps(audio, sr),
        sections=_sections(plan, audio, sr, tempo, t0) if measure else [],
        keylock=mode,
        master_bpm=float(project.get("master_tempo") or 0.0),
        checksum=_sha256(out),
        gain_reduction_db=limited.gain_reduction_db,
        track_count=len(placements),
        beats=tempo.total_beats,
        span_beats=(span_a, span_b),
    )


def _lufs(audio: np.ndarray, sr: int) -> float | None:
    try:
        import pyloudnorm as pyln

        return float(pyln.Meter(sr).integrated_loudness(audio))
    except Exception:
        return None


def _sections(plan, audio: np.ndarray, sr: int, tempo, t0: float) -> list[dict]:
    """Per-track and per-transition RMS/peak, which is how a mix is actually checked."""
    placements = plan["placements"]
    order = plan["order"]
    transitions = plan["transitions"]

    def stats(a: float, b: float) -> dict:
        i, j = int(max(0, a * sr)), int(min(len(audio), b * sr))
        seg = audio[i:j]
        if seg.size == 0:
            return {"rms_db": None, "peak_db": None}
        rms = float(np.sqrt(np.mean(np.square(seg, dtype=np.float64))))
        peak = float(np.max(np.abs(seg)))
        return {
            "rms_db": round(20 * math.log10(max(rms, 1e-9)), 2),
            "peak_db": round(20 * math.log10(max(peak, 1e-9)), 2),
        }

    out: list[dict] = []
    for i, p in enumerate(placements):
        start_s = tempo.seconds_at(p.start_beat) - t0
        end_s = tempo.seconds_at(p.end_beat) - t0
        body_start, body_end = start_s, end_s
        for tr in transitions:
            if tr.to_index == i:
                body_start = max(
                    body_start, tempo.seconds_at(p.start_beat + tr.duration_bars * 4) - t0
                )
            if tr.from_index == i:
                body_end = min(
                    body_end, tempo.seconds_at(p.end_beat - tr.duration_bars * 4) - t0
                )
        out.append(
            {
                "kind": "track",
                "index": i,
                "title": order[i].get("title") or p.recording_id[:8],
                "start_s": round(body_start, 3),
                "end_s": round(body_end, 3),
                "duration_s": round(max(0.0, body_end - body_start), 3),
                **stats(body_start, body_end),
            }
        )
    for tr in transitions:
        start_beat = placements[tr.to_index].start_beat
        a = tempo.seconds_at(start_beat) - t0
        b = tempo.seconds_at(start_beat + tr.duration_bars * 4) - t0
        out.append(
            {
                "kind": "transition",
                "index": tr.to_index,
                "title": f"{order[tr.from_index].get('title', '?')} -> {order[tr.to_index].get('title', '?')}",
                "detail": tr.kind,
                "start_s": round(a, 3),
                "end_s": round(b, 3),
                "duration_s": round(b - a, 3),
                **stats(a, b),
            }
        )
    out.sort(key=lambda s: s["start_s"])
    return out


def _silence_gaps(
    audio: np.ndarray, sr: int, threshold_db: float = -60.0, min_ms: float = 120.0
) -> list[dict]:
    """Runs that are effectively silent. A mix should have none inside its body."""
    if audio.size == 0:
        return []
    mono = np.max(np.abs(audio), axis=1)
    quiet = mono < db_to_gain(threshold_db)
    min_run = int(sr * min_ms / 1000.0)
    gaps: list[dict] = []
    i, n = 0, quiet.shape[0]
    while i < n:
        if not quiet[i]:
            i += 1
            continue
        j = i
        while j < n and quiet[j]:
            j += 1
        if j - i >= min_run:
            gaps.append({"start_s": round(i / sr, 3), "duration_ms": round((j - i) * 1000 / sr, 1)})
        i = j
    return gaps


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def record_render(conn, project_id: str, result: RenderResult, job_id: str | None = None) -> str:
    """Persist what was actually produced, measurements included."""
    import uuid

    from djset.store.db import utcnow

    render_id = uuid.uuid4().hex
    with conn:
        conn.execute(
            """INSERT INTO render(render_id, project_id, job_id, path, status, format, sample_rate,
                    bit_depth, duration_ms, true_peak_db, lufs, checksum, keylock, master_bpm,
                    analysis_json, created_at, finished_at)
               VALUES (?,?,?,?,'done','wav',?,24,?,?,?,?,?,?,?,?,?)""",
            (
                render_id,
                project_id,
                job_id,
                result.path,
                result.sample_rate,
                int(round(result.duration_s * 1000)),
                result.peak_db,
                result.lufs,
                result.checksum,
                result.keylock,
                result.master_bpm,
                json.dumps(result.as_dict()),
                utcnow(),
                utcnow(),
            ),
        )
    return render_id
