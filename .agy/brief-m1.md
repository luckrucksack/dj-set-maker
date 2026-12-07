You are implementing Phase 1 of a Python project at /Users/chriscoon/workspace/dj-set-maker.

AUTHORITATIVE SPEC: read /Users/chriscoon/workspace/dj-set-maker/SPEC-phase1.md FIRST. Sections 1, 2, 3.2, 3.3, 7 and 9 are binding. Do not invent alternatives. Do not add files that section 1 does not list.

TASK (module 1 of 10): repository scaffold and foundation modules.

Create exactly these files:

- pyproject.toml — name "djset", version "0.1.0", requires-python ">=3.11", license MIT. Base dependencies (NOT torch): numpy>=1.26, scipy>=1.11, librosa>=0.10.2, soundfile>=0.12, mutagen>=1.47, pyloudnorm>=0.1.1. Optional extras group "analyze": torch>=2.4, beat-this>=1.0, allin1>=0.1. Also optional extras group "dev": pytest>=8. Console script: djset = "djset.cli:main". Build backend: hatchling.
- LICENSE — MIT text, "Copyright (c) 2026 Chris Coon".
- .gitignore — must contain: models/, *.db, *.db-wal, *.db-shm, __pycache__/, .pytest_cache/, .venv/, *.wav, *.mp3, *.ogg, *.flac, *.m4a, bench/latest.json
- README.md — short: what it is (headless analysis core for a DJ library tool), install, and the command list from section 12.
- EXTRAS.md — one paragraph: optional GPL subprocess backends, none shipped, none imported.
- docs/energy.md — the section 6.7 formula, headed "As implemented".
- docs/provenance.md — the section 3.3 table VERBATIM, plus the two store-enforced rules.
- docs/tag-compat.md — one line: "Phase 2 — not started."
- docs/licences.md — a table with columns: package | code licence | weights licence. Pre-fill one row per dependency in section 2.
- djset/__init__.py — __version__ = "0.1.0"
- djset/__main__.py — `from .cli import main` / `raise SystemExit(main())`
- djset/types.py — exactly the Provenance enum, Track, Attribute and AnalysisContext dataclasses from section 3.2. AnalysisContext.load may be a stub that raises NotImplementedError ONLY if you also write the real decode logic; write the real logic: soundfile decode, librosa.resample with res_type="soxr_hq", cache by (sr, mono), float32 in [-1,1], and raise AudioTooLong (import from .errors) when duration_s * sr * 4 > 1_500_000_000.
- djset/errors.py — exactly the taxonomy in section 9, with code and exit_code class attributes and a __str__ that includes track_id and analyzer when set.
- djset/config.py — Config dataclass (slots=True) with fields db_path: Path, models_dir: Path, jobs: int, sr: int. Classmethod resolve() implementing: DJSET_DB env, else $XDG_DATA_HOME/djset/library.db, else ~/.local/share/djset/library.db; DJSET_MODELS_DIR env, else the repo's models/ directory.
- djset/logging.py — configure(level: str | None) that sends everything to stderr, level from DJSET_LOG, default "WARNING".
- djset/camelot.py — exactly section 7: camelot(pitch_class, mode) -> str, key_from_camelot(code) -> tuple[int,str], wheel_distance(a,b) -> int, transpose(code, semitones) -> str, wheel_step(code, positions) -> str. Implement n_B(pc) = ((7*pc + 8) % 12) or 12 and n_A(pc) = n_B((pc + 3) % 12). Module docstring MUST state: one wheel step is a perfect fifth, so wheel_step(code, n) == transpose(code, (7*n) % 12); the +7 position lift is +1 semitone.

RULES:
- Python 3.11+ syntax. Type hints everywhere. dataclasses with slots=True.
- These foundation modules must import ONLY stdlib plus (in types.py only) numpy and librosa, imported lazily inside load().
- Do NOT create any file not listed above.
- Do NOT run tests. Do NOT modify plan.md, engines.md, mashups.md, models.md or SPEC-phase1.md.
- Do NOT create djset/cli.py, djset/store/, djset/analyze/, djset/ingest/ or djset/bench/ — later modules own those. If pyproject references djset.cli, that is expected and fine.
- When done, print one line per file written.
