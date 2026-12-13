from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import traceback
from datetime import datetime, timezone
from dataclasses import replace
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
from djset.mix.export import FORMATS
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

    # proofs ... — the bench's own litter: a ProofRun deletes itself, and these two commands
    # are for the runs somebody chose to keep.
    proofs_parser = root_sub.add_parser(
        "proofs", help="Proof-run directories: list the kept ones, purge them"
    )
    proofs_sub = proofs_parser.add_subparsers(dest="subcommand", required=True)

    proofs_list = proofs_sub.add_parser(
        "list", parents=[common], help="Proof runs under the root, newest first"
    )
    proofs_list.set_defaults(command_name="proofs list")

    proofs_purge = proofs_sub.add_parser(
        "purge", parents=[common],
        help="Delete proof runs (anything resolving outside the root is refused)",
    )
    proofs_purge.add_argument(
        "--older-than-hours", type=float, default=0.0, metavar="N",
        help="Only runs at least N hours old (default 0: every run)",
    )
    proofs_purge.add_argument(
        "--dry-run", action="store_true",
        help="Report what would be deleted and how many bytes it would free; delete nothing",
    )
    proofs_purge.set_defaults(command_name="proofs purge")

    # ---- sequence / mix --------------------------------------------------
    seq_parser = root_sub.add_parser(
        "sequence", parents=[common], help="Order a set from analysed tracks"
    )
    _add_sequence_args(seq_parser)
    seq_parser.set_defaults(command_name="sequence")

    mix_parser = root_sub.add_parser("mix", help="Mix projects: build and inspect")
    mix_sub = mix_parser.add_subparsers(dest="subcommand", required=True)

    mix_build = mix_sub.add_parser(
        "build", parents=[common], help="Sequence, plan transitions and render to one file"
    )
    mix_build.add_argument("--out", required=True, metavar="PATH", help="Output WAV path")
    _add_sequence_args(mix_build)
    mix_build.add_argument(
        "--keylock", choices=("repitch", "stretch"), default="repitch",
        help="repitch (turntable, default) or stretch (pitch preserved)",
    )
    mix_build.add_argument("--target-lufs", type=float, default=None)
    mix_build.add_argument("--sample-rate", type=int, default=44100)
    mix_build.add_argument("--ceiling-db", type=float, default=-1.0)
    mix_build.add_argument(
        "--preview-bars", type=float, default=None,
        help="Render only this many bars from the start (same code path as the final)",
    )
    mix_build.set_defaults(command_name="mix build")

    mix_show = mix_sub.add_parser(
        "show", parents=[common], help="Show a stored mix project and its transitions"
    )
    mix_show.add_argument("project_id", metavar="PROJECT_ID")
    mix_show.set_defaults(command_name="mix show")

    mix_export = mix_sub.add_parser(
        "export", parents=[common], help="Deliver a rendered project in every format, plus a cue sheet"
    )
    mix_export.add_argument("project_id", metavar="PROJECT_ID")
    mix_export.add_argument("--out", required=True, metavar="DIR", help="Delivery directory")
    mix_export.add_argument(
        "--formats", default="wav24,flac24,wav16,aiff24,mp3_320",
        help=f"comma separated, from {', '.join(FORMATS)}",
    )
    mix_export.add_argument("--title", default=None, help="Mix title for the cue sheet and filenames")
    mix_export.set_defaults(command_name="mix export")

    taste_parser = root_sub.add_parser(
        "taste", help="What he keeps, and what it teaches about the ranker"
    )
    taste_sub = taste_parser.add_subparsers(dest="subcommand", required=True)
    for kind, blurb in (
        ("shown", "Record that a pairing was put in front of him"),
        ("keep", "Record that he kept this pairing"),
        ("reject", "Record that he turned this pairing down"),
    ):
        sub = taste_sub.add_parser(kind, parents=[common], help=blurb)
        sub.add_argument("lead", metavar="LEAD", help="Lead recording id")
        sub.add_argument("bed", metavar="BED", help="Bed recording id")
        if kind == "shown":
            sub.add_argument("--render", default="", help="Path to the rendered audio")
        else:
            sub.add_argument("--why", default="", help="His reason, verbatim")
        sub.set_defaults(command_name=f"taste {kind}")

    taste_closed = taste_sub.add_parser(
        "closed", parents=[common], help="Directions the ear has closed: read before building a bench"
    )
    taste_closed.set_defaults(command_name="taste closed")

    taste_close = taste_sub.add_parser(
        "close", parents=[common],
        help="Close a direction, with the evidence: so nobody builds the bench again",
    )
    taste_close.add_argument("direction", metavar="DIRECTION", help="What is closed, in a phrase")
    taste_close.add_argument("--why", required=True, help="The measurement or verdict that settled it")
    taste_close.add_argument(
        "--evidence", default=None, metavar="KEY=VALUE", action="append",
        help="A number that supports it, repeatable (e.g. --evidence ceiling_db=1.2)",
    )
    taste_close.set_defaults(command_name="taste close")

    taste_report = taste_sub.add_parser(
        "report", parents=[common], help="Which heuristics actually predict his taste"
    )
    taste_report.add_argument(
        "--implicit-before", default=None, metavar="DATE",
        help="Also treat pairings shown before this ISO date and never kept as rejections",
    )
    taste_report.add_argument("--verbose", action="store_true", help="Show the raw values")
    taste_report.set_defaults(command_name="taste report")

    # The loops finder ships its own parser (djset.loops.__main__ shares this envelope and
    # contract), so `loops` is registered for discovery and forwarded whole. main() delegates
    # to it *before* parse_args when it is the first word — this stub exists so root --help
    # lists it, and dispatch rejects the exotic flag-first order with the correct form.
    loops_parser = root_sub.add_parser(
        "loops", help="Loop/break finder (forwards to the djset.loops CLI)"
    )
    loops_parser.add_argument(
        "loops_args",
        nargs=argparse.REMAINDER,
        metavar="…",
        help="arguments passed through to the loop finder",
    )
    loops_parser.set_defaults(command_name="loops")

    # The effects studio does the same thing for the same reason: it owns its parser, its
    # envelope and its flavors, so `effects` is registered for discovery and forwarded whole.
    effects_parser = root_sub.add_parser(
        "effects", help="Effects rack: apply chains and flavors (forwards to the djset.effects CLI)"
    )
    effects_parser.add_argument(
        "effects_args",
        nargs=argparse.REMAINDER,
        metavar="…",
        help="arguments passed through to the effects CLI",
    )
    effects_parser.set_defaults(command_name="effects")

    # Headphone correction owns its own parser too: it is a data question (which model, which
    # curve) and a render question (what the curve does), not a pipeline stage.
    headphones_parser = root_sub.add_parser(
        "headphones",
        help="Headphone correction curves: list, inspect, and print the chain (forwards to djset.headphones)",
    )
    headphones_parser.add_argument(
        "headphones_args",
        nargs=argparse.REMAINDER,
        metavar="…",
        help="arguments passed through to the headphones CLI",
    )
    headphones_parser.set_defaults(command_name="headphones")

    # The second pass on a bed, as a pipeline stage of its own. A bed is a render input, so the
    # stage that cleans it belongs to the committed CLI rather than to whichever driver built
    # the batch (djset.mashup.bedclean, docs/surgery.md 7).
    clean_parser = root_sub.add_parser(
        "clean-bed",
        parents=[common],
        help="Second pass on a bed stem: remove the ghost of its own vocal stem",
    )
    clean_parser.add_argument("--bed", required=True, metavar="WAV",
                              help="the instrumental / no_vocals stem")
    clean_parser.add_argument("--vocal", required=True, metavar="WAV",
                              help="the vocals stem it was separated from")
    clean_parser.add_argument("--out", required=True, metavar="WAV",
                              help="where to write the cleaned bed")
    clean_parser.add_argument("--force", action="store_true",
                              help="replace a bed a published render was made from")
    clean_parser.set_defaults(command_name="clean-bed")

    # The front end. One stdlib server, three static design directions, no build chain and no
    # new dependency (docs/gui.md). It reads the stores read-only and serves the pages from
    # djset/gui/static, so `git pull` is the whole install.
    serve_parser = root_sub.add_parser(
        "serve", parents=[common], help="Local web front end: the design fork"
    )
    serve_parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="interface to bind (use 0.0.0.0 to reach it from the phone over Tailscale)",
    )
    serve_parser.add_argument(
        "--port", type=int, default=8777, help="port (default 8777)"
    )
    serve_parser.add_argument(
        "--open", action="store_true", help="open the fork page in the default browser"
    )
    serve_parser.set_defaults(command_name="serve")

    # The mashup studio: one command from two tracks to a measured render. The separation it
    # runs is a subprocess in its own environment (weights licence, see djset/mashup/pipeline.py),
    # and everything it measures is written beside the render rather than kept in a report.
    mashup_parser = root_sub.add_parser(
        "mashup", help="Mashup studio: separate a lead, measure it, render it against a bed"
    )
    mashup_sub = mashup_parser.add_subparsers(dest="subcommand", required=True)

    mashup_status = mashup_sub.add_parser(
        "status", parents=[common], help="What separator and weights are installed, and their licence"
    )
    mashup_status.set_defaults(command_name="mashup status")

    mashup_build = mashup_sub.add_parser(
        "build", parents=[common],
        help="Separate a lead's voice, measure it, and render it against a bed",
    )
    mashup_build.add_argument("--lead", required=False, metavar="ARTIST - TRACK",
                              help="the lead, as the library names it")
    mashup_build.add_argument("--bed", required=False, metavar="ARTIST - TRACK",
                              help="the bed, as the library names it")
    # The console knows a track by the file it holds, not by the credit a catalogue spells it
    # with -- the preview on disk is "4 Etoiles - Doly [1638aac5].m4a" while the catalogue says
    # "4 Étoiles". Resolving the accent-free name would pick the wrong file or none, so a caller
    # that already has the path passes the path and the credit is read off the filename.
    mashup_build.add_argument("--lead-file", default=None, metavar="PATH",
                              help="the lead's audio, by path (instead of --lead)")
    mashup_build.add_argument("--bed-file", default=None, metavar="PATH",
                              help="the bed's audio, by path (instead of --bed)")
    # No separator on this machine, or a lead that should be heard whole: render the lead's own
    # mix as the top layer and say so in the plan. A "vs." render is a real object; a render that
    # claimed to hold an isolated voice it never had is not.
    mashup_build.add_argument("--lead-in-full", action="store_true",
                              help="use the lead's own mix as the top layer, with no separation")
    mashup_build.add_argument("--out", required=True, metavar="WAV", help="where to write the render")
    mashup_build.add_argument("--plan", default=None, metavar="JSON",
                              help="measurement sidecar (default: the render's path with .json)")
    mashup_build.add_argument("--vocal", default=None, metavar="WAV",
                              help="use this vocal stem instead of running the separator")
    mashup_build.add_argument("--stems-dir", default=None, metavar="DIR",
                              help="where separated stems are cached (default: ~/.local/share/djset/mashup-stems)")
    mashup_build.add_argument("--seconds", type=float, default=None, metavar="S",
                              help="excerpt length; the render rounds down to a bar line")
    mashup_build.add_argument("--duck", type=float, default=0.0, metavar="DB",
                              help="sidechain depth: pull the bed down under his voice by up to DB")
    mashup_build.add_argument("--bed-under", type=float, default=3.0, metavar="DB",
                              help="how far under the lead the bed sits in loudness (default 3)")
    mashup_build.add_argument("--max-stretch", type=float, default=12.0, metavar="PCT",
                              help="refuse a pairing whose bed must stretch further than this")
    # The bleed gate. A separated voice that leaves the bed explaining it renders as a file with
    # audible voice in the bed, and the only way anyone found out was Chris listening to a render he
    # waited for. Refusing costs a command; the number travels with the refusal so the decision is
    # his and not the gate's.
    mashup_build.add_argument("--bleed-gate", type=float, default=None, metavar="DB",
                              help="refuse a lead whose separated voice leaves more than DB of the "
                                   "bed explained by it (default: pipeline.GATE_BLEED_DB)")
    mashup_build.add_argument("--accept-bleed", action="store_true",
                              help="render a lead that fails the bleed gate anyway; the plan records it")
    mashup_build.add_argument("--force-separate", action="store_true",
                              help="re-run the separator even when a stem is cached")
    mashup_build.add_argument("--allow-unlocked", action="store_true",
                              help="render a bed that does not hold one tempo (the plan says so)")
    mashup_build.set_defaults(command_name="mashup build")

    # Last.fm history: read-only, keyless through a community proxy (creating an API key is
    # Pro-gated), stored under ~/.local/share/djset/lastfm/ and never in this tree.
    lastfm_parser = root_sub.add_parser(
        "lastfm", help="Chris's Last.fm history: sync it locally, or report on it"
    )
    lastfm_sub = lastfm_parser.add_subparsers(dest="subcommand", required=True)

    lastfm_sync = lastfm_sub.add_parser(
        "sync", parents=[common],
        help="Fetch new scrobbles and the loved list into ~/.local/share/djset/lastfm/",
    )
    lastfm_sync.add_argument(
        "--user", default=None, metavar="NAME",
        help="Last.fm username (stored in the config file, never in the repo)",
    )
    lastfm_sync.add_argument(
        "--full", action="store_true",
        help="Re-read the whole history instead of only plays newer than the newest stored",
    )
    lastfm_sync.add_argument(
        "--pacing", type=float, default=1.0, metavar="SECONDS",
        help="Pause between requests; the proxy is somebody else's server (default 1.0)",
    )
    lastfm_sync.add_argument(
        "--max-pages", type=int, default=None, metavar="N",
        help="Stop after N pages per list (a smoke test, not a sync)",
    )
    lastfm_sync.set_defaults(command_name="lastfm sync")

    lastfm_status = lastfm_sub.add_parser(
        "status", parents=[common], help="What is stored, from where, and via which transport"
    )
    lastfm_status.set_defaults(command_name="lastfm status")

    # The collection: everything Chris owns, including the tracks no render will ever touch.
    # Personal data lives under DJSET_LIBRARY_HOME (~/.local/share/djset/library), never here.
    library_parser = root_sub.add_parser(
        "library", help="Index, identify, enrich, analyze and place a music collection"
    )
    library_sub = library_parser.add_subparsers(dest="subcommand", required=True)

    def _lib_common(sub_parser: argparse.ArgumentParser) -> None:
        sub_parser.add_argument(
            "--home", default=None, metavar="DIR",
            help="Library home (default: $DJSET_LIBRARY_HOME or ~/.local/share/djset/library)",
        )

    lib_scan = library_sub.add_parser(
        "scan", parents=[common], help="Walk a tree read-only: probe, hash, decode-check, fingerprint"
    )
    _lib_common(lib_scan)
    lib_scan.add_argument("root", help="Directory to index (may be read-only, e.g. an external drive)")
    lib_scan.add_argument("--jobs", type=int, default=4, help="Parallel decode workers (default 4)")
    lib_scan.add_argument(
        "--recheck", action="store_true", help="Re-probe files whose size and mtime are unchanged"
    )
    lib_scan.set_defaults(command_name="library scan")

    lib_identify = library_sub.add_parser(
        "identify", parents=[common], help="Fingerprint → AcoustID → MusicBrainz, or quarantine"
    )
    _lib_common(lib_identify)
    lib_identify.add_argument("--limit", type=int, default=None, metavar="N")
    lib_identify.add_argument(
        "--recheck", action="store_true",
        help="Revisit files left unidentified or ambiguous (cheap; skips resolved files)",
    )
    lib_identify.add_argument(
        "--recheck-all", action="store_true",
        help="Re-resolve every file, including ones already resolved",
    )
    lib_identify.add_argument(
        "--fingerprint", choices=["when-needed", "always", "never"], default="when-needed",
        help="when-needed (default): files whose tags name artist and title need no lookup; "
        "always: fingerprint every file; never: text search only",
    )
    lib_identify.add_argument("--offline", action="store_true", help="Fingerprint only; no network")
    lib_identify.add_argument("--no-acoustid", action="store_true")
    lib_identify.add_argument("--no-musicbrainz", action="store_true")
    lib_identify.set_defaults(command_name="library identify")

    lib_enrich = library_sub.add_parser(
        "enrich", parents=[common], help="MusicBrainz / Deezer / Discogs / Last.fm → claims"
    )
    _lib_common(lib_enrich)
    lib_enrich.add_argument("--limit", type=int, default=None, metavar="N")
    lib_enrich.add_argument(
        "--sources", default=",".join(("musicbrainz", "deezer", "discogs", "lastfm")),
        help="Comma-separated subset of musicbrainz,deezer,discogs,lastfm",
    )
    lib_enrich.add_argument("--force", action="store_true", help="Re-ask sources already asked")
    lib_enrich.add_argument("--offline", action="store_true")
    lib_enrich.set_defaults(command_name="library enrich")

    lib_acquire = library_sub.add_parser(
        "acquire", parents=[common],
        help="What to go and get: scrobbles ranked by plays, loved first, minus what is on disk",
    )
    _lib_common(lib_acquire)
    lib_acquire.add_argument(
        "--top", type=int, default=200, metavar="N",
        help="Rows in the 'acquire these first' section (default 200)",
    )
    lib_acquire.add_argument(
        "--include-owned", action="store_true",
        help="Keep pairs the catalog already resolves instead of excluding them",
    )
    lib_acquire.add_argument(
        "--lastfm-dir", default=None, metavar="DIR",
        help="Last.fm store (default: $DJSET_LASTFM_DIR or ~/.local/share/djset/lastfm)",
    )
    lib_acquire.set_defaults(command_name="library acquire")

    lib_clean = library_sub.add_parser(
        "clean", parents=[common],
        help="Repair wrong tags and purge unidentifiable rows from the scrobble record",
    )
    _lib_common(lib_clean)
    lib_clean.add_argument(
        "--dry-run", action="store_true",
        help="Classify and count, write nothing",
    )
    lib_clean.add_argument(
        "--lastfm-dir", default=None, metavar="DIR",
        help="Last.fm store (default: $DJSET_LASTFM_DIR or ~/.local/share/djset/lastfm)",
    )
    lib_clean.set_defaults(command_name="library clean")

    lib_curate = library_sub.add_parser(
        "curate", parents=[common],
        help="Measure and classify previews into the curation catalogue (audio optional)",
    )
    _lib_common(lib_curate)
    lib_curate.add_argument(
        "--report", default=None, metavar="PATH",
        help="Where to write the readable report (default: <library home>/curation.md)",
    )
    lib_curate.set_defaults(command_name="library curate")

    lib_fetch = library_sub.add_parser(
        "fetch", parents=[common],
        help="Turn the acquisition list into preview audio (iTunes Search, keyless)",
    )
    _lib_common(lib_fetch)
    lib_fetch.add_argument(
        "--top", type=int, default=200, metavar="N",
        help="Rows to work through from the top of the list (default 200)",
    )
    lib_fetch.add_argument(
        "--dry-run", action="store_true",
        help="Search and decide, but write no audio and no sidecars",
    )
    lib_fetch.add_argument(
        "--track", action="append", default=[], metavar="'ARTIST - TRACK'",
        help="Fetch exactly this track (repeatable). The on-demand path: the arranger asks for "
        "the two tracks a pairing needs, not for row 1,700 of a list.",
    )
    lib_fetch.add_argument(
        "--from-file", default=None, metavar="PATH",
        help="Read 'ARTIST - TRACK' lines (tab or ' - ' separated) and fetch exactly those",
    )
    lib_fetch.add_argument(
        "--refetch-missing", action="store_true",
        help="Re-fetch exactly the tracks whose audio is gone but whose sidecar survived "
        "(the reconcile's missing list, matched on the sidecar's own artist and track; "
        "capped by --top)",
    )
    lib_fetch.add_argument(
        "--retry-known", action="store_true",
        help="Ask again about rows already recorded as absent or ambiguous",
    )
    lib_fetch.add_argument(
        "--min-free-gb", type=float, default=3.5, metavar="GB",
        help="Stop before a download when free space is below this floor (default 3.0)",
    )
    lib_fetch.add_argument(
        "--prune-previews", action="store_true",
        help="Delete preview audio and keep every sidecar, catalog row and feature "
        "(with --dry-run: report what would go)",
    )
    lib_fetch.add_argument(
        "--lastfm-dir", default=None, metavar="DIR",
        help="Last.fm store (default: $DJSET_LASTFM_DIR or ~/.local/share/djset/lastfm)",
    )
    lib_fetch.set_defaults(command_name="library fetch")

    lib_creds = library_sub.add_parser(
        "credentials", parents=[common], help="Show or set a key stored at 0600 on this machine"
    )
    lib_creds.add_argument("action", choices=["show", "set"])
    lib_creds.add_argument("service", nargs="?", default="acoustid")
    lib_creds.add_argument("field", nargs="?", default=None,
                           help="application | user (for `set`)")
    lib_creds.add_argument("--value", default=None,
                           help="Avoid: prefer stdin, which keeps the key out of shell history")
    lib_creds.set_defaults(command_name="library credentials")

    lib_analyze = library_sub.add_parser(
        "analyze", parents=[common], help="BPM, key, loudness, DR, onset profile, from local audio"
    )
    _lib_common(lib_analyze)
    lib_analyze.add_argument("--limit", type=int, default=None, metavar="N")
    lib_analyze.add_argument("--force", action="store_true")
    lib_analyze.add_argument("--analyzers", default="tempo,key,energy")
    lib_analyze.set_defaults(command_name="library analyze")

    lib_dedupe = library_sub.add_parser(
        "dedupe", parents=[common], help="Find duplicate copies; --apply moves losers to trash"
    )
    _lib_common(lib_dedupe)
    lib_dedupe.add_argument("--apply", action="store_true", help="Move the losing copies to trash")
    lib_dedupe.add_argument("--limit-groups", type=int, default=None, metavar="N")
    lib_dedupe.set_defaults(command_name="library dedupe")

    lib_place = library_sub.add_parser(
        "place", parents=[common], help="Canonical tree + crates + rekordbox.xml (plan first)"
    )
    _lib_common(lib_place)
    lib_place.add_argument("dest", help="Where the canonical tree goes")
    lib_place.add_argument("--apply", action="store_true", help="Execute the printed plan")
    lib_place.add_argument("--copy", action="store_true", help="Real copies instead of hardlinks")
    lib_place.add_argument("--move", action="store_true", help="Move the originals (destructive)")
    lib_place.add_argument(
        "--write-tags", action="store_true",
        help="Write MBIDs/ISRC/BPM/key/ReplayGain into the placed files (forces --copy)",
    )
    lib_place.add_argument("--include-unidentified", action="store_true")
    lib_place.add_argument("--rekordbox", default=None, metavar="XML", help="Also write this XML")
    lib_place.add_argument("--limit", type=int, default=None, metavar="N")
    lib_place.set_defaults(command_name="library place")

    lib_export = library_sub.add_parser(
        "export", parents=[common], help="Rekordbox-compatible XML from the catalog"
    )
    _lib_common(lib_export)
    lib_export.add_argument("root", help="The placed tree to describe")
    lib_export.add_argument("--rekordbox", required=True, metavar="XML")
    lib_export.add_argument("--limit", type=int, default=None, metavar="N")
    lib_export.set_defaults(command_name="library export")

    lib_sidecar = library_sub.add_parser(
        "sidecar", parents=[common], help="Write per-track JSON keyed by content hash"
    )
    _lib_common(lib_sidecar)
    lib_sidecar.add_argument("--limit", type=int, default=None, metavar="N")
    lib_sidecar.set_defaults(command_name="library sidecar")

    lib_status = library_sub.add_parser(
        "status", parents=[common], help="What has actually been done, per stage"
    )
    _lib_common(lib_status)
    lib_status.set_defaults(command_name="library status")

    lib_verify = library_sub.add_parser(
        "verify", parents=[common],
        help="Check every store against the filesystem: does it still describe audio that exists?",
    )
    _lib_common(lib_verify)
    lib_verify.add_argument(
        "--mark-missing", action="store_true",
        help="Stamp missing_at/missing_since on the rows that name absent files (never deletes "
        "a row: the row is the evidence the audio existed)",
    )
    lib_verify.set_defaults(command_name="library verify")

    return parser


