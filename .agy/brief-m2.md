You are implementing module 2 of 10 of a Python project at /Users/chriscoon/workspace/dj-set-maker.

AUTHORITATIVE SPEC: read /Users/chriscoon/workspace/dj-set-maker/SPEC-phase1.md sections 3.1, 3.2, 3.3 and 9 before writing anything.

ALREADY EXISTS (do not modify): djset/types.py (Provenance, Track, Attribute, AnalysisContext), djset/errors.py, djset/config.py, djset/logging.py, djset/camelot.py.

TASK: the SQLite store.

Create exactly these files:

1. djset/store/__init__.py — empty.

2. djset/store/schema.sql — the schema from section 3.1 COPIED VERBATIM, character for character, including PRAGMAs, CHECK constraints, indexes and the schema_meta table. Do not reformat, do not add tables.

3. djset/store/db.py:
   - SCHEMA_PATH: Path = Path(__file__).with_name("schema.sql")
   - connect(path: Path) -> sqlite3.Connection : creates parent dirs, opens, sets row_factory=sqlite3.Row, executes PRAGMA foreign_keys=ON and PRAGMA journal_mode=WAL.
   - init_db(path: Path) -> None : opens, executescript(SCHEMA_PATH.read_text()), inserts schema_version='1' into schema_meta with INSERT OR IGNORE, commits.
   - check_schema(conn) -> int : reads schema_version; if missing or != '1' raise SchemaVersionMismatch (from djset.errors); returns the int.
   - utcnow() -> str : datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

4. djset/store/queries.py — all functions take a sqlite3.Connection as the first argument. Use parameterised SQL only, never string formatting.
   - insert_track(conn, track: Track) -> None
   - update_track(conn, track: Track) -> None   (sets updated_at=utcnow(), leaves added_at alone)
   - get_track(conn, track_id: str) -> Track | None
   - find_by_path(conn, path: str) -> Track | None
   - find_by_hash(conn, content_hash: str) -> list[Track]
   - list_tracks(conn) -> list[Track]
   - record_run(conn, track_id: str, analyzer: str, analyzer_version: str, params_hash: str, params_json: str, status: str, error_code: str | None, error_message: str | None, started_at: str, finished_at: str | None, duration_ms: int | None, output_json: str | None) -> str   (returns a uuid4().hex run_id)
   - find_cached_run(conn, track_id: str, analyzer: str, analyzer_version: str, params_hash: str) -> bool   (True only when status='ok')
   - upsert_attribute(conn, track_id: str, attr: Attribute) -> None
   - get_attributes(conn, track_id: str) -> dict[str, Attribute]
   - replace_cues(conn, track_id: str, cues: list[dict]) -> None   (delete then insert; each dict has pos_s, bar, label, kind, confidence)
   - get_cues(conn, track_id: str) -> list[dict]
   - set_library_stats(conn, name: str, n: int, mean: float, stdev: float) -> None
   - get_library_stats(conn) -> dict[str, tuple[int, float, float]]
   - record_model_licence(conn, model_id: str, clause: str, accepted_by: str) -> None
   - get_model_licences(conn) -> dict[str, dict]   ({model_id: {"clause":..., "accepted_at":...}})
   - db_info(conn) -> dict   (schema_version, tracks, runs, attrs, models list as described in section 4.3)

5. Add to djset/types.py, appended at the end, do not alter existing content:
   - @dataclass(slots=True) class RunRecord with the fields of analysis_run plus run_id: str
   - @dataclass(slots=True) class CueRecord with idx: int, pos_s: float, bar: int | None, label: str, kind: str, confidence: float | None

STORE-ENFORCED PROVENANCE RULES (section 3.3) — implement in upsert_attribute, raising from djset.errors:
   - If attr.provenance is not a Provenance member: raise InvalidProvenance.
   - If attr.provenance is Provenance.INFERRED and attr.source contains any of "skey", "beat_this", "chordia", "allin1": raise ProvenanceMismatch.
   - value_json must be json.dumps of a dict {"value": attr.value} so scalars and lists round-trip.

RULES:
- stdlib only (sqlite3, json, uuid, datetime, pathlib) plus djset imports.
- No ORM, no migrations framework, no extra tables, no extra indexes.
- Every write function must be safe to call twice (INSERT OR REPLACE / UPSERT where the schema allows).
- Do NOT create tests. Do NOT touch other files. Do NOT run the CLI.
- Print one line per file written when done.
