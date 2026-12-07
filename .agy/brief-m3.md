You are implementing module 3 of 10 of a Python project at /Users/chriscoon/workspace/dj-set-maker.

AUTHORITATIVE SPEC: read /Users/chriscoon/workspace/dj-set-maker/SPEC-phase1.md sections 4.3, 5, 6.1 and 9 first.

ALREADY EXISTS (do not modify): djset/types.py, djset/errors.py, djset/config.py, djset/logging.py, djset/camelot.py, djset/store/{db.py,queries.py,schema.sql}.

TASK: file ingest plus the probe analyzer.

Create exactly these files:

1. djset/ingest/__init__.py — empty.

2. djset/ingest/probe.py:
   - @dataclass(slots=True) class ProbeResult: format: str|None, duration_s: float|None, sample_rate: int|None, channels: int|None, bitrate_kbps: int|None, size_bytes: int, mtime_ns: int, content_hash: str, title: str|None, artist: str|None
   - content_hash(path: Path) -> str : sha256 of the file bytes, streamed in 1 MiB chunks, hexdigest.
   - probe_file(path: Path) -> ProbeResult :
       * format from the file suffix, lowercased, no dot.
       * soundfile.info(path) is AUTHORITATIVE for duration_s, sample_rate, channels. Wrap in try/except; on failure fall back to mutagen and record nothing fabricated (leave None if both fail).
       * bitrate_kbps from mutagen.File(path).info.bitrate // 1000 when present; None for VBR/lossless when absent. Never guess.
       * title/artist from mutagen.File(path, easy=True) tags, first value of the list; None when absent.
       * Never raise for missing tags. Raise DecodeError (djset.errors) only when BOTH soundfile and mutagen fail to open the file.
   - SUPPORTED_EXTS: frozenset[str] = {".mp3",".ogg",".opus",".flac",".wav",".m4a",".aiff",".aif"}

3. djset/ingest/scan.py:
   - @dataclass(slots=True) class ScanResult: added: int, updated: int, skipped: int, unsupported: int, tracks: list[dict], warnings: list[dict]
   - scan(conn, paths: list[Path], recursive: bool = True) -> ScanResult
       * Walk each path (file or directory). Directory: rglob("*") when recursive else iterdir().
       * Files whose suffix (lowercased) is not in SUPPORTED_EXTS: increment unsupported, no DB row, no warning per file (count only).
       * Skip dotfiles and any path containing a "__pycache__" part.
       * For a supported file: resolve() to an absolute path. Look up find_by_path.
           - not in DB: probe_file, content_hash, insert_track, added += 1, status "added".
           - in DB and (size_bytes, mtime_ns) unchanged: skipped += 1, status "skipped".
           - in DB and changed: re-probe, update_track, updated += 1, status "updated". Existing attributes are NOT deleted.
       * If content_hash matches a track with a different path, append warning {"code":"duplicate-audio","message":f"{path} duplicates {other.track_id}","track_id": new_id}. Do not skip the file; insert it anyway.
       * A per-file DecodeError must not abort the scan: increment unsupported, append warning {"code":"decode-error","message":str(e),"track_id":None}, continue.
       * track_id = uuid4().hex. added_at = updated_at = db.utcnow().
       * Return tracks as [{"track_id","path","status"}].
   - Iteration order must be deterministic: sort the file list by str(path) before processing.

4. djset/analyze/__init__.py — empty.
5. djset/analyze/base.py:
   - @dataclass(frozen=True, slots=True) class Availability: ok: bool, reason: str|None = None
   - class Analyzer(abc.ABC) with ClassVar name: str, version: str, requires: tuple[str,...] = (), prefers: tuple[str,...] = (), attrs: tuple[str,...] = (), params: dict = {}; method availability(self, cfg) -> Availability (default Availability(True)); abstractmethod run(self, ctx) -> dict[str, Attribute].
   - def params_hash(params: dict) -> str : sha256 of json.dumps(params, sort_keys=True, separators=(",",":")) truncated to 16 hex chars.
   - Helper def measured(name, value, source, confidence=None) -> Attribute and def inferred(name, value, source, confidence=None) -> Attribute that set provenance correctly.

6. djset/analyze/probe.py — class ProbeAnalyzer(Analyzer): name="probe", version="1.0.0", attrs=("duration_s","sample_rate","channels","format"), params={}. availability() returns Availability(False,"not-installed") when soundfile cannot be imported, else Availability(True). run(ctx) calls probe_file on ctx.audio_path and returns measured Attributes for duration_s, sample_rate, channels, format with source "probe:1.0.0".

RULES:
- stdlib + soundfile + mutagen + numpy only. No torch.
- No bare except. Catch specific exceptions (soundfile.LibsndfileError, mutagen.MutagenError, OSError, ValueError).
- Do NOT create the registry, other analyzers, the CLI, or tests. Do NOT modify existing files.
- Print one line per file written.