def _add_sequence_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--name", default=None, help="Project / set name")
    parser.add_argument("--mode", choices=("mood", "fuzzy"), default="mood")
    parser.add_argument("--key-weight", type=float, default=0.55)
    parser.add_argument("--bpm-weight", type=float, default=0.30)
    parser.add_argument("--energy-weight", type=float, default=0.15)
    parser.add_argument("--first", default=None, metavar="TRACK", help="Locked opener")
    parser.add_argument("--last", default=None, metavar="TRACK", help="Locked closer")
    parser.add_argument("--length", type=int, default=None, help="How many tracks")
    parser.add_argument("--direction", choices=("free", "asc", "desc"), default="free")
    parser.add_argument(
        "--max-bpm-jump", type=float, default=137.0, metavar="CENTS",
        help="Refuse tempo moves wider than this (default 137 cents ~ 8%%). "
             "Tracks that cannot reach any partner are reported, not force-fitted.",
    )
    parser.add_argument(
        "--allow-tempo-jump", action="store_true",
        help="When nothing beat-matches, cut or crossfade without tempo sync instead of "
             "refusing or repitching. Each track plays at its own speed.",
    )
    parser.add_argument("--transition-bars", type=float, default=8.0)
    parser.add_argument("--target-bpm", type=float, default=None)
    parser.add_argument("--seed", type=int, default=7)


