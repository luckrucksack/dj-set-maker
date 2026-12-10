"""Separation quality on our own material: two directions of bleed, and the clock.

The leaderboards measure MUSDB, which is clean studio multitrack. Chris hears failures on
1960s lounge records, rap beds and kid-show covers — dense, reverberant, wide ping-pong
stereo, and sourced from a 30 s AAC preview rather than a lossless master. So this bench does
not rank models on a public dataset; it runs them on the same previews the renders use and
reports what survives.

Three measurements per (track, model):

``bleed_db``
    The repo's reference-free bleed metric (``djset.surgery.bleed``): how much of the bed's
    vocal band is a Wiener-filtered copy of the vocal stem. This is the number Chris hears as
    "the vocal did not come out of the instruments". More negative is cleaner; compare it to
    ``chance_db``, the same fit against a different track's vocal, which is what a wrong
    pairing reads. A number that is not clearly below chance is not a measurement.

``leak_db`` / ``leak_share``
    The bed is handed back to the same separator. Anything it can still pull out is vocal the
    first pass left behind, by the model's own definition of a vocal — no fitting involved.
    This pass is run for one model only (``--leak-model``, default the first), because it
    doubles the cost and the question it answers is about the model we actually ship.

``percussive_share``
    Share of the vocal stem's energy that survives an HPSS percussive split. A clean vocal is
    harmonic; drums, bass and strummed guitars are not. High values mean instruments in the
    vocal stem, the other direction of the same failure.

Files are batched into one separator invocation per model: the checkpoint takes ~45 s to
load and the separation itself ~29 s per 30 s clip on this Mac, so per-file invocations spend
most of their life loading weights. Per-file ``seconds`` therefore excludes the load and is
reported once per model as ``load_seconds``.

Everything is written inside ``djset.proofs.ProofRun`` so a crashed run leaves nothing behind;
``--keep`` preserves one on purpose.

Usage::

    .venv/bin/python bench/separation_eval.py --limit 8
    .venv/bin/python bench/separation_eval.py --models vocals_mel_band_roformer.ckpt \
        mel_band_roformer_kim_ft2_bleedless_unwa.ckpt --json bench/separation-eval.json
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from djset.mashup import pipeline  # noqa: E402
from djset.proofs import ProofRun  # noqa: E402
from djset.surgery import bleed  # noqa: E402

PREVIEWS = Path.home() / ".local" / "share" / "djset" / "library" / "previews"
CLIP_SECONDS = 30.0
_DURATION = re.compile(r"Separation duration: (\d+):(\d+):(\d+)")


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise SystemExit("ffmpeg is required")
    return exe


def _preview(name: str) -> Path:
    """``"Artist - Title [id]"`` (as the spec stores it) → the preview file."""
    path = PREVIEWS / f"{name}.m4a"
    if not path.exists():
        raise SystemExit(f"no preview for {name!r}: {path}")
    return path


def _decode(src: Path, dst: Path) -> None:
    subprocess.run(
        [_ffmpeg(), "-v", "error", "-y", "-i", str(src), "-t", str(CLIP_SECONDS),
         "-ar", "44100", "-ac", "2", "-c:a", "pcm_f32le", str(dst)],
        check=True,
    )


def _separate_many(sources: list[Path], out_dir: Path, model: str) -> tuple[dict[str, Path], float, float]:
    """One separator process for the whole batch.

    Returns ``({source name: vocal stem}, load_seconds, separation_seconds)``. The separator
    logs its own separation time; the remainder of the wall clock is checkpoint load, which is
    why batching matters: 8 clips in one call cost one load, not eight.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    proc = subprocess.run(
        [str(pipeline.SEPARATOR_BIN), "--model_file_dir", str(pipeline.MODEL_DIR),
         "-m", model, "--output_dir", str(out_dir), "--output_format", "WAV",
         "--single_stem", "vocals", *[str(s) for s in sources]],
        capture_output=True, text=True,
    )
    wall = time.perf_counter() - started
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-6:]
        raise SystemExit(f"{model} failed:\n" + "\n".join(tail))
    log = (proc.stdout or "") + (proc.stderr or "")
    sep = 0.0
    for m in _DURATION.finditer(log):
        sep += int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
    stems: dict[str, Path] = {}
    for src in sources:
        # Output naming varies by architecture: "x_(vocals)_model.wav" for RoFormers,
        # "x_(Vocals)_model.wav" for Demucs and the BS-RoFormer conversion. Match on the
        # input stem prefix and "vocal" case-insensitively rather than on an exact pattern.
        got = sorted(
            p for p in out_dir.iterdir()
            if p.suffix == ".wav" and p.stem.startswith(src.stem) and "vocal" in p.name.lower()
        )
        if not got:
            raise SystemExit(f"{model} produced no vocal stem for {src.name}")
        stems[src.stem] = got[0]
    return stems, max(wall - sep, 0.0), sep


