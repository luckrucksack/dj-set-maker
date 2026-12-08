"""Build a six-flavor listening set on one loop, measure every render, ship .m4a only.

    python bench/listening_set.py [source.m4a] [outdir]

Deliverables are .m4a (AAC 192k) plus an .m3u8 in fixed order and measurements.json. WAV
intermediates live in a scratch dir and are removed; nothing but the deliverable is left behind.

Same source loop for all six so the only variable is the flavor. Every render goes through the
master bus at -17 LUFS / -1.0 dBTP, identity included, so nothing is louder than anything else.
-17, not -13: at -13 this brass mix needed 5-6 dB of limiting to reach the target, which is
audible pumping and reads as "loud and flat" rather than as the flavor. At -17 the worst
flavor costs 1.8 dB of gain reduction and all six land within 0.3 LU of each other.

Distinctness is measured two ways, because neither alone answers "can he hear it":
  * spectral deviation in 1/3-octave bands vs identity  -> tone and balance
  * envelope correlation on a 20 ms grid                -> time structure (catches granular smear)
A waveform RMS difference is useless here: every EQ/filter stage rotates phase, so a
phase-rotated copy subtracts as loudly as the signal itself.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import librosa
import numpy as np
import pyloudnorm
import soundfile as sf

from djset.decode import decode_audio
from djset.effects.__main__ import _seam_report, _tile
from djset.effects.engine import RenderResult, _native_sr, render_chain
from djset.effects.flavors import load_flavor
from djset.loops.features import compute_features, median_mel
from djset.loops.grid import Grid, enumerate_windows
from djset.loops.metrics import measure
from djset.loops.score import Scoring, rank, sub_scores
from djset.mix.dsp import true_peak_db

# Rendered from a full-length candidate, never from a preview: a 30-second streaming excerpt can
# begin mid-phrase, so the loop finder ends up aligning bars inside an already-offset window and
# the demo opens mid-bar — which reads as the effect being rushed. The preview cache is also
# pruned once a batch finishes, so anything rendered from it cannot be rebuilt afterwards.
# Chosen by measuring every candidate, not by taste. Of 88 files on disk, the quietest joins
# belong to loop-based records that are dual-mono (Tricky, Dissevelt: side/mid -224 dB), which
# cannot show what a flavor does to a stereo image. Among genuinely stereo sources with a clean
# join this one is the widest and the best-splicing: side/mid -2.9 dB, join -37.4 dB click and
# -19.9 dB step, against -13.2 / -8.2 for the post-punk track this demo started on.
CANDIDATES = Path.home() / "Music/djset-candidates"
DEFAULT_SOURCE = CANDIDATES / "mancini-petergunn.m4a"
DEFAULT_OUT = Path.home() / ".local/share/djset/effects/listening/mancini-petergunn"
SOURCE = DEFAULT_SOURCE
OUT = DEFAULT_OUT
FLAVORS = ["identity", "pingpong-lounge", "exotica-bright", "tape-bed", "radio-edit", "dub-smear"]
# Four bars, tiled twice: one full musical phrase rather than a two-bar stutter. A 2-bar search
# on this source picked a window 34.8 ms off the beat; a 4-bar search picks one 3.8 ms off it,
# so the longer window is also the tighter one. Same 22 s of audio either way.
BARS = 4
REPEATS = 2
# The ranking's `splice` sub-score is computed on features, not on samples, and it does not
# predict a click: the top-ranked window here scored splice 1.00 and measured -13.2 dB at every
# crossfade length. So the shortlist is measured and the quietest join wins, among windows that
# still rank within this fraction of the best (a silent join on a dead window is not a win).
SEAM_CANDIDATES = 8
SEAM_SCORE_FLOOR = 0.60
TARGET_LUFS = -17.0
# The master's own ceiling is -1.0 dBTP, but AAC overshoots on decode: the first delivery put
# one file at -0.85 dBTP, past the guarantee. -1.5 here is the *delivery* ceiling, so what
# comes back out of the encoder is still under -1.0.
CEILING_DB = -1.5


# ---------------------------------------------------------------- signal measures


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(np.asarray(x, dtype=np.float64)))))


def db(x: float) -> float:
    return 20.0 * math.log10(max(abs(x), 1e-12))


def correlation(x: np.ndarray) -> float:
    left, right = x[:, 0].astype(np.float64), x[:, 1].astype(np.float64)
    denom = math.sqrt(float(np.dot(left, left)) * float(np.dot(right, right)))
    return float(np.dot(left, right)) / denom if denom else 0.0


def side_minus_mid_db(x: np.ndarray) -> float:
    mid = 0.5 * (x[:, 0] + x[:, 1])
    side = 0.5 * (x[:, 0] - x[:, 1])
    return db(rms(side) / max(rms(mid), 1e-12))


def centroid(x: np.ndarray, sr: int) -> float:
    mono = x.mean(axis=1)
    mag = np.abs(np.fft.rfft(mono * np.hanning(mono.size)))
    freqs = np.fft.rfftfreq(mono.size, 1.0 / sr)
    return float(np.sum(freqs * mag) / max(float(np.sum(mag)), 1e-12))


BAND_EDGES = [50.0 * 2.0 ** (k / 3.0) for k in range(0, 31)]  # 1/3 octave, 50 Hz .. 16 kHz


def band_levels(x: np.ndarray, sr: int) -> np.ndarray:
    mono = np.asarray(x.mean(axis=1), dtype=np.float64)
    n = 1 << int(math.ceil(math.log2(max(mono.size, 2))))
    spec = np.abs(np.fft.rfft(mono, n)) ** 2 / n
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    out = []
    for lo, hi in zip(BAND_EDGES, BAND_EDGES[1:]):
        sel = (freqs >= lo) & (freqs < hi)
        power = float(spec[sel].sum()) if sel.any() else 1e-20
        out.append(10.0 * math.log10(max(power, 1e-20)))
    return np.asarray(out)


def spectral_deviation_db(a: np.ndarray, b: np.ndarray, sr: int) -> tuple[float, float]:
    """(worst 1/3-octave band difference, rms difference across bands), in dB."""
    la, lb = band_levels(a, sr), band_levels(b, sr)
    diff = la - lb
    return float(np.max(np.abs(diff))), float(np.sqrt(np.mean(diff**2)))


def envelope(x: np.ndarray, sr: int, hop_ms: float = 20.0) -> np.ndarray:
    hop = max(int(sr * hop_ms / 1000.0), 1)
    mono = np.asarray(x.mean(axis=1), dtype=np.float64)
    n = mono.size // hop
    e = np.sqrt(np.mean(mono[: n * hop].reshape(n, hop) ** 2, axis=1))
    return e / max(float(e.max()), 1e-12)


def envelope_correlation(a: np.ndarray, b: np.ndarray, sr: int) -> float:
    ea, eb = envelope(a, sr), envelope(b, sr)
    n = min(ea.size, eb.size)
    ea, eb = ea[:n] - ea[:n].mean(), eb[:n] - eb[:n].mean()
    denom = math.sqrt(float(np.dot(ea, ea)) * float(np.dot(eb, eb)))
    return float(np.dot(ea, eb)) / denom if denom else 0.0


# ---------------------------------------------------------------- grid / loop choice


def grid_for(sr: int, mono: np.ndarray) -> Grid:
    _, beats = librosa.beat.beat_track(y=mono, sr=sr, units="time", trim=False)
    beats = np.asarray(beats, dtype=np.float64)
    period = float(np.median(np.diff(beats)))
    downbeats = beats[::4]
    return Grid(
        first_downbeat_s=float(downbeats[0]),
        period_s=period,
        beats_per_bar=4,
        downbeats=tuple(downbeats.tolist()),
        beats=tuple(beats.tolist()),
        bpm=60.0 / period,
    )


def render_matched(name: str, tiled: np.ndarray, sr: int) -> tuple[RenderResult, float]:
    """Render, then correct the target once for loudness the limiter ate.

    The master measures loudness *before* limiting, so a flavor that limits hard lands below
    target (radio-edit was 1.1 LU short). Asking for the shortfall on a second pass puts every
    file within a tenth of a LU, which is what makes the A/B about the flavor and not the level.
    """
    chain = load_flavor(name).with_master(lufs=TARGET_LUFS, true_peak_db=CEILING_DB, limiter=True)
    result = render_chain(tiled, sr, chain)
    lufs = float(pyloudnorm.Meter(sr).integrated_loudness(result.audio.astype(np.float64)))
    shortfall = TARGET_LUFS - lufs
    # A capped render missed the target because the ceiling would not allow more gain without
    # squashing; asking for the shortfall again just re-caps. Report it, do not chase it.
    capped = any("limiter cap" in w for w in result.report.warnings)
    if abs(shortfall) > 0.15 and not capped:
        target = float(np.clip(TARGET_LUFS + shortfall, -24.0, -6.0))
        chain = load_flavor(name).with_master(lufs=target, true_peak_db=CEILING_DB, limiter=True)
        result = render_chain(tiled, sr, chain)
    return result, shortfall


def main() -> int:
    global SOURCE, OUT
    if len(sys.argv) > 1:
        SOURCE = Path(sys.argv[1]).expanduser()
    if len(sys.argv) > 2:
        OUT = Path(sys.argv[2]).expanduser()
    if not SOURCE.exists():
        raise SystemExit(
            f"source audio not found: {SOURCE}\n"
            "The preview cache under ~/.local/share/djset/library/previews is pruned when a batch "
            "finishes, so a render from it cannot be rebuilt. Pass a path to a full-length file "
            "under ~/Music/djset-candidates/ as the first argument."
        )
    sr = _native_sr(SOURCE)
    audio = np.ascontiguousarray(decode_audio(SOURCE, sr, channels=2), dtype=np.float32)
    mono = np.ascontiguousarray(audio.mean(axis=1, dtype=np.float32), dtype=np.float32)
    grid = grid_for(sr, mono)
    feats = compute_features(mono, sr, grid)
    mel = median_mel(feats)
    cfg = Scoring()
    items = []
    for window in enumerate_windows(grid, feats.duration_s, [BARS]):
        m = measure(window, feats, grid, mel)
        items.append((window, m, sub_scores(m, cfg)))
    ranking = rank(items, cfg, top=SEAM_CANDIDATES)
    if not ranking.accepted:
        raise SystemExit("no loop passed the gates")

    # Measure the actual join on every shortlisted window instead of trusting the proxy score.
    floor = SEAM_SCORE_FLOOR * ranking.accepted[0][2].total
    shortlist = []
    for win, metrics, sc in ranking.accepted:
        if sc.total < floor:
            continue
        seg = np.ascontiguousarray(
            audio[int(round(win.start_s * sr)):int(round(win.end_s * sr))], dtype=np.float32
        )
        trials = {}
        for ms in (4.0, 8.0, 12.0, 16.0, 24.0):
            xf = int(round(ms / 1000.0 * sr))
            tiled_try, joins_try = _tile(seg, REPEATS, xf)
            trials[ms] = (_seam_report(tiled_try, joins_try), xf)
        best_ms = min(trials, key=lambda k: trials[k][0]["worst_click_db"])
        shortlist.append({
            "start_bar": win.start_bar,
            "start_s": round(win.start_s, 3),
            "score": round(sc.total, 3),
            "worst_click_db": round(trials[best_ms][0]["worst_click_db"], 1),
            "window": win,
            "metrics": metrics,
            "scored": sc,
            "segment": seg,
            "trials": trials,
        })
    if not shortlist:
        raise SystemExit("no loop passed the gates")
    shortlist.sort(key=lambda c: c["worst_click_db"])
    pick = shortlist[0]
    window, _metrics, scored = pick["window"], pick["metrics"], pick["scored"]
    segment, seam_trials = pick["segment"], pick["trials"]
    xfade_ms = min(seam_trials, key=lambda k: seam_trials[k][0]["worst_click_db"])
    seam, xfade = seam_trials[xfade_ms]
    tiled, joins = _tile(segment, REPEATS, xfade)

    OUT.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="djset-listening-"))
    rows: list[dict] = []
    renders: dict[str, np.ndarray] = {}
    try:
        for name in FLAVORS:
            result, shortfall = render_matched(name, tiled, sr)
            out_audio = result.audio
            renders[name] = out_audio
            wav = scratch / f"{name}.wav"
            sf.write(str(wav), out_audio, sr, subtype="FLOAT")
            m4a = OUT / f"{FLAVORS.index(name) + 1:02d}-{name}.m4a"
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-c:a", "aac",
                 "-b:a", "192k", "-movflags", "+faststart", str(m4a)],
                check=True,
            )
            wav.unlink()
            file_sr = _native_sr(m4a)
            file_audio = np.ascontiguousarray(
                decode_audio(m4a, file_sr, channels=2), dtype=np.float32
            )
            rows.append(
                {
                    "index": FLAVORS.index(name) + 1,
                    "flavor": name,
                    "file": m4a.name,
                    "description": load_flavor(name).description,
                    "lufs": round(float(pyloudnorm.Meter(file_sr).integrated_loudness(
                        file_audio.astype(np.float64))), 2),
                    "true_peak": round(true_peak_db(file_audio, file_sr), 2),
                    "gain_db": round(result.report.master.gain_db, 2),
                    "limiter_gr_db": round(abs(result.report.master.limiter_gr_db), 2),
                    "correction_db": round(shortfall, 2),
                    "duration_s": round(file_audio.shape[0] / file_sr, 2),
                    "correlation": round(correlation(out_audio), 3),
                    "side_minus_mid_db": round(side_minus_mid_db(out_audio), 1),
                    "centroid_hz": round(centroid(out_audio, sr), 0),
                    "modules": [m.type for m in result.report.modules],
                    "warnings": list(result.report.warnings),
                }
            )

        base = renders["identity"]
        for row in rows:
            if row["flavor"] == "identity":
                row["spectral_worst_db"] = 0.0
                row["spectral_rms_db"] = 0.0
                row["envelope_corr"] = 1.0
                continue
            other = renders[row["flavor"]]
            worst, rms_dev = spectral_deviation_db(other, base, sr)
            row["spectral_worst_db"] = round(worst, 1)
            row["spectral_rms_db"] = round(rms_dev, 1)
            row["envelope_corr"] = round(envelope_correlation(other, base, sr), 3)

        pairs = []
        for i, a in enumerate(FLAVORS):
            for b in FLAVORS[i + 1 :]:
                worst, rms_dev = spectral_deviation_db(renders[a], renders[b], sr)
                pairs.append(
                    {
                        "a": a,
                        "b": b,
                        "spectral_worst_db": round(worst, 1),
                        "spectral_rms_db": round(rms_dev, 1),
                        "envelope_corr": round(envelope_correlation(renders[a], renders[b], sr), 3),
                    }
                )
        pairs.sort(key=lambda p: (p["spectral_rms_db"], -abs(p["envelope_corr"])))

        source = {
            "file": SOURCE.name,
            "bpm": round(grid.bpm, 1),
            "bar_s": round(grid.bar_s, 3),
            "bars": BARS,
            "loop_start_bar": window.start_bar,
            "loop_start_s": round(window.start_s, 3),
            "first_downbeat_s": round(grid.first_downbeat_s, 3),
            "loop_off_beat_ms": round(window.off_beat_s * 1000.0, 1),
            "loop_downbeat_support": round(window.downbeat_support, 2),
            "loop_sub_scores": {k: round(v, 3) for k, v in scored.as_dict().items()},
            "loop_selected_by": "quietest measured join among shortlisted windows",
            "loop_seam_shortlist": [
                {
                    "start_bar": c["start_bar"],
                    "start_s": c["start_s"],
                    "score": c["score"],
                    "worst_click_db": c["worst_click_db"],
                }
                for c in shortlist
            ],
            "loop_s": round(window.duration_s, 3),
            "loop_score": round(scored.total, 3),
            "repeats": REPEATS,
            "rendered_s": round(tiled.shape[0] / sr, 2),
            "xfade_ms": xfade_ms,
            "xfade_trials": {str(k): round(v[0]["worst_click_db"], 1) for k, v in seam_trials.items()},
            "sr": sr,
            "target_lufs": TARGET_LUFS,
            "ceiling_dbtp": CEILING_DB,
        }
        playlist = OUT / "listening-set.m3u8"
        lines = ["#EXTM3U"]
        for row in rows:
            lines.append(f"#EXTINF:{row['duration_s']:.2f},{row['flavor']} — {row['description']}")
            lines.append(row["file"])
        playlist.write_text("\n".join(lines) + "\n")

        summary = {"source": source, "flavors": rows, "pairs": pairs, "seams": seam}
        (OUT / "measurements.json").write_text(json.dumps(summary, indent=2) + "\n")

        print(json.dumps(source, indent=2))
        print()
        print(f"{'flavor':17s} {'LUFS':>6s} {'TP':>6s} {'corr':>6s} {'S-M':>6s} {'cent':>6s} "
              f"{'specW':>6s} {'specRMS':>7s} {'envCorr':>7s}")
        for row in rows:
            print(
                f"{row['flavor']:17s} {row['lufs']:6.2f} {row['true_peak']:6.2f} "
                f"{row['correlation']:6.3f} {row['side_minus_mid_db']:6.1f} "
                f"{row['centroid_hz']:6.0f} {row['spectral_worst_db']:6.1f} "
                f"{row['spectral_rms_db']:7.1f} {row['envelope_corr']:7.3f}"
            )
        print("\nclosest pairs (by broadband spectral difference):")
        for p in pairs[:6]:
            print(f"  {p['a']:17s} vs {p['b']:17s} spec {p['spectral_rms_db']:5.1f} dB "
                  f"(worst band {p['spectral_worst_db']:5.1f})  env {p['envelope_corr']:+.3f}")
        print(f"\nseams: click {seam['worst_click_db']:+.1f} dB, step {seam['worst_step_db']:+.1f} dB "
              f"over {seam['count']} joins at {xfade_ms} ms")
        print(f"wrote {len(rows)} files + playlist to {OUT}")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