#: Options that consume the next token, so the command word is not the token after them.
_VALUE_OPTIONS: tuple[str, ...] = ("--db", "--analyzer", "--manifest")


def _command_index(argv: list[str]) -> int | None:
    """Index of the first token that is neither an option nor an option's value."""
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--":
            return index + 1 if index + 1 < len(argv) else None
        if token.startswith("-"):
            index += 1
            if "=" not in token and token in _VALUE_OPTIONS:
                index += 1  # skip the value too
            continue
        return index
    return None


def _infer_command_name(argv: list[str]) -> str:
    tokens: list[str] = []
    skip_next = False
    for arg in argv:
        if skip_next:
            skip_next = False
            continue
        if arg in _VALUE_OPTIONS:
            skip_next = True
            continue
        if arg.startswith("-"):
            continue
        tokens.append(arg)
        if len(tokens) == 1 and tokens[0] in (
            "scan", "analyze", "show", "sequence", "loops", "clean-bed", "effects"
        ):
            return tokens[0]
        if len(tokens) == 2 and tokens[0] in (
            "db", "models", "bench", "proofs", "mix", "lastfm", "library"
        ):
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
            needs = version < db.SCHEMA_VERSION
            data = {"path": str(cfg.db_path), "schema_version": version, "needs_migration": needs}
            human = [
                f"{cfg.db_path}: schema v{version} — "
                + ("migration needed" if needs else "up to date")
            ]
            return (1 if needs else 0), version, data, [], [], human

        result = db.migrate(conn)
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


def _cmd_clean_bed(
    args: argparse.Namespace,
) -> tuple[int, int, dict[str, Any], list[dict], list[dict], list[str]]:
    """Clean a bed stem through surgery's wiener rung, and register what came out."""
    from djset.mashup.bedclean import clean_bed_file

    try:
        report = clean_bed_file(args.bed, args.vocal, args.out, force=args.force)
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    human = [
        f"cleaned {report['bed']} -> {report['out']}",
        f"  rung kept: {', '.join(report['kept']) if report['kept'] else 'none'} "
        f"({report['reason']})",
        f"  sha256 {report['sha256'][:16]}",
    ]
    if not report["cleaned"]:
        human.append(
            "  NOTE: the bed was not cleaned -- the vocal stem is below the reference floor "
            "or the rung was rejected. It renders as it was; the plan records why."
        )
    return 0, _SCHEMA_VERSION, report, [], [], human


def _split_credit(text: str) -> tuple[str, str]:
    """Split ``ARTIST - TRACK`` at the first `` - ``. The artist half never contains it."""
    if " - " not in text:
        raise UsageError(f"expected 'ARTIST - TRACK', got {text!r}")
    artist, track = text.split(" - ", 1)
    if not artist.strip() or not track.strip():
        raise UsageError(f"expected 'ARTIST - TRACK', got {text!r}")
    return artist.strip(), track.strip()


def _credit_from_path(path: Path) -> tuple[str, str]:
    """The ``ARTIST - TRACK`` credit a preview's own filename already carries.

    The library stores a preview as ``Artist - Title [hash].m4a``, so a caller holding the path
    has the credit in hand and does not need to guess how the catalogue spells it. Refusing a
    filename without a `` - `` is deliberate: inventing an artist from a bare title would put a
    made-up name in the plan.
    """
    stem = path.stem
    if stem.endswith("]") and " [" in stem:
        stem = stem[: stem.rindex(" [")]
    if " - " not in stem:
        raise UsageError(f"cannot read an 'ARTIST - TRACK' credit from {path.name}")
    artist, track = stem.split(" - ", 1)
    if not artist.strip() or not track.strip():
        raise UsageError(f"cannot read an 'ARTIST - TRACK' credit from {path.name}")
    return artist.strip(), track.strip()


def _mashup_source(
    credit: str | None, path: str | None, role: str
) -> tuple[str, str, Path]:
    """Resolve one side of a pairing to (artist, track, audio path), by name or by file."""
    from djset.mashup import pipeline

    if path:
        source = Path(path)
        if not source.is_file():
            raise UsageError(f"no {role} file at {source}")
        artist, track = _credit_from_path(source)
        return artist, track, source
    if not credit:
        raise UsageError(
            f"mashup build needs --{role} 'ARTIST - TRACK' or --{role}-file PATH"
        )
    artist, track = _split_credit(credit)
    return artist, track, pipeline.resolve_preview(artist, track)


def _cmd_mashup_status(args: argparse.Namespace) -> tuple[int, int, dict[str, Any], list[dict], list[dict], list[str]]:
    """Say what the separation stage is, and print the clause that governs its weights."""
    from djset.mashup.pipeline import separator_status

    status = separator_status()
    human = [
        f"separator: {'installed' if status['installed'] else 'MISSING'} -- {status['binary']}",
        f"model: {'present' if status['model_present'] else 'MISSING'} -- {status['model']} "
        f"({status['model_bytes'] / 1e9:.2f} GB)" if status["model_present"] else
        f"model: MISSING -- {status['model']}",
        f"licence: {status['licence']}",
    ]
    return 0, _SCHEMA_VERSION, status, [], [], human


def _lead_timing_line(vocal_measure: Any) -> str:
    """One line about his timing, measured on the stem. Never the band's number."""
    if vocal_measure.vocal_bpm is None:
        return "no lattice of its own -- the tracker cannot fit his separated voice at all"
    base = (
        f"{vocal_measure.vocal_bpm:.2f} BPM, {vocal_measure.vocal_residual_ms:.0f} ms residual, "
        f"{'trusted' if vocal_measure.vocal_trusted else 'untrusted'}"
    )
    if vocal_measure.vocal_trusted and vocal_measure.vocal_drift_ms_end is not None:
        return f"{base}, drift {vocal_measure.vocal_drift_ms_end:+.1f} ms to the excerpt end"
    return f"{base} -- drift not measurable without a lattice of his own"


def _lead_layer_line(vocal_measure: Any, args: argparse.Namespace) -> str:
    """One line about the top layer: what it is, then how its timing measured."""
    if getattr(args, "lead_in_full", False):
        return (
            "the lead's own mix, no separation -- nothing here is an isolated voice, so the "
            "bed is competing with the lead's own backing"
        )
    if getattr(args, "vocal", None):
        return f"a stem you supplied ({Path(args.vocal).name}) -- {_lead_timing_line(vocal_measure)}"
    return f"his stem -- {_lead_timing_line(vocal_measure)}"


