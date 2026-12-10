"""Three probes on our own records, each answering one sentence of §8 of separation-sota.md.

1. ``dereverb`` — does a de-reverb pass *before* separation move the vocal bleed floor on the
   material that fails hardest? Same clips, same scorer, only the input changes.
2. ``drums`` — is MDX23C DrumSep a real drum split on our material, or a registry entry? Scores
   the summed drum stems against the known vocal stem, and reports what share of the mix each
   drum stem carries.
3. ``models`` — the second opinion on the four failing records, scored on one consistent chance
   floor, so the flag-and-re-run rule has numbers behind it.

Same evidence rules as ``separation_eval.py``: every audio artefact lives inside a
``djset.proofs.ProofRun`` and is deleted on exit, and each row is appended to JSONL the moment
it is computed so a restart keeps what it finished. Separations are batched per model — the
checkpoint load dominates at 30 s clips.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

BENCH = Path(__file__).resolve().parent
REPO = BENCH.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(BENCH))

from djset.mashup import pipeline  # noqa: E402
from djset.proofs import ProofRun  # noqa: E402
from djset.surgery import bleed  # noqa: E402
from separation_eval import (  # noqa: E402
    CLIP_SECONDS,
    _append,
    _db,
    _decode,
    _env_corr,
    _load,
    _percussive_share,
    _preview,
)

DRUM_STEMS = ("kick", "snare", "toms", "hh", "ride", "crash")


def separate(sources: list[Path], out_dir: Path, model: str,
             single_stem: str | None = None) -> dict[str, list[Path]]:
    """One separator process for the batch; returns every WAV each source produced."""
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [str(pipeline.SEPARATOR_BIN), "--model_file_dir", str(pipeline.MODEL_DIR),
           "-m", model, "--output_dir", str(out_dir), "--output_format", "WAV"]
    if single_stem:
        cmd += ["--single_stem", single_stem]
    cmd += [str(s) for s in sources]
    started = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True)
    wall = time.perf_counter() - started
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-8:]
        raise SystemExit(f"{model} failed (exit {proc.returncode}):\n" + "\n".join(tail))
    got: dict[str, list[Path]] = {}
    for src in sources:
        stems = sorted(p for p in out_dir.iterdir()
                       if p.suffix == ".wav" and p.stem.startswith(src.stem))
        if not stems:
            raise SystemExit(f"{model} produced nothing for {src.name}")
        got[src.stem] = stems
    print(f"  {model}: {wall:.0f}s for {len(sources)} clips -> "
          f"{sum(len(v) for v in got.values())} stems")
    return got


def pick_dry(stems: list[Path], source: Path) -> Path:
    """The de-reverb models name their output by convention; pick the dry one and say which."""
    names = [p.name.lower() for p in stems]
    for want in ("dry", "no_reverb", "noreverb", "novocalreverb", "instrumental"):
        for p in stems:
            if want in p.name.lower():
                return p
    # Fall back to the stem that is not the wet/reverb side, and say so in the log.
    others = [p for p in stems if not any(w in p.name.lower() for w in ("wet", "reverb"))]
    if others:
        print(f"  (no 'dry' in {names}; using {others[0].name})")
        return others[0]
    raise SystemExit(f"cannot identify the dry stem among {names} for {source.name}")


def score(tracks: list[str], vocals: dict[str, np.ndarray], beds: dict[str, np.ndarray],
          model: str, probe: str, extra: dict[str, dict] | None = None) -> list[dict]:
    rows = []
    for key in sorted(vocals):
        other = next((v for k, v in vocals.items() if k != key), None)
        report = bleed.analyse(beds[key], vocals[key], other_vocals=other)
        row = {
            "track": tracks[int(key)],
            "model": model,
            "probe": probe,
            "bleed": report.as_dict(),
            "percussive_share": round(_percussive_share(vocals[key]), 3),
            "env_corr": round(_env_corr(vocals[key], beds[key]), 3),
        }
        if extra and key in extra:
            row.update(extra[key])
        rows.append(row)
        _append(JSONL, row)
        chance = row["bleed"]["chance_db"]
        chance_text = "n/a" if chance is None else f"{chance:+.1f}"
        print(f"  {tracks[int(key)][:36]:36s} bleed {row['bleed']['bleed_db']:+.1f} dB "
              f"(chance {chance_text}) envr {row['env_corr']:+.2f}")
    return rows


JSONL: Path = Path("/dev/null")


def probe_dereverb(tracks: list[str], work: Path, model: str) -> list[dict]:
    sources = []
    for i, name in enumerate(tracks):
        wav = work / f"{i:02d}.wav"
        _decode(_preview(name), wav)
        sources.append(wav)
    print(f"\n## dereverb: {model} then {pipeline.MODEL_DEFAULT}")
    dry = separate(sources, work / "dry", model)
    dry_sources = []
    for i, src in enumerate(sources):
        p = pick_dry(dry[src.stem], src)
        dst = work / f"{i:02d}-dry.wav"
        sf.write(str(dst), _load(p)[: int(CLIP_SECONDS * 44100)], 44100, subtype="FLOAT")
        dry_sources.append(dst)
    stems = separate(dry_sources, work / "vocals-dry", pipeline.MODEL_DEFAULT, "vocals")
    vocals, beds = {}, {}
    for i, src in enumerate(sources):
        v = _load(stems[dry_sources[i].stem][0])
        mix = _load(src)
        vocals[f"{i:02d}"] = v
        beds[f"{i:02d}"] = mix[: len(v)] - v[: len(mix)]
    return score(tracks, vocals, beds, f"{model} -> {pipeline.MODEL_DEFAULT}", "dereverb")


def _stem_label(path: Path) -> str:
    """The model's own stem name: the parenthesised token, else the whole stem."""
    found = re.findall(r"\(([^)]+)\)", path.stem)
    return (found[-1] if found else path.stem).strip().lower()


