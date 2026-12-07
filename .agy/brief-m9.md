You are implementing modules 9 and 10 (the last two) of a Python project at /Users/chriscoon/workspace/dj-set-maker.

AUTHORITATIVE SPEC: read /Users/chriscoon/workspace/dj-set-maker/SPEC-phase1.md sections 10 and 11 first.

ALREADY EXISTS AND WORKING (do not modify): djset/{types,errors,config,logging,camelot,cli}.py, djset/store/*, djset/ingest/*, djset/analyze/* (probe, tempo, chords, key, structure, cues, energy, models, base, registry, executor).

VERIFIED REAL BEHAVIOUR you must test against, not invent:
- Fixtures in tests/fixtures are synthesised by tests/make_fixtures.py with known truth:
    prog_am_120.wav  -> A minor, 8A, 120 BPM, chords Am-F-C-G
    prog_c_128.wav   -> C major, 8B, 128 BPM, chords C-F-G-C
    prog_fsm_124.wav -> F# minor, 11A, 124 BPM, chords F#m-D-A-E
    click128.wav/click90.wav/click174.wav -> click trains at 128/90/174 BPM
    silence_2s.wav   -> tempo raises "too few beats"
    notes.txt        -> unsupported
- beat_this and lv_chordia ARE installed; allin1 is NOT and must stay unavailable.
- The pipeline currently produces, on prog_am_120.wav: key A minor, camelot 8A, primary_progression i-VI-III-VII, bpm 120.0.

TASK 1 — djset/bench/manifest.py, djset/bench/run.py, djset/bench/report.py, djset/bench/__init__.py
- manifest.py: @dataclass(slots=True) class Row with path, key_true, camelot_true, bpm_true, energy_true (int|None), source, notes. read_manifest(path) -> list[Row] using csv.DictReader. Header must be exactly: path,key_true,camelot_true,bpm_true,energy_true,source,notes. Rows with a path that does not exist are kept and marked missing=True.
- report.py: mirex_weighted(detected, truth) implementing the standard MIREX key score: 1.0 exact, 0.5 perfect fifth (same mode, tonic 7 semitones away), 0.3 relative major/minor (same tonic pitch class, other mode), 0.2 parallel (other mode, tonic 3 or 4 semitones away as appropriate), else 0.0. Take pitch classes as ints 0-11 plus mode strings.
- run.py: run_bench(conn, cfg, manifest_path) -> dict. For each row: find the track by path (scan first if absent), run the full analyzer chain via djset.analyze.executor.run_batch, read back attributes, compute per-row detected key/camelot/bpm/energy/cues. Aggregate exactly the metrics in section 10.2 and return the JSON shape in section 10.2, including "rows". Write the result to bench/latest.json (gitignored). Never invent a value for a missing row: count it under "missing" and exclude it from the denominators, and say so in the output.
- bench/report.py also exposes markdown(result) -> str producing a small table.

TASK 2 — the test suite. Use pytest. Create tests/conftest.py and the numbered tests from section 11 as individual test functions in these files:
  tests/unit/test_camelot.py        (tests 3-7)
  tests/unit/test_provenance.py     (tests 1-2)
  tests/unit/test_tempo.py          (test 8: octave fold, pure function — import the fold helper or re-implement the loop against TempoAnalyzer's behaviour; if the fold is inline, test via the real fixtures instead)
  tests/unit/test_energy.py         (tests 9-11)
  tests/unit/test_key.py            (tests 12-14)
  tests/unit/test_cues.py           (tests 15-17)
  tests/unit/test_store.py          (tests 18-20)
  tests/unit/test_registry.py       (tests 21-22)
  tests/integration/test_cli.py     (tests 23-28, 34-37)
  tests/integration/test_pipeline.py(tests 29-33, 38-39)
  tests/acceptance/test_bench.py    (test 40, skipped unless env DJSET_BENCH=1)
conftest.py provides: a tmp_path-based DB fixture, a cfg fixture, a fixtures_dir fixture, and a helper run_cli(args) that invokes djset.cli.main and returns (exit_code, parsed_json).

Rules for the tests:
- Every test must assert something real. No test may be a no-op, and no test may assert True.
- Tests that need torch-backed analyzers must skip cleanly with pytest.importorskip where relevant.
- Do NOT fabricate benchmark numbers. Test 40 must skip with a clear reason when DJSET_BENCH is unset, and when it IS set it must run the real manifest if bench/manifest.csv exists, otherwise skip with "no labelled manifest".
- Also create bench/manifest.csv with the 7 synthesised fixtures and their KNOWN truth (the values listed above). This is legitimate ground truth because we constructed the audio. Put a header comment row? No — csv has no comments; keep the header exactly as specified.
- The suite must pass. If a test reveals a genuine bug in existing code, fix the BUG in the module (that is allowed for this module only) and note it in your summary.

RULES:
- pytest, csv, json, stdlib, djset imports only.
- Do NOT touch plan.md, engines.md, mashups.md, models.md, SPEC-phase1.md.
- Run `.venv/bin/python -m pytest tests -q` and report the REAL summary line and any failures. Do not report a pass you did not see.