def _cmd_mashup_build(args: argparse.Namespace, cfg: Config) -> tuple[int, int, dict[str, Any], list[dict], list[dict], list[str]]:
    """Separate, measure, gate and render one pairing. The plan is written beside the render."""
    from djset.mashup import pipeline
    from djset.mashup.build import Layer
    from djset.mashup.naming import filename, label

    lead_artist, lead_track, lead_src = _mashup_source(args.lead, args.lead_file, "lead")
    bed_artist, bed_track, bed_src = _mashup_source(args.bed, args.bed_file, "bed")

    stems_dir = Path(args.stems_dir) if args.stems_dir else (
        Path.home() / ".local" / "share" / "djset" / "mashup-stems" / "roformer"
    )
    slug = pipeline_slug(f"{lead_artist} - {lead_track}")
    if args.lead_in_full and args.vocal:
        raise UsageError("--lead-in-full and --vocal are two different top layers; pick one")
    if args.lead_in_full:
        # No separator ran, so nothing here may read as a separated voice. `kind` travels into
        # the plan and is the field a reader checks before believing the top layer is his voice
        # alone; `model` says the same thing in words for a human reading the JSON.
        separation = {
            "path": str(lead_src),
            "model": "none -- the lead's own mix, no separation",
            "kind": "full_mix",
            "cached": True,
            "seconds": None,
            "licence": None,
        }
    elif args.vocal:
        separation = {"path": str(args.vocal), "model": "supplied", "kind": "supplied",
                      "cached": True, "seconds": None, "licence": None}
    else:
        try:
            separation = pipeline.separate_vocal(
                lead_src, out_dir=stems_dir, slug=slug, force=args.force_separate
            )
        except pipeline.SeparatorUnavailable as exc:
            raise UsageError(
                f"{exc} -- pass --lead-in-full to render the lead's own mix as the top layer "
                f"instead, or --vocal with a stem you already have"
            ) from exc
        separation.setdefault("kind", "isolated_vocal")

    # The bleed gate, before anything is rendered. Only a stem this pipeline separated is judged:
    # --lead-in-full has no separation to judge, and --vocal is a stem the caller already chose, so
    # refusing it would be overruling them about their own file rather than catching a failure.
    bed_verdict = None
    if separation.get("kind") == "isolated_vocal":
        try:
            bed_verdict = pipeline.judge_bed(
                lead_src,
                str(separation["path"]),
                record=f"{lead_artist} - {lead_track}",
                threshold_db=args.bleed_gate,
            )
        except ValueError as exc:
            raise UsageError(str(exc)) from exc
        if bed_verdict.refused and not args.accept_bleed:
            raise UsageError(bed_verdict.refusal())
        if bed_verdict.refused:
            # Accepted deliberately: the verdict has to say so, or the plan cannot tell a stem that
            # passed from one that was waved through.
            bed_verdict = replace(bed_verdict, accepted=True)

    # The placement lattice comes from his recording, not from the isolated voice: a solo singer
    # gives the tracker almost nothing rhythmic. That lattice is the *band's* time -- it is the
    # only clock in the file and the right thing to cut on -- and his own stem fit is measured
    # separately and reported separately, because it is the audio that actually gets rendered.
    vocal_measure = pipeline.measure_vocal(separation["path"], grid_source=lead_src)
    bed_beats, bed_downbeats, bed_clock = pipeline.measure_bed_grid(bed_src)
    # The bed's measurements live in the library catalogue (analysis/file/curation), not in the
    # core mix store; cfg.db_path points at the latter and has no such tables.
    from djset.library.paths import paths as library_paths

    facts = pipeline.bed_facts(
        library_paths().catalog,
        artist=bed_artist,
        track=bed_track,
        bpm=bed_clock.bpm,
        beats=bed_beats,
        lead_camelot=vocal_measure.camelot,
    )
    # A metrical-level check, not a taste check. On "My Yoke Is Heavy" the tracker locked to one
    # beat in five and returned 10.83 BPM: five seconds per beat is not a tempo anyone performs at,
    # and a bar at that rate would be 22 s long. Rendering it would produce a file whose structure
    # came from a tracker error, so it is refused with the number rather than rendered.
    if not 40.0 <= vocal_measure.bpm <= 200.0:
        raise UsageError(
            f"{lead_track}: the beat tracker fitted {vocal_measure.bpm:.2f} BPM "
            f"({vocal_measure.n_beats} beats, {vocal_measure.residual_ms:.0f} ms residual), which "
            f"is not a plausible beat level. This is a tracker error on a loose performance, not "
            f"a tempo; the pairing is refused rather than rendered against a wrong bar length."
        )

    ratio = pipeline.choose_bed_ratio(
        vocal_measure.bpm, bed_clock.bpm, max_stretch=args.max_stretch / 100.0
    )
    if not ratio["within_limit"]:
        raise UsageError(
            f"{label(lead_track, bed_track)}: the bed has to stretch "
            f"{ratio['stretch_pct']:+.2f} % to sit at his tempo (best relationship "
            f"{ratio['ratio_label']}, limit {ratio['max_stretch_pct']:.1f} %). Stretching further "
            f"smears the bed's transients; pick a bed nearer his {vocal_measure.bpm:.1f} BPM, or "
            f"raise --max-stretch deliberately."
        )

    lead_layer = Layer(
        label=lead_track,
        path=separation["path"],
        role="vocal",
        beats=vocal_measure.beats,
        downbeats=vocal_measure.downbeats,
        bpm_hint=vocal_measure.bpm,
        key=vocal_measure.camelot,
    )
    bed_layer = Layer(
        label=bed_track,
        path=str(bed_src),
        role="instrumental",
        beats=bed_beats,
        downbeats=bed_downbeats,
        bpm_hint=bed_clock.bpm,
        key=facts.camelot,
    )

    plan_path = Path(args.plan) if args.plan else Path(args.out).with_suffix(".json")
    chroma = pipeline.chroma_relation(separation["path"], bed_src)
    measurements = {
        "lead_source": str(lead_src),
        "bed_source": str(bed_src),
        "separation": separation,
        "vocal": vocal_measure.as_dict(),
        "bed": facts.as_dict(),
        "tempo_relation": ratio,
        "key_second_opinion": chroma,
        "phasing": {
            # Drift is his, or it is nothing. The stem has to yield a lattice before a drift
            # figure can mean anything, and on this material it usually does not -- so this is
            # null and `phasing_render` is false because there is no measurement, not because
            # the measurement came back small.
            "drift_ms_at_excerpt_end": (
                None
                if not vocal_measure.vocal_trusted or vocal_measure.vocal_drift_ms_end is None
                else round(vocal_measure.vocal_drift_ms_end, 1)
            ),
            "drift_measurable": bool(
                vocal_measure.vocal_trusted and vocal_measure.vocal_drift_ms_end is not None
            ),
            "phasing_render": bool(
                vocal_measure.vocal_trusted
                and vocal_measure.vocal_drift_ms_end is not None
                and abs(vocal_measure.vocal_drift_ms_end) > 50.0
            ),
            "lead_grid_trusted": vocal_measure.vocal_trusted,
            "band_grid_residual_ms": round(vocal_measure.excerpt_residual_ms, 2),
            "note": (
                "his voice is rendered at natural speed (the lead's stretch ratio is 1.0 by "
                "construction), so nothing corrects his timing. Drift would be measured on the "
                "separated stem and flagged past 50 ms against the bed's lattice; where the "
                "stem yields no lattice of its own the figure is null, because a drift measured "
                "on the band would be the band's timing wearing his name."
            ),
        },
        "gate": {
            "stretch_within_limit": ratio["within_limit"],
            "band_grid_trusted": vocal_measure.trusted,
            "lead_grid_trusted": vocal_measure.vocal_trusted,
            # True means the top layer is the lead's own mix, not an isolated voice. A reader
            # who skips the words in `separation` still cannot mistake what was rendered.
            "lead_in_full": bool(args.lead_in_full),
            "low_articulation": vocal_measure.articulation is not None
            and vocal_measure.articulation < 0.479,
            "bed_pulse_ok": facts.pulse is None or facts.pulse >= 0.35,
            # The bleed gate's own record. Present only when a stem was judged: a null here means
            # nothing was measured, not that the stem passed.
            "bed_bleed": bed_verdict.as_dict() if bed_verdict is not None else None,
        },
    }

    try:
        plan = pipeline.render_pairing(
            name=label(lead_track, bed_track),
            lead=lead_layer,
            bed=bed_layer,
            out_path=args.out,
            measurements=measurements,
            seconds=args.seconds,
            master_bpm=vocal_measure.bpm,
            bed_ratio=tuple(ratio["ratio"]),  # type: ignore[arg-type]
            bed_under_lead_db=args.bed_under,
            bed_duck_db=args.duck,
        )
    except ValueError as exc:
        raise UsageError(str(exc)) from exc

    written = pipeline.write_measurements(plan, plan_path)
    human = [
        f"rendered {filename(lead_track, bed_track)}",
        f"  cut on: {lead_track} -- the band's grid: {vocal_measure.bpm:.2f} BPM, "
        f"{vocal_measure.excerpt_residual_ms:.1f} ms residual "
        f"({vocal_measure.drift_cents:+.1f} cents first half to second)",
        f"  lead:  {_lead_layer_line(vocal_measure, args)}",
        # Printed on a pass as well as an acceptance: a gate nobody sees running is a gate nobody
        # trusts, and the number is how the threshold earns its keep over time.
        *([f"  bleed: {bed_verdict.line()}"] if bed_verdict is not None else []),
        f"  bed:  {bed_track} -- {bed_clock.bpm:.2f} BPM, stretched "
        f"{ratio['stretch_pct']:+.2f} % at {ratio['ratio_label']}",
        f"  key:  {vocal_measure.camelot or '?'} vs {facts.camelot or '?'} "
        f"(wheel distance {facts.relation.get('wheel_distance')})",
        f"  articulation: {vocal_measure.articulation} (floor 0.479) -- "
        + (
            "below the floor: the bed is ducked under him"
            if (vocal_measure.articulation or 1.0) < 0.479
            else "clears the floor: his articulation survives the bed's percussion"
        ),
        f"  out: {plan['path']} -- {plan.get('lufs')} LUFS, {plan.get('true_peak_db')} dBTP",
        f"  plan: {written}",
    ]
    return 0, _SCHEMA_VERSION, plan, [], [], human


def pipeline_slug(text: str) -> str:
    """A stem's cache name: the same slug the filename uses, so a stem and a render agree."""
    from djset.mashup.naming import slug_part

    return slug_part(text)


def _cmd_lastfm_sync(args: argparse.Namespace, *, progress: bool = True):
    """Fetch what is new. Progress goes to stderr so --json stays parseable."""
    from djset.lastfm.commands import sync as lastfm_sync

    def on_page(label: str, page: int, total: int, got: int) -> None:
        if progress:
            sys.stderr.write(f"\r  {label}: page {page}/{total} (+{got})")
            sys.stderr.flush()
            if page == total:
                sys.stderr.write("\n")

    report = lastfm_sync(
        user=args.user,
        full=bool(args.full),
        pacing=args.pacing,
        max_pages=args.max_pages,
        on_page=on_page,
    )
    s = report["scrobbles"]
    human = [
        f"lastfm sync via {report['transport']} as {report['user']}"
        + (" (full re-read)" if report["full"] else "")
        + (f" from {report['from']}" if report["from"] else " (everything)"),
        f"  requests   {report['requests']}",
        f"  scrobbles  fetched {report['recent']['fetched']}, added "
        f"{report['recent']['added']}, already stored {report['recent']['duplicates']}",
        f"  loved      {report['loved']['count']} (rewritten)",
        f"  store      {s['count']} plays"
        + (f", {s['earliest']} .. {s['latest']}" if s["dated"] else ""),
        *([f"  undated    {s['undated']} plays carry a counter, not a date (old bulk import)"]
          if s["undated"] else []),
        "  history    " + (
            "complete" if report["complete"]
            else "INCOMPLETE (capped run — the next sync re-reads from the start)"
        ),
        f"  files      {report['storage']['scrobbles']}",
        f"             {report['storage']['loved']}",
    ]
    if args.max_pages:
        human.append(
            f"  NOTE: --max-pages {args.max_pages} is a smoke test, not a sync. The store is "
            f"marked incomplete, so the next `djset lastfm sync` re-reads from the start."
        )
    return 0, _SCHEMA_VERSION, report, [], [], human


def _cmd_lastfm_status(args: argparse.Namespace):
    from djset.lastfm.commands import status as lastfm_status

    report = lastfm_status()
    s = report["scrobbles"]
    human = [
        f"lastfm: {s['count']} scrobbles, {report['loved']['count']} loved tracks",
        f"  range      {s['earliest'] or '—'} .. {s['latest'] or '—'}"
        + (f"  ({s['undated']} plays undated)" if s["undated"] else ""),
        f"  user       {report['user'] or '(not configured)'}",
        f"  transport  {report['transport']} (keyless community proxy)",
        f"  loved sync {report['loved']['synced_at'] or '—'}",
        f"  history    {'complete' if report['complete'] else 'INCOMPLETE'}",
        f"  files      {report['storage']['scrobbles']}",
        f"             {report['storage']['loved']}",
        f"             {report['storage']['config']}",
    ]
    return 0, _SCHEMA_VERSION, report, [], [], human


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


def _cmd_proofs_list(args: argparse.Namespace):
    """What a kept proof run is costing right now, newest first."""
    from djset import proofs

    root = proofs.proof_root()
    runs = proofs.list_runs(root)
    total = sum(size for _, size, _ in runs)
    data = {
        "root": str(root),
        "count": len(runs),
        "bytes": total,
        "runs": [
            {"path": str(path), "bytes": size, "age_hours": round(age, 2)}
            for path, size, age in runs
        ],
    }
    human = [f"proof runs under {root}: {len(runs)}, {proofs.human_bytes(total)}"]
    if not runs:
        human.append("  none — every bench run cleaned up after itself")
    for row in data["runs"]:
        human.append(
            f"  {proofs.human_bytes(row['bytes']):>10s}  {row['age_hours']:7.1f}h  {row['path']}"
        )
    return 0, _SCHEMA_VERSION, data, [], [], human


def _cmd_proofs_purge(args: argparse.Namespace):
    """Delete kept proof runs — never a path that resolves outside the root."""
    from djset import proofs

    result = proofs.purge_runs(
        older_than_hours=args.older_than_hours, dry_run=args.dry_run
    )
    verb = "would remove" if result["dry_run"] else "removed"
    human = [
        f"proofs under {result['root']}: {verb} {len(result['removed'])}, "
        f"skipped {len(result['skipped'])}, "
        f"{proofs.human_bytes(result['bytes'])}{' (dry run)' if result['dry_run'] else ''}"
    ]
    for path in result["removed"]:
        human.append(f"  {verb}: {path}")
    for row in result["skipped"]:
        human.append(f"  skipped: {row['path']} ({row['reason']})")
    return 0, _SCHEMA_VERSION, result, [], [], human


def _resolve_track(candidates: list, token: str | None):
    """Match a --first/--last token against a recording id prefix or a title substring."""
    if not token:
        return None
    needle = token.strip().lower()
    exact = [c for c in candidates if c.recording_id.lower().startswith(needle)]
    if len(exact) == 1:
        return exact[0]
    titled = [c for c in candidates if needle in (c.title or "").lower()]
    if len(titled) == 1:
        return titled[0]
    if not titled and not exact:
        raise UsageError(f"no track matches {token!r}")
    names = ", ".join(sorted(c.title for c in (titled or exact))[:6])
    raise UsageError(f"{token!r} matches more than one track: {names}")


def _sequence_set(args: argparse.Namespace, cfg: Config):
    """Run the sequencer against the library. Shared by `sequence` and `mix build`."""
    from djset.mix.project import candidates_from_library
    from djset.mix.sequence import sequence as run_sequence

    conn, schema_version = _open_existing_db(cfg)
    try:
        candidates = candidates_from_library(conn)
        if len(candidates) < 2:
            raise UsageError(
                f"need at least two analysed tracks to sequence, found {len(candidates)}. "
                "Run `djset scan` and `djset analyze --all` first."
            )
        first = _resolve_track(candidates, args.first)
        last = _resolve_track(candidates, args.last)
        result = run_sequence(
            candidates,
            mode=args.mode,
            key_weight=args.key_weight,
            bpm_weight=args.bpm_weight,
            energy_weight=args.energy_weight,
            direction=args.direction,
            first=first.recording_id if first else None,
            last=last.recording_id if last else None,
            length=args.length,
            max_bpm_jump_cents=args.max_bpm_jump,
            seed=args.seed,
            allow_tempo_jump=getattr(args, "allow_tempo_jump", False),
        )
        return conn, schema_version, result
    except Exception:
        conn.close()
        raise


