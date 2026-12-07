from __future__ import annotations

import argparse
import contextlib
import json
from pathlib import Path
import sqlite3
import sys
import traceback
from typing import Any, NoReturn

import djset
from djset.analyze import models as models_mod, registry
from djset.analyze.executor import BatchResult, run_batch
from djset.config import Config
from djset.errors import (
    DbCorrupt,
    DbNotFound,
    DjsetError,
    LicenceNotAccepted,
    TrackNotFound,
    UsageError,
)
from djset.ingest.scan import scan as ingest_scan
from djset.logging import configure as configure_logging
from djset.store import db, queries

_SCHEMA_VERSION = db.SCHEMA_VERSION


class _NotImplementedCliError(DjsetError):
    code: str = "not-implemented"
    exit_code: int = 1


class _DjsetArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that raises UsageError instead of exiting with code 2."""

    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def _build_parser() -> _DjsetArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--db",
        dest="db",
        metavar="PATH",
        default=argparse.SUPPRESS,
        help="Path to SQLite library database",
    )
    common.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Emit JSON envelope to stdout",
    )

    parser = _DjsetArgumentParser(prog="djset")
    parser.add_argument(
        "--version",
        action="version",
        version=f"djset {djset.__version__}",
    )
    parser.add_argument(
        "--db",
        dest="db",
        metavar="PATH",
        default=None,
        help="Path to SQLite library database",
    )

    root_sub = parser.add_subparsers(dest="group", required=True)

    # db ...
    db_parser = root_sub.add_parser("db", help="Database management")
    db_sub = db_parser.add_subparsers(dest="subcommand", required=True)

    db_init = db_sub.add_parser("init", parents=[common], help="Initialize database")
    db_init.set_defaults(command_name="db init")

    db_info = db_sub.add_parser("info", parents=[common], help="Show database info")
    db_info.set_defaults(command_name="db info")

    db_migrate = db_sub.add_parser(
        "migrate", parents=[common], help="Migrate a v1 database to the v2 data model"
    )
    db_migrate.add_argument(
        "--check",
        action="store_true",
        help="Report whether migration is needed and exit 1 if not",
    )
    db_migrate.set_defaults(command_name="db migrate")

    # scan ...
    scan_parser = root_sub.add_parser(
        "scan", parents=[common], help="Scan audio paths into the library"
    )
    scan_parser.add_argument("paths", nargs="+", metavar="PATH")
    scan_parser.add_argument(
        "--no-recursive",
        action="store_true",
        help="Do not recurse into subdirectories",
    )
    scan_parser.set_defaults(command_name="scan")

    # analyze ...
    analyze_parser = root_sub.add_parser(
        "analyze", parents=[common], help="Run analysis pipeline"
    )
    analyze_parser.add_argument("track_ids", nargs="*", metavar="TRACK_ID")
    analyze_parser.add_argument(
        "--all",
        action="store_true",
        help="Analyze all tracks in the library",
    )
    analyze_parser.add_argument(
        "--analyzer",
        action="append",
        dest="analyzers",
        metavar="NAME",
        default=None,
        help="Run only the named analyzer(s) and their dependencies",
    )
    analyze_parser.add_argument(
        "--force",
        action="store_true",
        help="Re-run analyzers even if cached",
    )
    analyze_parser.set_defaults(command_name="analyze")

    # show ...
    show_parser = root_sub.add_parser(
        "show", parents=[common], help="Show track attributes and cues"
    )
    show_parser.add_argument("track_id", metavar="TRACK_ID")
    show_parser.set_defaults(command_name="show")

    # models ...
    models_parser = root_sub.add_parser("models", help="Model weights and licences")
    models_sub = models_parser.add_subparsers(dest="subcommand", required=True)

    models_list = models_sub.add_parser(
        "list", parents=[common], help="List model status"
    )
    models_list.set_defaults(command_name="models list")

    models_fetch = models_sub.add_parser(
        "fetch", parents=[common], help="Download model weights"
    )
    models_fetch.add_argument("model_id", metavar="MODEL_ID")
    models_fetch.add_argument(
        "--accept-licence",
        action="store_true",
        help="Accept the model licence clause",
    )
    models_fetch.set_defaults(command_name="models fetch")

    # bench ...
    bench_parser = root_sub.add_parser("bench", help="Benchmark commands")
    bench_sub = bench_parser.add_subparsers(dest="subcommand", required=True)

    bench_run = bench_sub.add_parser(
        "run", parents=[common], help="Run benchmark suite"
    )
    bench_run.add_argument("--manifest", required=True, metavar="PATH")
    bench_run.set_defaults(command_name="bench run")

    bench_report = bench_sub.add_parser(
        "report", parents=[common], help="Report benchmark run"
    )
    bench_report.add_argument("run_id", metavar="RUN_ID")
    bench_report.set_defaults(command_name="bench report")

    return parser


def _infer_command_name(argv: list[str]) -> str:
    tokens: list[str] = []
    skip_next = False
    for arg in argv:
        if skip_next:
            skip_next = False
            continue
        if arg in ("--db", "--analyzer", "--manifest"):
            skip_next = True
            continue
        if arg.startswith("-"):
            continue
        tokens.append(arg)
        if len(tokens) == 1 and tokens[0] in ("scan", "analyze", "show"):
            return tokens[0]
        if len(tokens) == 2 and tokens[0] in ("db", "models", "bench"):
            return f"{tokens[0]} {tokens[1]}"
    return " ".join(tokens) if tokens else "djset"


def _envelope(
    *,
    ok: bool,
    command: str,
    schema_version: int,
    data: Any,
    warnings: list[dict],
    errors: list[dict],
) -> dict[str, Any]:
    return {
        "ok": ok,
        "command": command,
        "cli_version": djset.__version__,
        "schema_version": schema_version,
        "data": data,
        "warnings": warnings,
        "errors": errors,
    }


def _open_existing_db(cfg: Config, require_v2: bool = True) -> tuple[sqlite3.Connection, int]:
    if not cfg.db_path.is_file():
        raise DbNotFound(
            f"Database not found at {cfg.db_path}. Run `djset db init` first."
        )
    try:
        conn = db.connect(cfg.db_path)
    except sqlite3.DatabaseError as exc:
        raise DbCorrupt(f"Failed to open database at {cfg.db_path}: {exc}") from exc
    try:
        schema_version = db.check_schema(conn)
    except sqlite3.DatabaseError as exc:
        conn.close()
        raise DbCorrupt(f"Database error at {cfg.db_path}: {exc}") from exc
    except Exception:
        conn.close()
        raise
    if require_v2 and schema_version == 1:
        # Say what to do. A v1 database cannot serve commands built on the v2 model, and
        # "no such table: recording" is not an answer a user can act on.
        conn.close()
        raise UsageError(
            f"Database at {cfg.db_path} uses schema v1. Run `djset db migrate` to convert it "
            f"(non-destructive: v1 tables are kept as legacy_*)."
        )
    return conn, schema_version


def _format_track_human(
    track_id: str,
    path: Path,
    status_label: str,
    attrs: dict[str, dict],
    cues_count: int | None = None,
) -> str:
    camelot_entry = attrs.get("camelot")
    key_entry = attrs.get("key")
    if camelot_entry and camelot_entry.get("value") is not None:
        key_str = str(camelot_entry["value"])
    elif key_entry and isinstance(key_entry.get("value"), dict):
        key_str = str(key_entry["value"].get("name", "-"))
    elif key_entry and key_entry.get("value") is not None:
        key_str = str(key_entry["value"])
    else:
        key_str = "-"

    bpm_entry = attrs.get("bpm")
    if bpm_entry and isinstance(bpm_entry.get("value"), (int, float)):
        bpm_str = f"{float(bpm_entry['value']):.1f}"
    else:
        bpm_str = "-"

    energy_entry = attrs.get("energy")
    if energy_entry and energy_entry.get("value") is not None:
        energy_str = str(energy_entry["value"])
    else:
        energy_str = "-"

    if cues_count is not None:
        cues_str = str(cues_count)
    else:
        cues_entry = attrs.get("cues")
        if cues_entry and isinstance(cues_entry.get("value"), list):
            cues_str = str(len(cues_entry["value"]))
        else:
            cues_str = "-"

    return (
        f"{status_label:<5s} {track_id[:8]}  {path.name}  "
        f"key={key_str} bpm={bpm_str} energy={energy_str} cues={cues_str}"
    )


def _cmd_db_init(cfg: Config) -> tuple[int, int, dict[str, Any], list[dict], list[dict], list[str]]:
    db.init_db(cfg.db_path)
    data = {"path": str(cfg.db_path), "schema_version": db.SCHEMA_VERSION}
    human = [f"Initialized database at {cfg.db_path} (schema v{_SCHEMA_VERSION})"]
    return 0, _SCHEMA_VERSION, data, [], [], human


def _cmd_db_migrate(
    cfg: Config, args: argparse.Namespace
) -> tuple[int, int, dict[str, Any], list[dict], list[dict], list[str]]:
    """Migrate v1 -> v2. Reports what moved; refuses to pretend it did nothing."""
    conn = db.connect(cfg.db_path)
    try:
        version = db.detect_version(conn)
        if version is None:
            raise DbCorrupt(f"No djset schema found at {cfg.db_path}")

        if args.check:
            needs = version == 1
            data = {"path": str(cfg.db_path), "schema_version": version, "needs_migration": needs}
            human = [
                f"{cfg.db_path}: schema v{version} — "
                + ("migration needed" if needs else "up to date")
            ]
            return (1 if needs else 0), version, data, [], [], human

        result = db.migrate_v1_to_v2(conn)
        data = {"path": str(cfg.db_path), **result}
        counts = result.get("counts", {})
        if result["migrated"]:
            human = [
                f"Migrated {cfg.db_path} to schema v{db.SCHEMA_VERSION}",
                *(f"  {name}: {value}" for name, value in counts.items()),
            ]
        else:
            human = [f"{cfg.db_path} is already at schema v{db.SCHEMA_VERSION}"]
        return 0, db.check_schema(conn), data, [], [], human
    finally:
        conn.close()


def _cmd_db_info(cfg: Config) -> tuple[int, int, dict[str, Any], list[dict], list[dict], list[str]]:
    conn, schema_version = _open_existing_db(cfg, require_v2=False)
    try:
        info = queries.db_info(conn)
        accepted_ids = {m["model_id"] for m in info["models"] if m.get("accepted")}
        models_list = [
            {"model_id": model_id, "accepted": model_id in accepted_ids}
            for model_id in models_mod.MODELS
        ]
        data = {
            "schema_version": info["schema_version"],
            "path": str(cfg.db_path),
            "tracks": info["tracks"],          # recordings; `tracks` kept for CLI stability
            "recordings": info.get("recordings", info["tracks"]),
            "assets": info.get("assets", 0),
            "runs": info["runs"],
            "attrs": info["attrs"],
            "models": models_list,
        }
        if info.get("migration_required"):
            data["migration_required"] = True
        human = [
            f"db={cfg.db_path} schema=v{info['schema_version']} "
            f"recordings={data['recordings']} assets={data['assets']} "
            f"runs={info['runs']} attrs={info['attrs']}"
            + ("  MIGRATION REQUIRED: djset db migrate" if info.get("migration_required") else "")
        ]
        return 0, schema_version, data, [], [], human
    finally:
        conn.close()


def _cmd_scan(
    args: argparse.Namespace, cfg: Config
) -> tuple[int, int, dict[str, Any], list[dict], list[dict], list[str]]:
    paths = [Path(p) for p in args.paths]
    for p in paths:
        if not p.exists():
            raise UsageError(f"Path does not exist: {p}")

    conn, schema_version = _open_existing_db(cfg)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            res = ingest_scan(conn, paths, recursive=not args.no_recursive)
        tracks_sorted = sorted(res.tracks, key=lambda t: t["track_id"])
        data = {
            "added": res.added,
            "updated": res.updated,
            "skipped": res.skipped,
            "unsupported": res.unsupported,
            "tracks": tracks_sorted,
        }
        human = [
            f"{t['status'].upper():<7s} {t['track_id'][:8]}  {t['path']}"
            for t in tracks_sorted
        ]
        if not human:
            human = [
                f"added={res.added} updated={res.updated} "
                f"skipped={res.skipped} unsupported={res.unsupported}"
            ]
        return 0, schema_version, data, res.warnings, [], human
    finally:
        conn.close()


def _collect_analyze_errors(
    conn: sqlite3.Connection, batch: BatchResult
) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    for tr in batch.tracks:
        for analyzer_name, st in tr.analyzers.items():
            if st != "error":
                continue
            row = conn.execute(
                """
                SELECT error_code, error_message
                FROM analysis_run
                WHERE recording_id = ? AND analyzer = ? AND status = 'error'
                ORDER BY rowid DESC
                LIMIT 1
                """,
                (tr.track_id, analyzer_name),
            ).fetchone()
            errors.append(
                {
                    "code": (row["error_code"] if row and row["error_code"] else "internal"),
                    "message": (row["error_message"] if row and row["error_message"] else ""),
                    "track_id": tr.track_id,
                    "analyzer": analyzer_name,
                }
            )
    return errors


def _cmd_analyze(
    args: argparse.Namespace, cfg: Config
) -> tuple[int, int, dict[str, Any], list[dict], list[dict], list[str]]:
    if not args.all and not args.track_ids:
        raise UsageError("Specify one or more TRACK_IDs or --all")
    if args.all and args.track_ids:
        raise UsageError("Cannot combine --all with explicit TRACK_IDs")

    # Validate analyzer names early before opening or mutating DB state.
    registry.resolve(args.analyzers)

    conn, schema_version = _open_existing_db(cfg)
    try:
        track_paths: dict[str, Path] = {}
        if args.all:
            all_tracks = queries.list_tracks(conn)
            target_ids = sorted(t.track_id for t in all_tracks)
            track_paths = {t.track_id: Path(t.path) for t in all_tracks}
        else:
            unique_ids = sorted(dict.fromkeys(args.track_ids))
            for tid in unique_ids:
                track = queries.get_track(conn, tid)
                if track is None:
                    raise TrackNotFound(f"Track not found: {tid}", track_id=tid)
                track_paths[tid] = Path(track.path)
            target_ids = unique_ids

        with contextlib.redirect_stdout(sys.stderr):
            batch = run_batch(
                conn,
                cfg,
                target_ids,
                names=args.analyzers,
                force=bool(args.force),
            )

        errors = _collect_analyze_errors(conn, batch)
        has_error = bool(errors) or batch.counts.get("error", 0) > 0
        exit_code = 2 if has_error else 0

        data = {
            "tracks": [
                {
                    "track_id": tr.track_id,
                    "status": tr.status,
                    "analyzers": tr.analyzers,
                    "attrs": tr.attrs,
                }
                for tr in batch.tracks
            ],
            "counts": batch.counts,
        }

        human: list[str] = []
        for tr in batch.tracks:
            label = "OK" if tr.status == "ok" else "ERROR"
            path = track_paths.get(tr.track_id, Path(tr.track_id))
            human.append(_format_track_human(tr.track_id, path, label, tr.attrs))
        if not human:
            human = ["0 tracks analyzed"]

        return exit_code, schema_version, data, batch.warnings, errors, human
    finally:
        conn.close()


def _cmd_show(
    args: argparse.Namespace, cfg: Config
) -> tuple[int, int, dict[str, Any], list[dict], list[dict], list[str]]:
    conn, schema_version = _open_existing_db(cfg)
    try:
        track = queries.get_track(conn, args.track_id)
        if track is None:
            raise TrackNotFound(
                f"Track not found: {args.track_id}", track_id=args.track_id
            )
        attrs_map = queries.get_attributes(conn, track.track_id)
        cues_list = queries.get_cues(conn, track.track_id)
        formatted_attrs = {
            name: {
                "value": attr.value,
                "provenance": attr.provenance.value,
                "source": attr.source,
                "confidence": attr.confidence,
            }
            for name, attr in sorted(attrs_map.items())
        }
        data = {
            # `track_id` is the recording id: the durable identity, not the file.
            "recording_id": track.recording_id,
            "track_id": track.recording_id,
            "asset_id": track.asset_id,
            "title": Path(track.path).stem if track.path else None,
            "assets": queries.list_assets(conn, track.recording_id),
            "attrs": formatted_attrs,
            "cues": cues_list,
        }
        human = [
            _format_track_human(
                track.track_id,
                Path(track.path),
                "OK",
                formatted_attrs,
                cues_count=len(cues_list),
            )
        ]
        return 0, schema_version, data, [], [], human
    finally:
        conn.close()


def _cmd_models_list(cfg: Config) -> tuple[int, int, dict[str, Any], list[dict], list[dict], list[str]]:
    conn, schema_version = _open_existing_db(cfg)
    try:
        statuses = models_mod.status(cfg, conn)
        data = {"models": statuses}
        human = [
            f"{m['model_id']:<8s} present={str(m['present']).lower()} "
            f"accepted={str(m['accepted']).lower()}  {m['clause']}"
            for m in statuses
        ]
        return 0, schema_version, data, [], [], human
    finally:
        conn.close()


def _cmd_models_fetch(
    args: argparse.Namespace, cfg: Config
) -> tuple[int, int, dict[str, Any], list[dict], list[dict], list[str]]:
    meta = models_mod.MODELS.get(args.model_id)
    if meta is None:
        raise UsageError(f"Unknown model: {args.model_id!r}")
    clause = str(meta["clause"])
    if not args.accept_licence:
        raise LicenceNotAccepted(clause)

    conn, schema_version = _open_existing_db(cfg)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            dest = models_mod.fetch_model(
                cfg, conn, args.model_id, accept_licence=True
            )
        data = {
            "model_id": args.model_id,
            "path": str(dest),
            "accepted": True,
            "clause": clause,
        }
        human = [clause, f"Fetched {args.model_id} -> {dest}"]
        return 0, schema_version, data, [], [], human
    finally:
        conn.close()


def _cmd_bench(
    args: argparse.Namespace, cfg: Config
) -> tuple[int, int, dict[str, Any], list[dict], list[dict], list[str]]:
    try:
        if args.command_name == "bench run":
            from djset.bench import run as bench_run  # type: ignore[import-not-found]

            res = bench_run(cfg, Path(args.manifest))
        else:
            from djset.bench import report as bench_report  # type: ignore[import-not-found]

            res = bench_report(cfg, args.run_id)
    except (ImportError, NotImplementedError) as exc:
        raise _NotImplementedCliError(
            str(exc) or "bench module is not implemented"
        ) from exc

    return 0, _SCHEMA_VERSION, res, [], [], [json.dumps(res)]


def _dispatch(
    args: argparse.Namespace, cfg: Config
) -> tuple[int, int, Any, list[dict], list[dict], list[str]]:
    cmd = args.command_name
    if cmd == "db init":
        return _cmd_db_init(cfg)
    if cmd == "db info":
        return _cmd_db_info(cfg)
    if cmd == "db migrate":
        return _cmd_db_migrate(cfg, args)
    if cmd == "scan":
        return _cmd_scan(args, cfg)
    if cmd == "analyze":
        return _cmd_analyze(args, cfg)
    if cmd == "show":
        return _cmd_show(args, cfg)
    if cmd == "models list":
        return _cmd_models_list(cfg)
    if cmd == "models fetch":
        return _cmd_models_fetch(args, cfg)
    if cmd in ("bench run", "bench report"):
        return _cmd_bench(args, cfg)
    raise UsageError(f"Unknown command: {cmd}")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point returning an integer exit code."""
    configure_logging()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    json_mode = "--json" in raw_argv
    command_name = _infer_command_name(raw_argv)

    parser = _build_parser()
    try:
        args = parser.parse_args(raw_argv)
        json_mode = bool(getattr(args, "json", json_mode))
        command_name = str(getattr(args, "command_name", command_name))
        cfg = Config.resolve(db_path=getattr(args, "db", None))
        exit_code, schema_version, data, warnings, errors, human_lines = _dispatch(
            args, cfg
        )
        if json_mode:
            payload = _envelope(
                ok=(exit_code == 0),
                command=command_name,
                schema_version=schema_version,
                data=data,
                warnings=warnings,
                errors=errors,
            )
            sys.stdout.write(json.dumps(payload) + "\n")
        else:
            for line in human_lines:
                sys.stdout.write(line + "\n")
        return exit_code
    except SystemExit as exc:
        if exc.code is None:
            return 0
        return int(exc.code) if isinstance(exc.code, int) else 1
    except DjsetError as exc:
        if isinstance(exc, LicenceNotAccepted):
            sys.stderr.write(exc.message + "\n")
        elif not json_mode:
            sys.stderr.write(f"error[{exc.code}]: {exc}\n")

        if json_mode:
            payload = _envelope(
                ok=False,
                command=command_name,
                schema_version=_SCHEMA_VERSION,
                data=None,
                warnings=[],
                errors=[
                    {
                        "code": exc.code,
                        "message": str(exc),
                        "track_id": exc.track_id,
                        "analyzer": exc.analyzer,
                    }
                ],
            )
            sys.stdout.write(json.dumps(payload) + "\n")
        return exc.exit_code
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        if json_mode:
            payload = _envelope(
                ok=False,
                command=command_name,
                schema_version=_SCHEMA_VERSION,
                data=None,
                warnings=[],
                errors=[
                    {
                        "code": "internal",
                        "message": str(exc) or type(exc).__name__,
                        "track_id": None,
                        "analyzer": None,
                    }
                ],
            )
            sys.stdout.write(json.dumps(payload) + "\n")
        return 3
