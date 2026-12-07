You are implementing module 6 of 10 of a Python project at /Users/chriscoon/workspace/dj-set-maker.

AUTHORITATIVE SPEC: read /Users/chriscoon/workspace/dj-set-maker/SPEC-phase1.md sections 6.5, 6.6 and 8 first.

ALREADY EXISTS (do not modify): djset/{types,errors,config,logging,camelot}.py, djset/store/*, djset/ingest/*, djset/analyze/{base,probe,tempo,chords,key,registry}.py.

CONTEXT: allin1 is deliberately NOT installed and its weights have no stated licence, so the structure analyzer must report itself unavailable and the cue analyzer must fall back to its no-structure path. Proving that fallback works is the point of this module.

TASK: the model licence gate, the structure analyzer, and the cue analyzer.

Create exactly these files:

1. djset/analyze/models.py:
   - MODELS: dict[str, dict] with exactly two entries, section 8's "skey" and "allin1", including the verbatim `clause` strings from the spec.
   - model_path(cfg, model_id) -> Path : cfg.models_dir / MODELS[model_id]["target"].name
   - is_accepted(conn, model_id) -> bool : True when a model_licence row exists (use djset.store.queries.get_model_licences).
   - is_present(cfg, model_id) -> bool : True when model_path exists and is a file with size > 0.
   - status(cfg, conn) -> list[dict] : one entry per model with keys model_id, present (bool), accepted (bool), clause (str).
   - fetch_model(cfg, conn, model_id, accept_licence: bool) -> Path :
       * if not accept_licence: raise LicenceNotAccepted(clause) — the caller prints the clause. Download nothing, create nothing.
       * "skey": download https://raw.githubusercontent.com/deezer/skey/main/skey/models/skey.pt to model_path with urllib.request (timeout 60, User-Agent "djset/0.1.0"). Verify size > 0. On any network failure raise ModelMissing with the underlying reason — never write a partial file (download to a .part path then os.replace).
       * "allin1": raise ModelMissing("allin1 weights are distributed as a torch-hub bundle; not fetched by this build") — do not invent a URL.
       * on success record_model_licence(conn, model_id, clause, os.environ.get("USER","unknown")) and return the path.
   - No adapter may call fetch_model. Fetching is only ever explicit.

2. djset/analyze/structure.py — class StructureAnalyzer(Analyzer): name="structure", version="1.0.0", requires=("tempo",), prefers=(), attrs=("sections",), params={"min_bars":2}
   - availability(cfg): Availability(False,"not-installed") when `import allin1` fails; Availability(False,"model-missing") when the import works but djset.analyze.models.is_present(cfg,"allin1") is False; else Availability(True). Use the module-level `allin1` import lazily inside availability/run so importing djset never imports torch.
   - run(ctx): call allin1.analyze(path, keep_byproducts=False) and map its segment list to [{"start": float, "end": float, "label": str}] with labels lowercased. Merge any section shorter than min_bars bars into the previous section (or the next, for the first). Provenance.MEASURED, source "structure:1.0.0".

3. djset/analyze/cues.py — class CuesAnalyzer(Analyzer): name="cues", version="1.0.0", requires=("tempo",), prefers=("structure",), attrs=("cues",), params={"max_cues":8,"snap_tol":0.25,"min_gap_bars":1,"fallback_max":6,"fallback_min_bars":8}
   - run(ctx) returns {"cues": Attribute(value=[{...}], provenance=INFERRED, source="cues:1.0.0")}.
   - Helper snap(t, downbeats, tol) -> float : nearest downbeat when |downbeat - t| <= tol, else t unchanged.
   - Helper bar_of(pos, first_downbeat, bar_dur) -> int : round((pos - first_downbeat) / bar_dur) + 1.
   - bar_dur = beats_per_bar * 60 / bpm, from ctx.upstream["tempo"]["beat_grid"].
   - WITH structure (ctx.upstream["structure"]["sections"] present and >= 2 sections), apply the five rules from section 6.6 in order:
       1. cue[0] = {"pos_s": downbeats[0], "kind": "load", "label": "first downbeat"}
       2. one cue per section boundary after the first, snapped; kind "drop" when the label is in {drop, chorus} and differs from the previous section's label, else "cue"
       3. drop any cue within min_gap_bars bars of the previous cue
       4. cap at max_cues, keeping the first, then ordering the remainder by kind priority drop > load > cue > outro and then by position
       5. add the last section's start as kind "outro" if a slot remains
     Each cue also gets "bar" from bar_of and "confidence" 0.8.
   - WITHOUT structure (the normal case today): beat-synchronous novelty fallback — compute librosa.onset.onset_strength_multi over a chroma_cqt feature stack, pick peaks with librosa.util.peak_pick, convert to times, keep peaks at least fallback_min_bars bars apart, cap at fallback_max, kind "cue", confidence 0.35. If fewer than 1 peak survives, emit a single cue at downbeats[0] with kind "load" and confidence 0.2.
   - Every cue dict has exactly the keys pos_s, bar, label, kind, confidence.

RULES:
- numpy, librosa, stdlib, urllib.request. allin1 and torch imported lazily only.
- Deterministic. No randomness.
- Do NOT create other analyzers, the CLI or tests. Do NOT modify existing files. Do NOT install allin1.
- Verify: (a) StructureAnalyzer.availability() returns ok=False with a reason on this machine, and (b) CuesAnalyzer on tests/fixtures/prog_am_120.wav produces at least 1 cue, every pos_s within snap_tol of a downbeat, 1 <= bar, and at most 6 cues. Print the actual cue list.