def _cmd_sequence(args: argparse.Namespace, cfg: Config):
    from djset.mix.project import build_transitions, plan_placements, save_plan

    conn, schema_version, result = _sequence_set(args, cfg)
    try:
        grids = _grids_for(conn, result["order"])
        placements, tempo, moves = plan_placements(
            result["order"],
            grids,
            transition_bars=args.transition_bars,
            target_bpm=args.target_bpm,
        )
        transitions = build_transitions(
            result["order"], placements, args.transition_bars, keylock="repitch"
        )
        name = args.name or "set"
        ids = save_plan(conn, name, result["order"], placements, tempo, transitions)
        data = {
            "set_id": ids["set_id"],
            "project_id": ids["project_id"],
            "name": name,
            "mode": result["mode"],
            "direction": result["direction"],
            "weights": result["weights"],
            "score": result["score"],
            "greedy_score": result["greedy_score"],
            "bpm_range": result["bpm_range"],
            "total_beats": round(tempo.total_beats, 2),
            "duration_s": round(tempo.total_seconds, 2),
            "tempo_moves_pct": [round(m, 2) for m in moves],
            "order": [
                {
                    "position": i,
                    "recording_id": c.recording_id,
                    "title": c.title,
                    "bpm": c.bpm,
                    "camelot": c.camelot,
                    "energy": round(c.energy, 3),
                    "start_s": round(tempo.seconds_at(p.start_beat), 2),
                }
                for i, (c, p) in enumerate(zip(result["order"], placements))
            ],
            "pairs": result["pairs"],
            "excluded": result.get("excluded", []),
            "transitions": [
                {"from_index": t.from_index, "to_index": t.to_index,
                 "kind": t.kind, "bars": t.duration_bars, "harmonic": t.harmonic,
                 "tempo_from": t.tempo_from, "tempo_to": t.tempo_to}
                for t in transitions
            ],
        }
        human = _timeline_lines(result["order"], placements, transitions, tempo, name)
        human += _exclusion_lines(result.get("excluded", []))
        return 0, schema_version, data, [], [], human
    finally:
        conn.close()


def _grids_for(conn, order: list) -> dict:
    from djset.mix.timeline import BeatGrid
    from djset.store import queries

    grids = {}
    for cand in order:
        attrs = queries.get_attributes(conn, cand.recording_id)
        grid_attr = attrs["beat_grid"].value if "beat_grid" in attrs else None
        grids[cand.recording_id] = BeatGrid.from_attribute(grid_attr, cand.bpm, cand.duration_s)
    return grids


def _timeline_lines(order, placements, transitions, tempo, name: str) -> list[str]:
    lines = [f"{name}: {len(order)} tracks, {tempo.total_seconds / 60:.1f} min, {tempo.total_beats:.0f} beats"]
    tr_by_from = {t.from_index: t for t in transitions}
    for i, (c, p) in enumerate(zip(order, placements)):
        lines.append(
            f"  {_mmss(tempo.seconds_at(p.start_beat))}  {c.title[:26]:<26} "
            f"{c.bpm:6.2f}  {c.camelot or '--':>3}  e={c.energy:0.2f}"
        )
        tr = tr_by_from.get(i)
        if tr:
            lines.append(
                f"  {_mmss(tempo.seconds_at(placements[i + 1].start_beat))}  "
                f"  \u2514 {tr.duration_bars:g} bars {tr.kind} {tr.curve}@ {tr.tempo_from:.1f}->{tr.tempo_to:.1f} "
                f"{tr.harmonic.get('label', '')}"
            )
    return lines


def _exclusion_lines(excluded: list[dict]) -> list[str]:
    """Say what was left out. A set that silently drops tracks is a set you cannot trust."""
    if not excluded:
        return []
    lines = [f"  excluded {len(excluded)} track(s) that no transition could reach:"]
    for item in excluded:
        nearest = item.get("nearest")
        tail = (
            f" (nearest {nearest['title']} at {nearest['gap_cents']:+.0f} cents)"
            if nearest
            else ""
        )
        lines.append(f"    {item['title'][:28]:<28} {item['bpm'] or 0:6.1f}  {item['reason']}{tail}")
    return lines


def _mmss(seconds: float) -> str:
    m, s = divmod(max(0.0, seconds), 60)
    return f"{int(m):02d}:{s:04.1f}"


def _cmd_mix_export(args: argparse.Namespace, cfg: Config):
    from djset.mix.export import export_plan

    formats = [f.strip() for f in args.formats.split(",") if f.strip()]
    unknown = [f for f in formats if f not in FORMATS]
    if unknown:
        raise UsageError(f"unknown format(s) {unknown}; choose from {', '.join(FORMATS)}")

    conn, schema_version = _open_existing_db(cfg)
    try:
        try:
            result = export_plan(conn, args.project_id, Path(args.out), formats, title=args.title)
        except KeyError:
            raise TrackNotFound(f"no mix project with id {args.project_id!r}") from None

        lines = [
            f"exported {result['master']['track_count']} tracks "
            f"({_mmss(result['master']['duration_s'])}) to {args.out}"
        ]
        for f in result["files"]:
            lines.append(
                f"  {Path(f['path']).name:<24} {f['format']:<5} {f['subtype']:<7} "
                f"{f['sample_rate'] / 1000:.1f} kHz  {f['size_bytes'] / 1e6:6.2f} MB"
                + ("  +dither" if f.get("dither") else "")
            )
        lines.append(f"  cue sheet: {Path(result['cuesheet']).name}")
        lines.append(f"  chapters : {Path(result['chapters']).name}")
        return 0, schema_version, result, [], [], lines
    finally:
        conn.close()


def _cmd_mix_build(args: argparse.Namespace, cfg: Config):
    from djset.mix.project import (
        build_transitions,
        plan_placements,
        save_plan,
    )
    from djset.mix.render import record_render, render

    conn, schema_version, result = _sequence_set(args, cfg)
    try:
        grids = _grids_for(conn, result["order"])
        placements, tempo, moves = plan_placements(
            result["order"],
            grids,
            transition_bars=args.transition_bars,
            target_bpm=args.target_bpm,
        )
        transitions = build_transitions(
            result["order"], placements, args.transition_bars, keylock=args.keylock
        )
        name = args.name or Path(args.out).stem
        ids = save_plan(
            conn,
            name,
            result["order"],
            placements,
            tempo,
            transitions,
            keylock=args.keylock,
            sample_rate=args.sample_rate,
            target_lufs=args.target_lufs,
        )
        end_beat = None
        if args.preview_bars:
            end_beat = min(tempo.total_beats, args.preview_bars * 4.0)
        rendered = render(
            conn,
            ids["project_id"],
            args.out,
            keylock=args.keylock,
            sample_rate=args.sample_rate,
            target_lufs=args.target_lufs,
            ceiling_db=args.ceiling_db,
            end_beat=end_beat,
        )
        render_id = record_render(conn, ids["project_id"], rendered)

        data = {
            "project_id": ids["project_id"],
            "set_id": ids["set_id"],
            "render_id": render_id,
            "name": name,
            "mode": result["mode"],
            "score": result["score"],
            "tempo_moves_pct": [round(m, 2) for m in moves],
            "render": rendered.as_dict(),
            "transitions": [
                {
                    "from_index": t.from_index,
                    "to_index": t.to_index,
                    "kind": t.kind,
                    "curve": t.curve,
                    "strength": t.strength,
                    "bars": t.duration_bars,
                    "tempo_from": t.tempo_from,
                    "tempo_to": t.tempo_to,
                    "harmonic": t.harmonic,
                    "bass_swap_at": t.bass_swap_at,
                    "bass_gap_beats": t.bass_gap_beats,
                }
                for t in transitions
            ],
            "order": [
                {
                    "position": i,
                    "title": c.title,
                    "recording_id": c.recording_id,
                    "bpm": c.bpm,
                    "camelot": c.camelot,
                    "start_s": round(tempo.seconds_at(p.start_beat), 2),
                }
                for i, (c, p) in enumerate(zip(result["order"], placements))
            ],
        }
        human = _timeline_lines(result["order"], placements, transitions, tempo, name)
        r = rendered
        human += [
            f"  render  {r.path}",
            f"          {r.duration_s:.2f}s @ {r.sample_rate} Hz, {r.channels}ch, keylock={r.keylock}",
            # Mastering numbers, not a hobby meter: true peak is measured on a 4x oversampled
            # signal and LUFS is BS.1770-4 gated integration, not RMS wearing a new name.
            f"          peak {r.peak_db:.2f} dBFS, true peak {r.true_peak_db:.2f} dBTP, "
            f"rms {r.rms_db:.2f} dBFS"
            + (f", {r.lufs:.1f} LUFS" if r.lufs is not None else ", LUFS unavailable")
            + f", limiter {r.gain_reduction_db:.1f} dB, clipped samples {r.clipped_samples}",
            f"          silence gaps: {len(r.silence_gaps)}"
            + ("" if not r.silence_gaps else f" -> {r.silence_gaps[:3]}"),
        ]
        for sec in r.sections:
            human.append(
                f"          {_mmss(sec['start_s'])} {sec['kind']:<10} {sec['title'][:30]:<30} "
                f"rms {(format(sec['rms_db'], '.1f') if sec['rms_db'] is not None else '  --'):>6} "
                f"peak {sec['peak_db'] if sec['peak_db'] is None else format(sec['peak_db'], '.1f'):>6}"
            )
        return 0, schema_version, data, [], [], human
    finally:
        conn.close()


def _cmd_mix_show(args: argparse.Namespace, cfg: Config):
    from djset.mix.project import load_plan

    conn, schema_version = _open_existing_db(cfg)
    try:
        data = load_plan(conn, args.project_id)
        project = data["project"]
        human = [
            f"{project['name']}  project={project['project_id']}",
            f"  master {project.get('master_tempo') or 0:.2f} BPM, keylock={project.get('keylock')}, "
            f"{len(data['order'])} tracks",
        ]
        for i, item in enumerate(data["order"]):
            human.append(
                f"  {i}: {item.get('title', item['recording_id'][:8])[:28]:<28} "
                f"{item.get('bpm') or 0:6.2f} {item.get('camelot') or '--':>3}"
            )
        for tr in data["transitions"]:
            human.append(f"  transition {tr.from_index}->{tr.to_index}: {tr.describe()}")
        payload = {
            "project": project,
            "order": data["order"],
            "transitions": [
                {"from_index": t.from_index, "to_index": t.to_index, "kind": t.kind,
                 "params": t.to_params()}
                for t in data["transitions"]
            ],
        }
        return 0, schema_version, payload, [], [], human
    finally:
        conn.close()


def _cmd_taste(args: argparse.Namespace, cfg: Config):
    """Record a verdict, or report on what the verdicts so far can and cannot support."""
    from djset.core.labels import pair_label
    from djset.taste import ledger
    from djset.taste import report as taste_report

    if args.command_name == "taste closed":
        closed = ledger.closed_directions()
        human = [f"{len(closed)} closed direction(s) in {ledger.default_path()}"]
        for e in closed:
            evidence = e.meta.get("evidence") or e.meta.get("why") or ""
            human.append(f"  {e.lead or '-'}  closed {e.at[:10]}  {e.why}")
            if evidence:
                human.append(f"    evidence: {evidence}")
        if not closed:
            human.append("  nothing is closed — but check `taste report` before trusting a metric")
        payload = {
            "n_closed": len(closed),
            "closed": [{"lead": e.lead, "at": e.at, "why": e.why, "meta": e.meta} for e in closed],
        }
        return 0, _SCHEMA_VERSION, payload, [], [], human

    if args.command_name == "taste close":
        evidence = {}
        for item in getattr(args, "evidence", []) or []:
            key, _, value = item.partition("=")
            if not key or not _:
                raise SystemExit(f"--evidence wants KEY=VALUE, got {item!r}")
            evidence[key.strip()] = value.strip()
        event = ledger.close_direction(direction=args.direction, why=args.why, evidence=evidence)
        return 0, _SCHEMA_VERSION, {"closed": event.lead, "at": event.at, "why": event.why,
                                    "evidence": evidence}, [], [], [
            f"closed: {event.lead}", f"  why: {event.why}"] + [
            f"  {k}: {v}" for k, v in evidence.items()]

    if args.command_name != "taste report":
        kind = args.command_name.split()[1]
        event = ledger.append(
            kind=kind,
            lead=args.lead,
            bed=args.bed,
            why=getattr(args, "why", ""),
            render=getattr(args, "render", ""),
        )
        human = [f"recorded {event.kind}: {pair_label(event.lead, event.bed)}"]
        if event.why:
            human.append(f'  his words: "{event.why}"')
        human.append(f"  ledger: {ledger.default_path()}")
        return 0, _SCHEMA_VERSION, event.to_json(), [], [], human

    conn, schema_version = _open_existing_db(cfg)
    try:
        state = ledger.replay()
        rep = taste_report.build(conn, state, implicit_before=args.implicit_before)
        text = taste_report.render(rep, verbose=args.verbose)
        validation = rep.validation
        payload = {
            "n_keep": len(state.keeps()),
            "n_reject": len(state.rejects()),
            "n_shown_unjudged": len(state.shown_unjudged()),
            "note": rep.note,
            "power_floor": validation.floor if validation else None,
            "underpowered": validation.underpowered if validation else None,
            "features": [
                {
                    "name": r.name, "auc": round(r.auc, 4), "p_raw": r.p_raw,
                    "p_adjusted": r.p_adjusted, "direction": r.direction,
                    "significant": r.significant,
                }
                for r in (validation.results if validation else [])
            ],
            "keepers": [
                {"lead": a, "bed": b, "why": state.rows[(a, b)]["why"]}
                for a, b in state.keeps()
            ],
        }
        return 0, schema_version, payload, [], [], text.splitlines()
    finally:
        conn.close()