def probe_drums(tracks: list[str], work: Path, drum_model: str) -> list[dict]:
    sources = []
    for i, name in enumerate(tracks):
        wav = work / f"{i:02d}.wav"
        _decode(_preview(name), wav)
        sources.append(wav)
    print(f"\n## drums: {drum_model} (+ {pipeline.MODEL_DEFAULT} for the vocal reference)")
    drums = separate(sources, work / "drums", drum_model)
    vocs = separate(sources, work / "vocals", pipeline.MODEL_DEFAULT, "vocals")
    vocals, beds, extra = {}, {}, {}
    for i, src in enumerate(sources):
        key = f"{i:02d}"
        v = _load(vocs[key][0])
        mix = _load(src)
        vocals[key] = v
        total = float(np.sum(mix.astype(np.float64) ** 2))
        shares, names, perc = {}, [], {}
        drum_sum = np.zeros_like(v)
        chosen = None
        for p in drums[key]:
            y = _load(p)
            drum_sum[: len(y)] += y[: len(drum_sum)]
            label = _stem_label(p)
            names.append(label)
            shares[label] = round(float(np.sum(y.astype(np.float64) ** 2)) / max(total, 1e-12), 3)
            perc[label] = round(_percussive_share(y), 3)
            if "drum" in label:
                chosen = y
        # A model with a single drum stem is scored on that stem; a model that splits drums into
        # parts is scored on their sum, because the sum is what the pipeline would render.
        bed = chosen if chosen is not None else drum_sum
        beds[key] = bed
        bed_energy = float(np.sum(bed.astype(np.float64) ** 2))
        extra[key] = {"drum_stems": names, "drum_energy_share": shares,
                      "drum_percussive_share": perc,
                      "scored_bed": "single drum stem" if chosen is not None else "sum of stems",
                      "drum_sum_vs_mix_db": round(_db(bed_energy, total), 2)}
    return score(tracks, vocals, beds, f"{drum_model} (drums vs vocal)", "drums", extra)


def probe_models(tracks: list[str], work: Path, models: list[str]) -> list[dict]:
    sources = []
    for i, name in enumerate(tracks):
        wav = work / f"{i:02d}.wav"
        _decode(_preview(name), wav)
        sources.append(wav)
    rows = []
    for model in models:
        print(f"\n## model: {model}")
        stems = separate(sources, work / f"stems-{model}", model, "vocals")
        vocals, beds = {}, {}
        for i, src in enumerate(sources):
            key = f"{i:02d}"
            v = _load(stems[key][0])
            mix = _load(src)
            vocals[key] = v
            beds[key] = mix[: len(v)] - v[: len(mix)]
        rows += score(tracks, vocals, beds, model, "models")
    return rows


def main() -> int:
    global JSONL
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", choices=["dereverb", "drums", "models"], required=True)
    ap.add_argument("--tracks", nargs="+", required=True)
    ap.add_argument("--dereverb-model", default="dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt")
    ap.add_argument("--drum-model", default="MDX23C-DrumSep-aufr33-jarredou.ckpt")
    ap.add_argument("--models", nargs="+", default=["htdemucs_ft.yaml"])
    ap.add_argument("--jsonl", type=Path, default=BENCH / "separation-probe.jsonl")
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args()

    JSONL = args.jsonl
    JSONL.parent.mkdir(parents=True, exist_ok=True)
    JSONL.write_text("")
    with ProofRun(f"separation-{args.probe}") as run:
        path = run.path
        if path is None:
            raise SystemExit("proof run has no directory")
        print(f"proof run: {path}  probe={args.probe}  {len(args.tracks)} tracks")
        if args.probe == "dereverb":
            rows = probe_dereverb(args.tracks, path, args.dereverb_model)
        elif args.probe == "drums":
            rows = probe_drums(args.tracks, path, args.drum_model)
        else:
            rows = probe_models(args.tracks, path, args.models)
        if args.json:
            args.json.write_text(json.dumps(rows, indent=1,
                                            default=lambda o: o.item() if hasattr(o, "item") else str(o)))
            print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
