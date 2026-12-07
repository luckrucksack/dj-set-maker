You are implementing module 8 of 10 of a Python project at /Users/chriscoon/workspace/dj-set-maker.

AUTHORITATIVE SPEC: read /Users/chriscoon/workspace/dj-set-maker/SPEC-phase1.md sections 4, 4.1, 4.2, 4.3, 5, 5.1 and 9 first.

ALREADY EXISTS (do not modify): djset/{types,errors,config,logging,camelot}.py, djset/store/*, djset/ingest/*, djset/analyze/{base,probe,tempo,chords,key,structure,cues,energy,models,registry}.py.

TASK: the pipeline executor and the CLI.

Create exactly these files:

1. djset/analyze/executor.py
   - @dataclass(slots=True) class TrackResult: track_id: str, status: str, analyzers: dict[str,str], attrs: dict[str,dict], warnings: list[dict]
   - @dataclass(slots=True) class BatchResult: tracks: list[TrackResult], counts: dict[str,int], warnings: list[dict]
   - run_batch(conn, cfg, track_ids: list[str], names: list[str] | None = None, force: bool = False) -> BatchResult
     For each track, in the order given, with names resolved through djset.analyze.registry.resolve(names):
       * Build AnalysisContext(track=..., audio_path=Path(track.path), cfg=cfg).
       * Attach ctx.library_stats = djset.store.queries.get_library_stats(conn) before running anything.
       * For each analyzer name in order:
           - Instantiate the class from registry.ANALYZERS. If the name is not registered, record "error" with code "registry".
           - avail = analyzer.availability(cfg). If not avail.ok: record run status "skipped", error_code = avail.reason, and continue.
           - If any name in analyzer.requires is missing from the successful results this pass: record "skipped" with error_code "upstream-failed", continue.
           - params_hash = base.params_hash(analyzer.params). If not force and queries.find_cached_run(...) is True: record "ok" (cached), still populate ctx.upstream from the stored attributes so downstream analyzers can use it, continue. Do not write a new analysis_run row.
           - Else run it. Time it. On success: write every returned Attribute via queries.upsert_attribute, and if the attribute name is "cues" also queries.replace_cues. Strip the "__warnings__" and "__diagnostics__" keys out of the returned dict before treating them as attributes; append "__warnings__" entries to the batch warnings and store "__diagnostics__" inside output_json. Record run status "ok" with output_json = json.dumps of {attr_name: value} for all returned attributes, sorted keys.
           - On DjsetError: record "error" with its code and message. On any other Exception: record "error" with code "internal" and the exception text. Never abort the track or the batch.
           - Populate ctx.upstream[analyzer.name] with the plain values that succeeded.
       * Track status is "ok" when at least one analyzer succeeded, "error" when none did.
     After all tracks: call djset.analyze.energy.finalize(conn, cfg) once and merge its result into BatchResult.counts under "energy_finalized". If it reports a reason, append a warning {"code": that reason, ...}.
     counts = {"ok": n, "error": n, "skipped": n} counting TRACKS by status, plus "energy_finalized": int.
     Commit once at the end. Every write goes through the queries module — no raw SQL in the executor.

2. djset/cli.py
   - main(argv: list[str] | None = None) -> int
   - argparse with subparsers, exactly these commands and flags:
       db init [--db PATH]
       db info [--json]
       scan PATH [PATH ...] [--no-recursive] [--json]
       analyze [TRACK_ID ...] [--all] [--analyzer NAME ...] [--force] [--json]
       show TRACK_ID [--json]
       models list [--json]
       models fetch MODEL_ID --accept-licence [--json]
       bench run --manifest PATH [--json]
       bench report RUN_ID [--json]
     Also a top-level --version that prints "djset 0.1.0".
   - --json is accepted by every leaf command. Without it, print the human line from section 4.1.
   - Every --json response is the envelope from section 4.1: keys ok, command, cli_version, schema_version, data, warnings, errors. cli_version from djset.__version__.
   - Exit codes exactly per section 4.2: 0 all good, 1 usage/config/input error, 2 partial (some track or analyzer failed), 3 fatal.
   - db not found -> exit 1 with code "db-not-found" and a message telling the user to run `djset db init`.
   - `analyze` with no TRACK_ID and no --all -> exit 1 usage error. `analyze --all` selects every track.
   - `models fetch` without --accept-licence -> print the clause verbatim to stderr, exit 1, code "licence-not-accepted".
   - `bench run` and `bench report` may raise NotImplementedError from djset.bench if that module does not exist yet: catch ImportError and exit 1 with code "not-implemented".
   - All logging to stderr via djset.logging.configure. Nothing but the envelope or the human line goes to stdout.
   - Wrap main() so that any DjsetError becomes the proper envelope/exit code, and any unexpected exception becomes exit 3 with code "internal" — but print the traceback to stderr.

RULES:
- stdlib only (argparse, json, sys, pathlib, uuid, datetime) plus djset imports.
- Deterministic output ordering: tracks sorted by track_id, warnings in the order produced.
- Do NOT create bench modules or tests. Do NOT modify existing files.
- Verify end to end with the real fixtures and print the ACTUAL JSON:
    .venv/bin/python -m djset db init --db /tmp/e2e.db
    .venv/bin/python -m djset scan tests/fixtures --db /tmp/e2e.db --json
    .venv/bin/python -m djset analyze --all --db /tmp/e2e.db --json
    .venv/bin/python -m djset show <one track_id> --db /tmp/e2e.db --json
  Note: the DB path flag belongs on the top-level parser so every subcommand sees it; if you prefer, accept DJSET_DB env instead and say so. Report the real output, including exit codes.