# --------------------------------------------------------------------------------------------
# library: the collection (personal data lives outside the repo, under DJSET_LIBRARY_HOME)
# --------------------------------------------------------------------------------------------


def _library_paths(args: argparse.Namespace):
    from djset.library.paths import paths as lib_paths

    home = getattr(args, "home", None)
    return lib_paths(home) if home else lib_paths()


def _library_open(args: argparse.Namespace):
    from djset.library import catalog

    lib = _library_paths(args)
    return catalog.open_catalog(lib), lib


def _library_http(conn, *, offline: bool):
    """A polite client over the catalog's own cache table, or None when the run is offline."""
    if offline:
        return None
    from djset.library.net import PoliteHTTP

    return PoliteHTTP(conn)


def _gib(n: int | float) -> str:
    return f"{n / (1024 ** 3):.2f} GiB"


def _cmd_library_scan(args: argparse.Namespace):
    from djset.library import scan as libscan

    conn, lib = _library_open(args)
    try:
        report = libscan.scan(conn, args.root, jobs=args.jobs, recheck=bool(args.recheck))
    finally:
        conn.close()
    data = report.as_dict()
    human = [
        f"scanned {report.root}",
        f"  added      {report.added}",
        f"  updated    {report.updated}",
        f"  unchanged  {report.unchanged}",
        f"  not audio  {report.non_audio}",
        f"  unreadable {report.unreadable}",
        f"  decode bad {report.decode_failed}",
        f"  hashed     {_gib(report.bytes_hashed)}",
        f"  catalog    {lib.home / 'catalog.db'}",
    ]
    if report.decode_failed:
        human.append(
            f"  NOTE: {report.decode_failed} file(s) have a valid header but do not decode "
            f"cleanly. They are indexed and flagged; `djset library status` counts them."
        )
    return 0, _SCHEMA_VERSION, data, report.warnings, report.errors, human


def _cmd_library_identify(args: argparse.Namespace):
    from djset.library import identify as libidentify

    conn, lib = _library_open(args)
    try:
        http = _library_http(conn, offline=bool(args.offline))
        report = libidentify.identify(
            conn,
            http=http,
            limit=args.limit,
            recheck=bool(args.recheck),
            recheck_all=bool(args.recheck_all),
            fingerprint=str(args.fingerprint),
            use_acoustid=not args.no_acoustid,
            use_musicbrainz=not args.no_musicbrainz,
        )
    finally:
        conn.close()
    data = report.as_dict()
    human = [
        f"identified: {report.resolved} resolved, {report.ambiguous} ambiguous, "
        f"{report.quarantined} quarantined, {report.unidentified} with nothing to go on",
        f"  fingerprinted {report.fingerprinted} new print(s)"
        + (" (fpcalc not installed)" if report.no_fingerprint_tool else ""),
        f"  requests      {report.requests} (+{report.cache_hits} from cache)",
    ]
    if report.tags_resolved:
        human.append(
            f"  tags         {report.tags_resolved:,} resolved from the file's own tags, no request"
        )
    if report.acoustid_miss:
        human.append(
            f"  no match     {report.acoustid_miss:,} fingerprinted with no AcoustID match "
            "(a fact about the index, not a verdict on the file — `--recheck` revisits these)"
        )
    if report.no_acoustid_key:
        human.append(
            "  NOTE: no application key (DJSET_ACOUSTID_KEY), so fingerprints were stored but "
            "not looked up. Register an application at acoustid.org/new-application — a user key "
            "in client= is rejected, which is what error 4 meant."
        )
    if report.no_acoustid_user:
        human.append(
            "  NOTE: no user key (DJSET_ACOUSTID_USER). Lookups work today; AcoustID requires "
            "the user parameter on lookups from 2027-01-01, so this run has a date on it. "
            "Store it with: djset library credentials set acoustid user"
        )
    if report.acoustid_user_required:
        human.append(
            f"  NOTE: AcoustID refused {report.acoustid_user_required} lookup(s) with code 21 "
            "(user_key_required). Fingerprint matching was skipped; tags and MusicBrainz carried "
            "the run. Set the user key and re-run with --recheck."
        )
    for item in report.quarantine[:10]:
        human.append(f"  ? {Path(item['path']).name}: {item['reason']}")
    if len(report.quarantine) > 10:
        human.append(f"  ? ... {len(report.quarantine) - 10} more in the quarantine list (--json)")
    return 0, _SCHEMA_VERSION, data, [], [], human


def _cmd_library_enrich(args: argparse.Namespace):
    from djset.library import enrich as libenrich

    sources = [part.strip() for part in str(args.sources).split(",") if part.strip()]
    conn, lib = _library_open(args)
    try:
        http = _library_http(conn, offline=bool(args.offline))
        report = libenrich.enrich(
            conn, http=http, sources=sources, limit=args.limit, force=bool(args.force)
        )
    finally:
        conn.close()
    data = report.as_dict()
    human = [
        f"enriched {report.files} file(s): {report.claims} new claim(s)",
        *[f"  {name:<12} answered for {count}" for name, count in sorted(report.per_source.items())],
        *[f"  {name:<12} disabled: {why}" for name, why in sorted(report.disabled.items())],
        f"  requests     {report.requests} (+{report.cache_hits} from cache)",
    ]
    for error in report.errors[:5]:
        human.append(f"  ! {error['source']}: {error['message']}")
    return 0, _SCHEMA_VERSION, data, [], [], human


def _cmd_library_analyze(args: argparse.Namespace):
    from djset.library import analyze as libanalyze

    analyzers = tuple(part.strip() for part in str(args.analyzers).split(",") if part.strip())
    conn, lib = _library_open(args)
    try:
        report = libanalyze.analyze(
            conn, limit=args.limit, force=bool(args.force), analyzers=analyzers
        )
    finally:
        conn.close()
    data = report.as_dict()
    per_file = report.seconds / report.analyzed if report.analyzed else 0.0
    human = [
        f"analyzed {report.analyzed} track(s) in {report.seconds:.1f}s "
        f"({per_file:.2f}s each), {report.failed} with a partial failure",
        *[f"  {name:<16} {count}" for name, count in sorted(report.fields.items())],
    ]
    for error in report.errors[:5]:
        human.append(f"  ! {Path(error['path']).name}: {error['message']}")
    return 0, _SCHEMA_VERSION, data, [], [], human


def _cmd_library_dedupe(args: argparse.Namespace):
    from djset.library import dedupe as libdedupe

    conn, lib = _library_open(args)
    try:
        report = libdedupe.dedupe(
            conn, lib, apply=bool(args.apply), limit_groups=args.limit_groups
        )
    finally:
        conn.close()
    data = report.as_dict()
    human = [
        f"{report.exact_groups} identical-bytes group(s), "
        f"{report.same_recording_groups} same-recording group(s), "
        f"{report.near_groups} near-miss recording(s)",
        f"  redundant {report.redundant_files} file(s), {_gib(report.redundant_bytes)}",
    ]
    for group in report.groups[:12]:
        human.append(f"  keep {group.as_dict()['keep']}")
        for drop in group.as_dict()["drop"]:
            human.append(f"   drop {drop}")
    if len(report.groups) > 12:
        human.append(f"  ... {len(report.groups) - 12} more group(s) (--json)")
    if args.apply:
        human.append(f"  moved {report.applied} file(s) to {report.trash}")
        human.append(f"  plan {report.plan_id}: reversible with mv, nothing was deleted")
    else:
        human.append("  dry run: nothing moved. Re-run with --apply to move the losing copies.")
    if report.near:
        human.append(
            f"  NOTE: {len(report.near)} recording(s) exist in more than one version "
            f"(remaster or edit). They are listed, never merged."
        )
    return 0, _SCHEMA_VERSION, data, [], [{"message": e} for e in report.errors], human


def _cmd_library_place(args: argparse.Namespace):
    from djset.library import place as libplace
    from djset.library import sidecar as libsidecar

    mode = "move" if args.move else ("copy" if args.copy or args.write_tags else "link")
    conn, lib = _library_open(args)
    try:
        report = libplace.place(
            conn,
            args.dest,
            paths=lib,
            apply=bool(args.apply),
            mode=mode,
            write_tags=bool(args.write_tags),
            include_unidentified=bool(args.include_unidentified),
            limit=args.limit,
            rekordbox=args.rekordbox,
        )
        if args.apply:
            libsidecar.write_many(
                conn, lib, file_ids=[op.file_id for op in report.ops], limit=None
            )
    finally:
        conn.close()
    data = report.as_dict()
    human = [
        f"place plan → {report.dest} (mode: {report.mode})",
        f"  tracks     {report.planned}",
        f"  skipped    {report.skipped_unidentified} (no title/artist — "
        f"`--include-unidentified` files them under Unknown)",
        f"  collisions {report.collisions} (suffixed, never overwritten)",
        f"  plan       {report.plan_digest[:16] if report.plan_digest else '—'}",
    ]
    if report.applied:
        human += [
            f"  linked     {report.linked} (hardlinks: no extra bytes)",
            f"  copied     {report.copied} ({_gib(report.copied_bytes)})",
            f"  moved      {report.moved}",
            f"  retagged   {report.retagged}",
            f"  crates     {sum(1 for c in report.crates if '/' in c)} playlist(s) "
            f"in {Path(report.dest) / '_crates'}",
        ]
        if report.crates:
            human.append("  " + ", ".join(
                f"{name} {count}" for name, count in sorted(report.crates.items())[:8]
            ))
        for op in report.ops[:5]:
            human.append(f"  + {Path(op.target).relative_to(Path(report.dest))}")
    else:
        for op in report.ops[:10]:
            human.append(f"  + {Path(op.target).relative_to(Path(report.dest))}")
        if report.planned > 10:
            human.append(f"  ... {report.planned - 10} more (--json)")
        human.append("  dry run: nothing written. Re-run with --apply to execute this plan.")
    for error in report.errors[:5]:
        human.append(f"  ! {error}")
    return 0, _SCHEMA_VERSION, data, [], [], human


def _cmd_library_export(args: argparse.Namespace):
    from djset.library import place as libplace
    from djset.library import rekordbox as librb

    conn, lib = _library_open(args)
    try:
        built = libplace.build_ops(conn, Path(args.root).expanduser(), limit=args.limit)
        crates: dict[str, list[int]] = {}
        for index, op in enumerate(built.ops):
            for crate in libplace._crate_name(op):
                crates.setdefault(crate, []).append(index)
        written = librb.write_xml(built.ops, Path(args.rekordbox).expanduser(), crates=crates)
    finally:
        conn.close()
    human = [
        f"wrote {written}",
        f"  tracks    {len(built.ops)}",
        f"  playlists {len(crates)}",
        "  import: Rekordbox → Preferences → Advanced → rekordbox xml, then drag the tree in",
    ]
    return 0, _SCHEMA_VERSION, {"path": str(written), "tracks": len(built.ops),
                                "playlists": {k: len(v) for k, v in crates.items()}}, [], [], human


def _cmd_library_sidecar(args: argparse.Namespace):
    from djset.library import sidecar as libsidecar

    conn, lib = _library_open(args)
    try:
        written = libsidecar.write_many(conn, lib, limit=args.limit)
    finally:
        conn.close()
    human = [f"wrote {written} sidecar(s) under {lib.sidecars}"]
    return 0, _SCHEMA_VERSION, {"written": written, "dir": str(lib.sidecars)}, [], [], human