def _load(path: Path) -> np.ndarray:
    y, _ = sf.read(str(path), dtype="float32", always_2d=True)
    return y


def _percussive_share(y: np.ndarray) -> float:
    import librosa

    mono = y.mean(axis=1).astype(np.float32)
    if not np.any(mono):
        return 0.0
    _, perc = librosa.effects.hpss(mono, margin=3.0)
    total = float(np.sum(mono.astype(np.float64) ** 2))
    return float(np.sum(perc.astype(np.float64) ** 2) / max(total, 1e-12))


def _db(num: float, den: float) -> float:
    return 10.0 * np.log10(max(num, 1e-12) / max(den, 1e-12))


def _env_corr(a: np.ndarray, b: np.ndarray, sr: int = 44100, frame_ms: float = 50.0) -> float:
    """Correlation of two 50 ms loudness envelopes, dB domain.

    A vocal stem that still carries its own track's instruments moves with the bed, so its
    envelope tracks the bed's. A clean vocal and an unrelated bed move independently. It is a
    proxy, not a measurement of a quantity — reported beside the fitted bleed, never instead
    of it.
    """
    n = int(sr * frame_ms / 1000.0)
    frames = min(len(a), len(b)) // n
    if frames < 8:
        return float("nan")
    ea = np.sum(a[: frames * n].reshape(frames, n, -1) ** 2, axis=(1, 2))
    eb = np.sum(b[: frames * n].reshape(frames, n, -1) ** 2, axis=(1, 2))
    la, lb = 10 * np.log10(np.maximum(ea, 1e-12)), 10 * np.log10(np.maximum(eb, 1e-12))
    if la.std() < 1e-6 or lb.std() < 1e-6:
        return float("nan")
    return float(np.corrcoef(la, lb)[0, 1])


def _fmt(value: float | None, spec: str = "+6.1f") -> str:
    return "  n/a " if value is None else format(value, spec)


