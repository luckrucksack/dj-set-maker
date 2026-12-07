You are implementing module 4 of 10 of a Python project at /Users/chriscoon/workspace/dj-set-maker.

AUTHORITATIVE SPEC: read /Users/chriscoon/workspace/dj-set-maker/SPEC-phase1.md sections 5, 5.1 and 6.2 first.

ALREADY EXISTS (do not modify): djset/types.py, djset/errors.py, djset/config.py, djset/logging.py, djset/camelot.py, djset/store/*, djset/ingest/*, djset/analyze/{base.py,probe.py}.

TASK: the analyzer registry and the tempo analyzer.

Create exactly these files:

1. djset/analyze/registry.py:
   - ORDER: tuple[str, ...] = ("probe","tempo","chords","key","structure","cues","energy")   # exactly section 5.1
   - ANALYZERS: dict[str, type[Analyzer]] mapping name -> class, populated by importing ProbeAnalyzer and TempoAnalyzer only for now, plus lazy imports (inside a function) for chords/key/structure/cues/energy guarded by try/ImportError so the registry works before those modules exist.
   - validate() -> None : raises RegistryError if any name in an analyzer's requires/prefers is not in ORDER, or if a required name does not appear EARLIER in ORDER than the analyzer itself, or if two analyzers claim the same attribute name. Called at import time of the module.
   - resolve(names: list[str] | None = None) -> list[str] : returns the ordered analyzer names to run. When names is None return all of ORDER. When names is given, expand to include hard requirements transitively, then return them in ORDER sequence. Raise UsageError for an unknown name.

2. djset/analyze/tempo.py:
   - class TempoAnalyzer(Analyzer): name="tempo", version="1.0.0", requires=(), prefers=(), attrs=("bpm","bpm_raw","bpm_confidence","beat_grid"), params={"min_bpm":70,"max_bpm":190,"beats_per_bar":4}
   - availability(cfg) -> Availability(True) ALWAYS. Tempo is never unavailable: it degrades to librosa. (This is deliberate — see the two-tier note below.)
   - run(ctx) -> dict[str, Attribute] with TWO tiers:
     TIER 1 "beat_this": if beat_this is importable, use its File2Beats checkpoint "final0" on ctx.audio_path to get beats and downbeats (seconds). If the import succeeds but inference raises, log a warning and fall through to tier 2 — never fail the track.
     TIER 2 "librosa": librosa.beat.beat_track on ctx.load(sr=22050, mono=True). tempo may be a numpy array of length 1 in librosa 1.x — normalise to a python float. beats = librosa.frames_to_time(beats, sr=22050, hop_length=<the hop you used>). downbeats = beats[::4] (assume 4/4 — this is an assumption, so tier 2 sets a lower confidence and the beat_grid records "assumed_meter": True).
   - Both tiers then apply the SAME post-processing, in this exact order:
       bpm_raw = 60.0 / median(diff(beats))
       while bpm_raw < 70: bpm_raw *= 2
       while bpm_raw >= 190: bpm_raw /= 2
       bpm = bpm_raw (the folded value is what we store as bpm; keep the unfolded one in bpm_raw)
       bpm_confidence = 1.0 - min(1.0, stdev(diff(beats)) / median(diff(beats)))   # tier 1
       bpm_confidence = 0.5 * the same formula                                       # tier 2, documented penalty for the assumed meter
   - beat_grid = {"first_downbeat_s": float(downbeats[0]), "bpm": float(bpm), "n_beats": int(len(beats)), "beats": [float...], "downbeats": [float...], "beats_per_bar": 4, "assumed_meter": bool}
   - All four attributes are Provenance.MEASURED with source "tempo:1.0.0:beat_this" or "tempo:1.0.0:librosa".
   - Guard: fewer than 4 beats detected -> raise DecodeError("too few beats detected") so the executor records status='error' rather than writing a fabricated tempo.

RULES:
- numpy, librosa, stdlib. beat_this imported lazily inside run(). NO torch import at module level.
- Deterministic: same file twice must produce byte-identical output_json. Do not use random.
- Do NOT create other analyzers, the CLI or tests. Do NOT modify existing files.
- Print one line per file written.