def _cmd_library_verify(args: argparse.Namespace):
    """Reconcile every store against the filesystem, and be loud when they disagree."""
    from djset.library import verify as libverify

    lib = _library_paths(args)
    report = libverify.verify(lib, include_absent=True)
    marked: dict[str, int] = {}
    if getattr(args, "mark_missing", False):
        absent = [asset.path for asset in report.missing_assets()]
        marked = libverify.mark_missing(lib, absent)
        # Re-read rather than adjust the numbers: the report after the write is the truth.
        report = libverify.verify(lib, include_absent=True)

    human = [f"verify: {len(report.stores)} store(s), {report.rows:,} row(s)"]
    for store in report.stores:
        if not store.exists:
            human.append(f"  {store.label:<14} not present on this machine")
            continue
        if store.error:
            human.append(f"  {store.label:<14} {store.error}")
            continue
        human.append(
            f"  {store.label:<14} {store.rows:>5,} row(s)  {store.present:>5,} present  "
            f"{len(store.missing):>5,} missing  "
            f"({store.unmarked:,} unmarked, {store.sidecar_evidence:,} with sidecar)"
        )
    if report.missing:
        human.append(
            f"  missing        {report.missing:,} of {report.rows:,} row(s) name a file that is "
            f"not on disk"
        )
        if report.reacquired:
            human.append(
                f"  re-acquired    {report.reacquired:,} of those have their track back under a "
                "new path: the row stays marked (that file is still gone), the collection is whole"
            )
        if report.sidecar_evidence:
            human.append(
                f"  evidence       {report.sidecar_evidence:,} of those keep their sidecar: the "
                "provenance outlived the audio, so this is a re-fetch, not a loss"
            )
        shown = 0
        for store in report.stores:
            for asset in store.missing:
                if shown >= 10:
                    break
                name = Path(asset.path).name
                human.append(f"    - {name}" + ("" if asset.sidecar else "   (no sidecar)"))
                shown += 1
        if report.missing > shown:
            human.append(f"    … and {report.missing - shown:,} more (--json)")
    else:
        human.append("  ok             every row names a file that exists")
    if marked:
        human.append(
            "  marked         " + ", ".join(f"{k}: {v:,}" for k, v in marked.items())
            + " row(s) stamped missing (no row deleted)"
        )
    code = 0 if report.ok else 1
    return code, _SCHEMA_VERSION, report.as_dict(), [], [], human


def _cmd_library_status(args: argparse.Namespace):
    from djset.library import status as libstatus

    conn, lib = _library_open(args)
    try:
        data = libstatus(conn, lib.home)
    finally:
        conn.close()
    data["home"] = str(lib.home)
    states = data["identity"]
    human = [
        f"library: {data['files']} file(s), {_gib(data['bytes'])} under {data['home']}",
        f"  probed     {data['probed']}",
        f"  decoded    {data['decoded']} ok, {data['corrupt']} bad",
        f"  fingerprint {data['fingerprinted']}",
        f"  identity   {states.get('resolved', 0)} resolved, "
        f"{states.get('ambiguous', 0)} ambiguous, {states.get('quarantined', 0)} quarantined, "
        f"{states.get('unidentified', 0)} unidentified",
        f"  analyzed   {data['analyzed']} (bpm {data['with_bpm']}, key {data['with_key']})",
        f"  claims     {data['claims']} from "
        + (", ".join(sorted(data["source_runs"])) or "no source yet"),
        f"  plans      {data['plans']}",
    ]
    if data["missing"]:
        human.append(f"  missing    {data['missing']} (moved to trash or gone from the source)")
    return 0, _SCHEMA_VERSION, data, [], [], human



def _cmd_library_acquire(args: argparse.Namespace):
    """The shopping list: scrobbles ranked by plays, minus what the catalog already has."""
    from djset.lastfm import store as lastfm_store
    from djset.lastfm.records import Scrobble
    from djset.library import acquire as libacquire

    lib = _library_paths(args)
    lastfm_dir = Path(args.lastfm_dir).expanduser() if args.lastfm_dir else None
    scrobbles = lastfm_store.read_scrobbles(lastfm_dir)
    loved_doc = lastfm_store.read_loved(lastfm_dir)
    loved = [Scrobble.from_json(raw) for raw in loved_doc.get("tracks") or []]

    owned: set[tuple[str, str]] = set()
    if lib.catalog.exists():
        from djset.library import catalog

        conn = catalog.open_catalog(lib)
        try:
            owned = libacquire.owned_pairs(conn)
        finally:
            conn.close()

    entries = libacquire.build(scrobbles, loved, owned=owned)
    matched = sum(1 for entry in entries if entry.in_library)
    if not args.include_owned:
        entries = [entry for entry in entries if not entry.in_library]

    markdown, spreadsheet = libacquire.write(
        entries,
        lib,
        top=args.top,
        total_plays=len(scrobbles),
        dated_plays=sum(1 for play in scrobbles if play.uts >= libacquire.DATED_FLOOR),
        undated_plays=sum(1 for play in scrobbles if play.uts < libacquire.DATED_FLOOR),
        loved_total=sum(1 for entry in entries if entry.loved),
        owned_count=matched,
    )

    data = {
        "entries": len(entries),
        "plays": len(scrobbles),
        "loved": sum(1 for entry in entries if entry.loved),
        "already_in_library": matched,
        "undated_plays": sum(1 for play in scrobbles if play.uts < libacquire.DATED_FLOOR),
        "top": [
            {"artist": e.artist, "track": e.track, "plays": e.plays, "loved": e.loved}
            for e in entries[: args.top]
        ],
        "markdown": str(markdown),
        "csv": str(spreadsheet),
    }
    human = [
        f"acquisition list: {len(entries):,} pair(s) from {len(scrobbles):,} plays",
        f"  loved        {data['loved']:,}",
        f"  undated      {data['undated_plays']:,} play(s) with placeholder timestamps "
        f"(counted, never dated)",
        f"  in library   {matched:,} excluded" if matched and not args.include_owned
        else f"  in library   {matched:,}",
        f"  markdown     {markdown}",
        f"  csv          {spreadsheet}",
    ]
    if entries:
        top = entries[0]
        human.append(f"  first up     {top.artist} — {top.track} ({top.plays} plays)")
    return 0, _SCHEMA_VERSION, data, [], [], human


def _named_entry(spec: str) -> Any:
    """'Artist - Track' (or tab-separated) -> an acquisition entry with no play history."""
    from djset.library import acquire as libacquire

    text = spec.strip()
    if "\t" in text:
        artist, track = text.split("\t", 1)
    elif " - " in text:
        artist, track = text.split(" - ", 1)
    else:
        raise UsageError(f"expected 'ARTIST - TRACK', got {spec!r}")
    artist, track = artist.strip(), track.strip()
    if not artist or not track:
        raise UsageError(f"expected 'ARTIST - TRACK', got {spec!r}")
    return libacquire.Entry(
        artist=artist, track=track, plays=0, dated_plays=0, undated_plays=0,
        loved=False, first_uts=None, last_uts=None, in_library=False,
    )


def _cmd_library_clean(args: argparse.Namespace):
    from djset.library import clean as libclean

    lib = _library_paths(args)
    source = Path(args.lastfm_dir).expanduser() if args.lastfm_dir else (
        Path.home() / ".local/share/djset/lastfm"
    )
    rows = libclean.read_rows(source / "scrobbles.ndjson")
    out_dir = lib.home / "repair"
    if args.dry_run:
        canonical = libclean.build_canonical(rows)
        artists = libclean.build_artist_set(rows)
        counts: dict[str, int] = {}
        for row in rows:
            decision = libclean.classify(row, canonical, artists)
            counts[f"{decision.action}:{decision.rule}"] = (
                counts.get(f"{decision.action}:{decision.rule}", 0) + 1
            )
        report = libclean.CleanReport(rows=len(rows), by_rule=counts)
        data = {"dry_run": True, "rows": len(rows), "by_rule": counts}
        human = [f"clean: {len(rows):,} row(s), nothing written"]
        for key, n in sorted(counts.items(), key=lambda kv: -kv[1]):
            human.append(f"  {key:<32} {n:,}")
        return 0, _SCHEMA_VERSION, data, [], [], human

    report = libclean.clean(rows, out_dir, purge=True)
    markdown = libclean.report_markdown(report)
    (out_dir / "repair.md").write_text(markdown, encoding="utf-8")
    data = report.as_dict()
    human = [
        f"clean: {report.rows:,} row(s) — {report.kept:,} clean, {report.repaired:,} repaired, "
        f"{report.purged:,} purged, {report.spoken:,} spoken word, {report.flagged:,} flagged",
        f"  repaired log {report.files['repaired']}",
        f"  purge proof  {report.files.get('purge_manifest', '(dry)')}",
        f"  your eye     {report.files['flagged']}",
        f"  spoken word  {report.files['spoken']}",
    ]
    for key, n in sorted(report.by_rule.items(), key=lambda kv: -kv[1])[:12]:
        human.append(f"  {key:<32} {n:,}")
    return 0, _SCHEMA_VERSION, data, [], [], human


def _cmd_library_curate(args: argparse.Namespace):
    from djset.library import catalog
    from djset.library import curate as libcurate
    from djset.library import fetch as libfetch

    lib = _library_paths(args)
    directory = libfetch.previews_dir(lib)
    measured = []
    skipped = []
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for sidecar in sorted(directory.glob("*.json")):
        doc = json.loads(sidecar.read_text(encoding="utf-8"))
        if doc.get("state") not in ("accepted", "duplicate"):
            continue
        acquisition = doc.get("acquisition") or {}
        artist = str(acquisition.get("artist") or "").strip()
        track = str(acquisition.get("track") or "").strip()
        audio = directory / str((doc.get("file") or {}).get("name") or "")
        if not artist or not track:
            continue
        if not audio.is_file():
            skipped.append(f"{artist} — {track} (no audio: pruned)")
            continue
        try:
            measured.append(
                libcurate.measure(audio, artist=artist, track=track,
                                  tags=doc.get("tags") or (), measured_at=stamp)
            )
        except Exception as exc:  # a single unreadable file must not stop the pass
            skipped.append(f"{artist} — {track} ({type(exc).__name__})")

    conn = catalog.open_catalog(lib)
    try:
        libcurate.store(conn, measured)
        text = libcurate.report(conn, measured=len(measured), skipped=skipped)
        target = Path(args.report).expanduser() if args.report else lib.home / "curation.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        data = {
            "measured": len(measured),
            "skipped": len(skipped),
            "report": str(target),
            "counts": {column: dict(libcurate.counts(conn, column))
                       for column in ("role_grade", "texture", "stereo", "function", "era")},
        }
    finally:
        conn.close()

    human = [f"curate: {len(measured):,} track(s) measured, {len(skipped):,} skipped",
             f"  report       {target}"]
    for column, buckets in data["counts"].items():
        if buckets:
            human.append(f"  {column:<12} " + ", ".join(f"{k} {v}" for k, v in buckets.items()))
    return 0, _SCHEMA_VERSION, data, [], [], human