def _append(path: Path, row: dict) -> None:
    """Write one row the moment it exists.

    A long measurement that keeps everything in memory loses everything to a restart. Each row
    is appended and flushed to JSONL as soon as it is computed, so an interrupted run still
    leaves the rows it finished, and the final JSON is assembled from those same rows.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(json.dumps(row, default=lambda o: o.item() if hasattr(o, "item") else str(o)))
        fh.write("\n")
        fh.flush()


def evaluate(tracks: list[str], models: list[str], leak_model: str, work: Path,
             jsonl: Path | None = None) -> list[dict]:
    mixes: dict[str, np.ndarray] = {}
    for i, name in enumerate(tracks):
        wav = work / f"{i:02d}.wav"
        _decode(_preview(name), wav)
        mixes[f"{i:02d}"] = _load(wav)
    order = [f"{i:02d}" for i in range(len(tracks))]
    sources = [work / f"{key}.wav" for key in order]

    vocals: dict[str, dict[str, np.ndarray]] = {}
    beds: dict[str, dict[str, np.ndarray]] = {}
    rows: list[dict] = []
    index: dict[tuple[str, str], dict] = {}
    for model in models:
        stems, load_s, sep_s = _separate_many(sources, work / f"stems-{model}", model)
        print(f"\n## {model}  (load {load_s:.0f}s, separation {sep_s:.0f}s for {len(order)} clips)")
        vocals[model] = {}
        beds[model] = {}
        for key in order:
            v1 = _load(stems[key])
            mix = mixes[key]
            bed = mix[: len(v1)] - v1[: len(mix)]
            vocals[model][key] = v1
            beds[model][key] = bed
        # Score this model while its stems are the freshest thing on disk, and write each row
        # out as it is computed. A restart after this point costs no separation work.
        for key in order:
            v1 = vocals[model][key]
            bed = beds[model][key]
            other = next((v for k, v in vocals[model].items() if k != key), None)
            report = bleed.analyse(bed, v1, other_vocals=other)
            row: dict = {
                "track": tracks[int(key)],
                "model": model,
                "bleed": report.as_dict(),
                "percussive_share": round(_percussive_share(v1), 3),
                "env_corr": round(_env_corr(v1, bed), 3),
            }
            rows.append(row)
            index[(model, key)] = row
            if jsonl is not None:
                _append(jsonl, row)
            print(
                f"  {tracks[int(key)][:40]:40s} bleed {_fmt(row['bleed']['bleed_db'])} dB "
                f"(chance {_fmt(row['bleed']['chance_db'])}) "
                f"perc {row['percussive_share']:.2f} "
                f"envr {_fmt(row['env_corr'], '+.2f')}"
            )

    # Leak probe: one extra batch, on the beds of the model we ship. Each result is appended as
    # a second line for the same (track, model); the last line for a pair wins when assembled.
    leak_stems: dict[str, Path] = {}
    bed_dir = work / "beds"
    bed_dir.mkdir(exist_ok=True)
    for key in order:
        path = bed_dir / f"{key}.wav"
        sf.write(str(path), beds[leak_model][key], 44100, subtype="FLOAT")
    if leak_model in models:
        leak_stems, _, _ = _separate_many(
            [bed_dir / f"{k}.wav" for k in order], work / f"leak-{leak_model}", leak_model
        )
    for key in order:
        if key not in leak_stems:
            continue
        row = index[(leak_model, key)]
        v1 = vocals[leak_model][key]
        bed = beds[leak_model][key]
        v2 = _load(leak_stems[key])
        e1 = float(np.sum(v1.astype(np.float64) ** 2))
        e2 = float(np.sum(v2.astype(np.float64) ** 2))
        eb = float(np.sum(bed.astype(np.float64) ** 2))
        row["leak_db"] = round(_db(e2, eb), 2)
        row["leak_share"] = round(e2 / max(e1, 1e-12), 3)
        if jsonl is not None:
            _append(jsonl, row)
        print(
            f"  leak {tracks[int(key)][:40]:40s} {row['leak_db']:+6.1f} dB "
            f"({100 * row['leak_share']:3.0f}% of the first-pass vocal)"
        )
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spec", type=Path, default=REPO / "bench" / "batch8.spec.json")
    ap.add_argument("--models", nargs="+", default=[pipeline.MODEL_DEFAULT])
    ap.add_argument("--leak-model", default=None, help="model for the second-pass leak probe")
    ap.add_argument("--limit", type=int, default=8, help="tracks to measure")
    ap.add_argument("--tracks", nargs="+", default=None,
                    help='explicit track names, e.g. "Artist - Title [id]"')
    ap.add_argument("--json", type=Path, default=None)
    ap.add_argument("--jsonl", type=Path, default=REPO / "bench" / "separation-eval.jsonl",
                    help="rows are appended here as they are computed, so an interrupted run "
                         "keeps what it finished; truncated at the start of each run")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    if not pipeline.SEPARATOR_BIN.exists():
        raise SystemExit(f"no separator at {pipeline.SEPARATOR_BIN}; see pipeline.separate_vocal")

    names: list[str] = []
    if args.tracks:
        names = list(args.tracks)
    elif args.spec.exists():
        for slot in json.loads(args.spec.read_text()):
            for side in ("lead", "bed"):
                if slot.get(side) and slot[side] not in names:
                    names.append(slot[side])
    else:
        names = sorted(p.stem for p in PREVIEWS.glob("*.m4a"))
    tracks = names if args.tracks else names[: args.limit]
    leak_model = args.leak_model or args.models[0]

    rows: list[dict] = []
    args.jsonl.parent.mkdir(parents=True, exist_ok=True)
    args.jsonl.write_text("")
    with ProofRun("separation-eval", keep=args.keep) as run:
        path = run.path
        if path is None:
            raise SystemExit("proof run has no directory")
        print(f"proof run: {path}  ({len(tracks)} tracks x {len(args.models)} models)")
        rows = evaluate(tracks, args.models, leak_model, path, jsonl=args.jsonl)
        if args.json:
            args.json.write_text(
                json.dumps(rows, indent=1,
                           default=lambda o: o.item() if hasattr(o, "item") else str(o))
            )
            print(f"\nwrote {args.json}")

    by_model: dict[str, list[dict]] = {}
    for row in rows:
        by_model.setdefault(row["model"], []).append(row)
    print("\n## summary")
    for model, rs in by_model.items():
        ok = [r for r in rs if r["bleed"]["measurable"]]
        if not ok:
            print(f"  {model:50s} n=0 (nothing measurable)")
            continue
        leaks = [r["leak_db"] for r in ok if "leak_db" in r]
        leak_txt = f"leak median {np.median(leaks):+6.1f} dB " if leaks else ""
        print(
            f"  {model:50s} n={len(ok):2d} "
            f"bleed median {np.median([r['bleed']['bleed_db'] for r in ok]):+6.1f} dB "
            f"worst {max(r['bleed']['bleed_db'] for r in ok):+6.1f} dB "
            f"{leak_txt}"
            f"perc median {np.median([r['percussive_share'] for r in ok]):.2f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
