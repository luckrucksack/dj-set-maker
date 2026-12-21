---
name: djset-bed-preparation
description: Use when building or measuring a voice-removed bed.
version: 1.0.0
author: Music (Hermes)
license: MIT
metadata:
  hermes:
    tags: [djset, separation, bed, measurement, stems]
    related_skills: [djset-library-ingest, djset-tutor]
---

# Preparing and measuring a bed

## When to Use

- A mashup or edit needs an instrumental built from a mix whose vocal must go.
- A separation has run and the question is how much voice is actually left.
- A bed exists and the window to cut from it has to be chosen.
- A dB reduction figure is about to be reported and needs a null behind it.

A bed is an instrumental made by subtracting a separated vocal from a mix. The work is
four steps: separate, suppress what survives, measure it honestly, and cut the window
that leaves the least voice behind.

## Install the separator first, and expect it to be absent

The repo calls `~/.local/share/djset/separator-venv/bin/audio-separator`, and it is often
not installed. `uv` does the whole job:

```
uv venv ~/.local/share/djset/separator-venv --python 3.12
uv pip install --python ~/.local/share/djset/separator-venv/bin/python 'audio-separator[cpu]' audioread
mkdir -p ~/.local/share/djset/separator-models
```

There is no separate weight-download step: the first separation run after provisioning fetches
`vocals_mel_band_roformer.ckpt` into `separator-models` by itself, because `pipeline.py` passes
`--model_file_dir` and the runner pulls whatever that directory is missing. Budget 1.0 GB for
the venv and 871 MB for the model weights. The torch macOS wheel is
about 100 MB, so the install is cheap in bandwidth and expensive in disk. Check `df`
before starting: the model download is the moment free space collapses.

It runs on Metal through MPS, not CPU, so a low `%CPU` reading means nothing. Read the
stack with `sample <pid> 5` before concluding a run is stuck; MPSNDArray and Metal frames
mean it is working. A 4.4-minute stereo track takes about 13 minutes.

## Never call the pitch tracker on a whole track

`djset.surgery.bleed.voice_likeness` runs `librosa.pyin`, which takes many minutes on a
four-minute track and will look like a hang. Run it on a window, or take the separation's
own `contamination_voiced` score instead.

**A voiced-residue number cannot clear a whisper.** A whisper is unvoiced by definition,
so a pitch-based measure reports nothing left while the whisper is still audible. For
whispered material the energy measure is the one that speaks: project the stem onto the
bed in the band the whisper occupies, 1000-4000 Hz.

## Measure the reduction yourself, and always against a null

The repo's `bleed_db` and a direct per-bin projection disagree by several dB, so report
both and name what each is computed against. The number only means something beside a
null: shift the vocal stem by ~37 s and run the same estimator. Measured here, real
residual reads 21.4 dB down and the shifted-stem null reads 30.3 dB, so about 9 dB of
real residue sits above the floor. A figure quoted without its null is not a measurement.

## The ladder

`djset clean-bed --bed <bed.wav> --vocal <vocal.wav> --out <out.wav> --json` is the entry
point. It reports `rungs`, each with `setting`, `removed_db`, `score_db`, `level_delta_db`
and `accepted`, then `reason` (`ladder_end` means nothing further to try). Quote what each
rung bought. On the Gainsbourg bed one rung, `wiener:strong`, took the reduction from
21.4 dB to 27.0 dB for a level change of -0.01 dB.

Its output is 24-bit, so it is smaller on disk than the float32 bed it came from. That is
not truncation; check the duration before believing a size drop.

## Choose the window on what the bed leaves behind

Do not pick the window on the original's energy. That answers what the source contained,
not what survived. Measure the reduction in every window and sort on it.

Worked case: a window chosen on the original's 2-8 kHz energy (150-180 s) turned out to be
the **worst** of eight, 16.5 dB, while 30-60 s reached 21.4 dB. The wrong criterion and
the right one disagreed by 5 dB, in the direction that matters.

## Slow measurements: re-implement and validate

On an 8 GB machine `djset.render.measure.measure` and `djset.library.curate.measure` can
run for ten minutes with no output. `KeyAnalyzer` needs the upstream tempo, which is the
same slow analyzer. Rather than grind, implement the number directly (ITU-R BS.1770 LUFS
is about thirty lines of numpy) and **prove the implementation against a value the repo
already stored** before reporting anything from it. A validated re-implementation is a
measurement; an unvalidated one is a guess with decimal places.

Validate true peak the same way, with 4x `resample_poly`.

## Small traps

- `curate.measure` takes a `Path`, not a `str`.
- `Config()` requires arguments; use `Config.resolve()`.
- `AnalysisContext` lives in `djset.types`, not `djset.analyze.context`.
- `djset library analyze` reads tracks from the database, so a loose wav must be
  `library scan`-ed in first.
- Materialise no whole spectrogram: a 266 s file at n_fft 4096 peaks near 1 GB. Stream in
  blocks of a few hundred frames.