def _cmd_library_fetch(args: argparse.Namespace):
    """Turn the acquisition list into preview audio, and report honestly on what it could not."""
    from djset.lastfm import store as lastfm_store
    from djset.lastfm.records import Scrobble
    from djset.library import acquire as libacquire
    from djset.library import catalog, fetch as libfetch
    from djset.library.net import PoliteHTTP

    lib = _library_paths(args)

    if args.prune_previews:
        conn = catalog.open_catalog(lib)
        try:
            pruned = libfetch.prune_previews(
                lib, dry_run=bool(args.dry_run), conn=None if args.dry_run else conn
            )
        finally:
            conn.close()
        data = pruned.as_dict()
        human = [
            f"prune: {pruned.files:,} preview file(s), {pruned.bytes / 1e6:.1f} MB "
            + ("(dry run — nothing deleted)" if pruned.dry_run else "deleted")
            + f", {pruned.sidecars:,} sidecar(s) kept",
            f"  dir          {pruned.directory}",
            "  kept: every sidecar, every catalog row, every feature, the acquisition list",
        ]
        if pruned.marked:
            human.append(
                "  marked       " + ", ".join(f"{k}: {v:,}" for k, v in pruned.marked.items())
                + " row(s) stamped missing (no row deleted)"
            )
        if pruned.held:
            human.append(f"  held by      {pruned.held.get('held_by', 'another process')} "
                         f"({pruned.held.get('reason', 'no reason given')}) — this is a dry run; "
                         "a real prune would refuse")
        if pruned.unaccounted:
            human.append(f"  unaccounted  {len(pruned.unaccounted):,} audio file(s) with no sidecar "
                         "— left alone (see --json)")
        return 0, _SCHEMA_VERSION, data, [], [], human

    lastfm_dir = Path(args.lastfm_dir).expanduser() if args.lastfm_dir else None
    scrobbles = lastfm_store.read_scrobbles(lastfm_dir)
    loved_doc = lastfm_store.read_loved(lastfm_dir)
    loved = [Scrobble.from_json(raw) for raw in loved_doc.get("tracks") or []]

    conn = catalog.open_catalog(lib)
    try:
        owned = libacquire.owned_pairs(conn)
        named = [_named_entry(spec) for spec in args.track or []]
        if getattr(args, "refetch_missing", False):
            # The evidence outlives the audio: the sidecar still names the artist and the track,
            # so a pruned cache is a re-fetch and not a loss. Matching on the sidecar rather than
            # on the old filename is the difference between recovering the track and guessing.
            from djset.library import verify as libverify

            seen = {(entry.artist.lower(), entry.track.lower()) for entry in named}
            missing = libverify.verify(lib, include_absent=True).missing_assets()
            if args.top:
                missing = missing[: args.top]
            for asset in missing:
                if not (asset.artist and asset.track):
                    continue
                key = (asset.artist.lower(), asset.track.lower())
                if key in seen:
                    continue
                seen.add(key)
                named.append(_named_entry(f"{asset.artist} - {asset.track}"))
        if args.from_file:
            named.extend(
                _named_entry(line)
                for line in Path(args.from_file).expanduser().read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            )
        entries = named or [
            entry
            for entry in libacquire.build(scrobbles, loved, owned=owned)
            if not entry.in_library
        ]
        http = PoliteHTTP(conn)
        report = libfetch.fetch(
            entries, lib, http,
            top=len(named) if named else args.top,
            dry_run=bool(args.dry_run),
            min_free_bytes=int(args.min_free_gb * 1024**3),
            retry_known=bool(args.retry_known),
            conn=conn,
        )
    finally:
        conn.close()

    data = report.as_dict()
    # A run that leaves no trace on disk is indistinguishable from a crash, which is exactly the
    # question this file answers. Every run writes its report, stop reason included.
    logs = lib.home / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = logs / f"fetch-{stamp}.json"
    log_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.chmod(log_path, 0o600)
    data["log"] = str(log_path)

    human = [
        f"fetch: {report.considered:,} row(s) considered"
        + (", dry run — nothing written" if report.dry_run else ""),
        f"  fetched      {report.fetched:,}" + (f"   {report.bytes_written / 1e6:.1f} MB"
                                                if report.bytes_written else ""),
        f"  ambiguous    {report.ambiguous:,}",
        f"  no preview   {report.no_preview:,}",
        f"  not found    {report.not_found:,}",
        f"  duplicate    {report.duplicates:,}",
        f"  already had  {report.already:,}",
        f"  dir          {report.directory}",
    ]
    if report.refetched:
        human.append(
            f"  refetched    {report.refetched:,} (sidecar existed, the audio had been pruned)"
        )
    if report.stopped_for_disk:
        human.append(
            f"  STOPPED      {report.free_bytes / 1024**3:.1f} GiB free, under the "
            f"{args.min_free_gb:.1f} GiB floor — {report.remaining:,} row(s) not attempted, "
            "nothing half-written. Re-run when space frees; it resumes here."
        )
    if report.known:
        human.append(
            f"  known miss   {report.known:,} (already asked, still absent — `--retry-known` "
            "asks again)"
        )
    human.append(f"  free         {report.free_bytes / 1024**3:.1f} GiB after the run")
    human.append(f"  log          {log_path}")
    if report.ambiguous_rows:
        human.append("  ambiguous — named, not guessed:")
        for row in report.ambiguous_rows[:25]:
            human.append(f"    - {row['artist']} — {row['track']}: {row['reason']}")
        if len(report.ambiguous_rows) > 25:
            human.append(f"    … and {len(report.ambiguous_rows) - 25:,} more (see --json)")
    return 0, _SCHEMA_VERSION, data, [], [], human


def _cmd_library_credentials(args: argparse.Namespace):
    """Show, or set, a key that lives at 0600 on this machine and nowhere else."""
    from djset.library import credentials

    service = args.service
    field = args.field
    if args.action == "show":
        application, user = credentials.acoustid_keys()
        stored = credentials.load(service)
        file = credentials.path(service)
        human = [
            f"credentials: {file}"
            + (f"  (mode {oct(file.stat().st_mode & 0o777)} — should be 0o600)"
               if file.exists() else "  (not created yet)"),
            f"  application  {'set' if application else 'MISSING'}  "
            f"{credentials.redact(application)}",
            f"  user         {'set' if user else 'MISSING'}  {credentials.redact(user)}",
            f"  on disk      {sorted(stored) or '(nothing)'}",
        ]
        if credentials.insecure(service):
            human.append("  WARNING: this file is readable by other users — chmod 600 it")
        data = {
            "path": str(file),
            "application": "set" if application else None,
            "user": "set" if user else None,
            "stored_fields": sorted(stored),
            "insecure": credentials.insecure(service),
        }
        return 0, _SCHEMA_VERSION, data, [], [], human

    if not field:
        raise UsageError("credentials set needs a field, e.g. `credentials set acoustid user`")
    if field not in ("application", "user"):
        raise UsageError(f"unknown credential field {field!r} (application or user)")
    if args.value:
        value = args.value.strip()
    else:
        if sys.stdin.isatty():
            import getpass

            value = getpass.getpass(f"{service} {field} (input hidden): ").strip()
        else:
            value = sys.stdin.readline().strip()
    if not value:
        raise UsageError("no value given — pass it on stdin, not on the command line")
    values = credentials.load(service)
    values[field] = value
    written = credentials.save(service, values)
    human = [
        f"credentials: wrote {field} for {service} to {written} (mode 0600)",
        f"  value       {credentials.redact(value)}",
        "  never stored in the catalog, a cached URL, or the repository",
    ]
    return 0, _SCHEMA_VERSION, {"path": str(written), "field": field}, [], [], human


def _cmd_serve(
    args: argparse.Namespace,
) -> tuple[int, int, dict[str, Any], list[dict], list[dict], list[str]]:
    """Run the local web front end in the foreground until ctrl-c."""
    from djset.gui.server import serve

    code = serve(
        host=args.host,
        port=args.port,
        open_browser=bool(getattr(args, "open", False)),
    )
    return code, _SCHEMA_VERSION, {"host": args.host, "port": args.port}, [], [], []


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
    if cmd == "proofs list":
        return _cmd_proofs_list(args)
    if cmd == "proofs purge":
        return _cmd_proofs_purge(args)
    if cmd == "loops":
        # Reachable only for a flag-first order (`djset --db X loops …`): the finder owns its
        # parser and prints its own envelope, so a nested parse here would double-print. Point
        # the caller at the supported form instead of half-emulating it.
        raise UsageError("call the loop finder as: djset loops … (its flags come after the word)")
    if cmd == "effects":
        # Same delegation rule as `loops`: the effects CLI owns its parser and prints its own
        # envelope, so the flag-first order is refused rather than half-emulated.
        raise UsageError("call the effects rack as: djset effects … (its flags come after the word)")
    if cmd == "clean-bed":
        return _cmd_clean_bed(args)
    if cmd == "serve":
        return _cmd_serve(args)
    if cmd == "mashup status":
        return _cmd_mashup_status(args)
    if cmd == "mashup build":
        return _cmd_mashup_build(args, cfg)
    if cmd == "library scan":
        return _cmd_library_scan(args)
    if cmd == "library identify":
        return _cmd_library_identify(args)
    if cmd == "library enrich":
        return _cmd_library_enrich(args)
    if cmd == "library analyze":
        return _cmd_library_analyze(args)
    if cmd == "library dedupe":
        return _cmd_library_dedupe(args)
    if cmd == "library place":
        return _cmd_library_place(args)
    if cmd == "library export":
        return _cmd_library_export(args)
    if cmd == "library sidecar":
        return _cmd_library_sidecar(args)
    if cmd == "library status":
        return _cmd_library_status(args)
    if cmd == "library verify":
        return _cmd_library_verify(args)
    if cmd == "library acquire":
        return _cmd_library_acquire(args)
    if cmd == "library fetch":
        return _cmd_library_fetch(args)
    if cmd == "library curate":
        return _cmd_library_curate(args)
    if cmd == "library clean":
        return _cmd_library_clean(args)
    if cmd == "library credentials":
        return _cmd_library_credentials(args)
    if cmd == "lastfm sync":
        return _cmd_lastfm_sync(args, progress=not bool(getattr(args, "json", False)))
    if cmd == "lastfm status":
        return _cmd_lastfm_status(args)
    if cmd == "sequence":
        return _cmd_sequence(args, cfg)
    if cmd == "mix build":
        return _cmd_mix_build(args, cfg)
    if args.subcommand == "export":
        return _cmd_mix_export(args, cfg)
    if cmd == "mix show":
        return _cmd_mix_show(args, cfg)
    if cmd.startswith("taste "):
        return _cmd_taste(args, cfg)
    raise UsageError(f"Unknown command: {cmd}")


def _first_run() -> int:
    """No subcommand: say what this is, what state it is in, and the one next step.

    An empty library is a normal state, not a failure. It gets a sentence and a next command,
    never a traceback and never a mix of invented tracks.
    """
    cfg = Config.resolve()
    path = Path(cfg.db_path)
    if not path.exists():
        print(f"No library yet at {path}.")
        print("Next: djset db init, then djset scan <folder>, then djset analyze --all.")
        return 0
    try:
        conn = db.connect(path)
        stats = conn.execute(
            "SELECT (SELECT COUNT(*) FROM recording), "
            "        (SELECT COUNT(DISTINCT recording_id) FROM attribute), "
            "        (SELECT COUNT(*) FROM mix_project)"
        ).fetchone()
        tracks, analysed, projects = (int(stats[0]), int(stats[1]), int(stats[2]))
        conn.close()
    except sqlite3.Error as exc:
        print(f"Library at {path} could not be read: {exc}")
        print("Next: djset db migrate, or move the file aside and run djset db init.")
        return 0

    if tracks == 0:
        print(f"Library at {path} is empty — no audio has been ingested yet.")
        print("Next: djset scan <folder>, then djset analyze --all.")
        return 0
    print(
        f"Library at {path}: {tracks} tracks, {analysed} analysed, {projects} mix projects."
    )
    if analysed < tracks:
        print(f"Next: djset analyze --all ({tracks - analysed} track(s) have no analysis).")
    else:
        print("Next: djset sequence, then djset mix build --out mix.wav.")
    print("All commands: djset --help")
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entry point returning an integer exit code."""
    configure_logging()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv:
        return _first_run()
    json_mode = "--json" in raw_argv
    command_name = _infer_command_name(raw_argv)

    loops_index = _command_index(raw_argv)
    if loops_index is not None and raw_argv[loops_index] == "loops":
        # Single delegation point: the finder owns its flags and prints its own envelope (or
        # human lines), so forwarding the whole tail keeps `djset loops` equal to
        # `python -m djset.loops` with exactly one print path. Global options that came before
        # the command word (`--db path loops ...`) travel with it; only the word is dropped.
        from djset.loops.__main__ import main as _loops_main

        return _loops_main(raw_argv[:loops_index] + raw_argv[loops_index + 1:])

    effects_index = _command_index(raw_argv)
    if effects_index is not None and raw_argv[effects_index] == "effects":
        from djset.effects.__main__ import main as _effects_main

        return _effects_main(raw_argv[:effects_index] + raw_argv[effects_index + 1:])

    headphones_index = _command_index(raw_argv)
    if headphones_index is not None and raw_argv[headphones_index] == "headphones":
        from djset.headphones.__main__ import main as _headphones_main

        return _headphones_main(raw_argv[:headphones_index] + raw_argv[headphones_index + 1:])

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
