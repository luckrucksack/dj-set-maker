You are implementing module 5 of 10 of a Python project at /Users/chriscoon/workspace/dj-set-maker.

AUTHORITATIVE SPEC: read /Users/chriscoon/workspace/dj-set-maker/SPEC-phase1.md sections 6.3 and 6.4 first, then djset/camelot.py.

ALREADY EXISTS (do not modify): djset/{types,errors,config,logging,camelot}.py, djset/store/*, djset/ingest/*, djset/analyze/{base,probe,tempo,registry}.py.

VERIFIED FACTS you must rely on, do not re-derive:
- lv_chordia public API: `import lv_chordia; lv_chordia.chord_recognition(path: str) -> list[dict]` with keys `start_time` (float seconds), `end_time`, `chord` (Harte string, e.g. "A:min", "F:maj", "C:maj7", "N" for no-chord, and inversions appear as "C:maj/3").
- CRITICAL: lv_chordia resolves relative paths against its OWN package directory and then raises FileNotFoundError. Always pass `str(path.resolve())`.
- It prints "Inference: ..." lines to stdout. Silence them: redirect stdout to os.devnull around the call, or use contextlib.redirect_stdout.
- On the real fixture tests/fixtures/prog_am_120.wav (truth: Am F C G at 120 BPM, one bar each) it returns exactly A:min, F:maj, C:maj, G:maj at 2.000 s intervals. Use that as your acceptance case.

TASK: the chord analyzer and the key analyzer.

Create exactly these files:

1. djset/analyze/chords.py — class ChordsAnalyzer(Analyzer): name="chords", version="1.0.0", requires=("tempo",), prefers=(), attrs=("chords","chord_pace"), params={"min_dur":0.1,"merge_gap":0.05}
   - availability(): Availability(False,"not-installed") if `import lv_chordia` raises ImportError; else Availability(True).
   - run(ctx):
       * call lv_chordia.chord_recognition(str(ctx.audio_path.resolve())) with stdout suppressed.
       * map each entry to {"start": float, "end": float, "label": str, "root_pc": int|None, "quality": str}.
         Parse the Harte label: strip anything after "/", split on ":" -> (root, quality). root name -> pitch class via a dict covering all 12 spellings including flats (Db, Eb, Gb, Ab, Bb). quality in the model's vocabulary maps to our set: maj, min, dim, aug, sus2, sus4, maj7, min7, dom7 (i.e. "7"), hdim7 (i.e. "hdim7" or "m7b5"), minmaj7, maj6, min6, 9, maj9, min9, 11, 13, and anything unrecognised -> "other". "N" -> root_pc None, quality "other".
       * merge: if the gap between chord i's end and chord i+1's start is < merge_gap AND their labels match, merge them. Drop entries with duration < min_dur and any leading/trailing "other" entries.
       * chord_pace: n_bars = floor((last_beat - first_downbeat) / (beats_per_bar * 60 / bpm)) using ctx.upstream["tempo"]["beat_grid"]. If n_bars <= 0, write chord_pace as None and append a warning to the returned dict under key "__warnings__" as [{"code":"chord-pace-undef",...}]. chord_pace = round(len(chords) / n_bars, 4).
       * Both attributes Provenance.MEASURED, source "chords:1.0.0". chord_pace is Provenance.INFERRED, source "chords:1.0.0".
   - If fewer than 2 chords survive, raise DecodeError("too few chords").

2. djset/analyze/key.py — class KeyAnalyzer(Analyzer): name="key", version="1.0.0", requires=(), prefers=("chords",), attrs=("key","camelot","key_confidence","primary_progression"), params={"strategy":"chord_profile","tonic_bonus":1.5,"last_bonus":1.0}
   - availability(): always Availability(True). S-KEY is an optional tier, never required.
   - Tier A (chord_profile), used when ctx.upstream has "chords" and it has >= 2 chords with root_pc not None:
       Implement the scoring table from spec section 6.4 EXACTLY: for each of 24 keys (tonic pc 0-11 x mode maj/min), scale = major {0,2,4,5,7,9,11} or natural minor {0,2,3,5,7,8,10} transposed by tonic; then
         w = +1.0 if root_pc in scale else -1.0
           + 0.6 if root_pc == tonic
           + 0.3 if quality matches the expected function (major key: maj on degrees 1,4,5 and min on 2,3,6; minor key: min on 1,4,5 and maj on 3,6,7)
           - 0.5 if quality == "other"
         each chord weighted by its duration in bars.
       score += 1.5 if the first chord root_pc == tonic; += 1.0 if the last chord root_pc == tonic.
       argmax, ties broken by mode "major" before "minor" at the same tonic.
       confidence = clip(1 - (score_1 - score_2) / max(1e-6, score_1), 0, 1).
   - Tier B (chroma_profile): librosa.feature.chroma_cqt on ctx.load(sr=22050, mono=True), averaged to a 12-vector (beat-synchronous if a beat_grid exists: average over beat frames using librosa.util.sync with the beats), then Pearson-correlate against BOTH the Krumhansl-Kessler major/minor profiles AND the Faraldo EDM profiles; take the best match across both profile families.
       Krumhansl-Kessler major: [6.35,2.23,3.48,2.33,4.38,4.09,2.52,5.19,2.39,3.66,2.29,2.88]
       Krumhansl-Kessler minor: [6.33,2.68,3.52,5.38,2.60,3.53,2.54,4.75,3.98,2.69,3.34,3.17]
       Faraldo EDM major:      [5.0,0.61,2.61,0.99,3.49,1.72,3.15,3.33,1.68,2.97,1.71,2.57]
       Faraldo EDM minor:      [5.28,2.51,3.08,4.84,1.74,3.13,2.81,4.34,3.37,2.83,3.28,3.33]
       Rotate each profile to every tonic and correlate; pick the global best.
   - S-KEY tier: if djset/analyze/models.py reports model_id "skey" as ACCEPTED and the file models/skey.pt exists, run it and let it override both tiers with Provenance.MEASURED and source "key:1.0.0:skey". If models.py does not exist yet, guard the import with try/ImportError and simply skip this tier. Never download anything from inside the analyzer.
   - Fusion, exactly:
       A and B agree -> key from A, confidence 0.8, source "key:1.0.0:chord_profile"
       A and B disagree -> key from A, confidence 0.45, source "key:1.0.0:chord_profile"
       chords unavailable -> key from B, confidence 0.5, source "key:1.0.0:chroma_profile"
     key value format: {"tonic_pc": int, "mode": "major"|"minor", "name": "A minor"}.
   - camelot: from djset.camelot.camelot(tonic_pc, mode), Provenance.INFERRED, source "key:1.0.0".
   - primary_progression: the most frequent 4-consecutive-chord cycle among the chords, expressed as roman numerals relative to the chosen key (e.g. "i-VI-III-VII"). If fewer than 4 chords, omit the attribute entirely (do not write None). Provenance.INFERRED, source "key:1.0.0".
   - Store the losing candidates in the returned dict under "__diagnostics__" as {"chord_profile": {...}, "chroma_profile": {...}} so the executor can persist them.

RULES:
- numpy, librosa, stdlib, lv_chordia (lazy import), djset.camelot. No torch at module level.
- Deterministic. No randomness.
- Do NOT create models.py, other analyzers, the CLI or tests. Do NOT modify existing files.
- Verify by running both analyzers on tests/fixtures/prog_am_120.wav and prog_c_128.wav and printing the resulting key, camelot and primary_progression. Report the actual printed values.
