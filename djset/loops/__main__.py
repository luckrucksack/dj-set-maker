"""`python -m djset.loops` — propose loops for one track, several, or the whole library.

This is a separate entry point rather than a `djset loops` subcommand on purpose. The package is
additive: nothing outside `djset/loops/`, `tests/` and `docs/` is touched, so this branch cannot
collide with another workstream editing `djset/cli.py` or `djset/mashup/build.py`. Registering it
as a subcommand is a three-line follow-up once the branch merges — `_build_parser` gains a
subparser, `_dispatch` gains a branch, and `_infer_command_name` gains the word.

The JSON envelope is imported from `djset.cli` rather than re-implemented. Two envelopes would be
two contracts, and the UI and the tutor both read this one.
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any, NoReturn, Sequence

import djset
from djset.cli import _envelope
from djset.config import Config
from djset.errors import DjsetError, UsageError
from djset.store import db

from .propose import DEFAULT_BAR_LENGTHS, TrackProposals, propose_for_track, track_ids_with_grid
from .score import Scoring

_SCHEMA_VERSION = db.SCHEMA_VERSION
_PROXY_NOTE = (
    "cool is three proxies (onset variety, spectral surprise, peak crest), not a verdict; "
    "the weights are hand-set and unfitted"
)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def build_parser() -> _Parser:
    p = _Parser(
        prog="python -m djset.loops",
        description="Propose bar-aligned loops from analysed tracks, ranked by how well they loop.",
    )
    p.add_argument("--db", dest="db", metavar="PATH", default=None, help="Path to SQLite library database")
    p.add_argument("--json", action="store_true", help="Emit a JSON envelope to stdout")
    p.add_argument("track_ids", nargs="*", metavar="TRACK_ID", help="Recording ids (or id prefixes)")
    p.add_argument("--all", action="store_true", help="Every track that has a beat grid")
    p.add_argument("--top", type=int, default=5, metavar="N", help="Proposals per track (default 5)")
    p.add_argument(
        "--bars",
        default=",".join(str(b) for b in DEFAULT_BAR_LENGTHS),
        metavar="LIST",
        help="Comma-separated bar lengths to consider (default 1,2,4,8)",
    )
    p.add_argument("--pool", default=None, metavar="LABEL", help="Pool label carried into the output")
    p.add_argument(
        "--min-score", type=float, default=0.0, metavar="X", help="Hide proposals below this score"
    )
    p.add_argument(
        "--write-dir",
        default=None,
        metavar="DIR",
        help="Write each proposal as a raw WAV slice for listening (never inside the repo)",
    )
    return p


def _parse_bars(raw: str) -> tuple[int, ...]:
    parts = [part.strip() for part in raw.split(",")]
    if not parts or any(not part for part in parts):
        raise UsageError(f"--bars expects comma-separated integers, got {raw!r}")
    try:
        lengths = tuple(int(part) for part in parts)
    except ValueError as exc:
        raise UsageError(f"--bars expects comma-separated integers, got {raw!r}") from exc
    if any(n < 1 for n in lengths):
        raise UsageError(f"--bars must be positive integers, got {raw!r}")
    return lengths


def _resolve_ids(conn: Any, args: argparse.Namespace) -> list[str]:
    if args.all and args.track_ids:
        raise UsageError("Give track ids or --all, not both.")
    if args.all:
        ids = track_ids_with_grid(conn)
        if not ids:
            raise UsageError("No analysed tracks with a beat grid. Run `djset analyze --all` first.")
        return ids
    if not args.track_ids:
        raise UsageError("Give at least one TRACK_ID, or --all.")

    resolved: list[str] = []
    for raw in args.track_ids:
        # A recording id is a hash, so a human will type a title or a filename instead. Try the
        # exact id, then the exact title, then a prefix of either, then a filename fragment.
        row = conn.execute(
            "SELECT recording_id FROM recording WHERE recording_id = ?", (raw,)
        ).fetchone()
        if row is not None:
            resolved.append(str(row[0]))
            continue

        row = conn.execute(
            "SELECT recording_id FROM recording WHERE title = ? ORDER BY recording_id", (raw,)
        ).fetchone()
        if row is not None:
            resolved.append(str(row[0]))
            continue

        rows = conn.execute(
            """SELECT recording_id FROM recording
                WHERE recording_id LIKE ? OR title LIKE ?
             ORDER BY recording_id""",
            (raw + "%", raw + "%"),
        ).fetchall()
        if len(rows) == 1:
            resolved.append(str(rows[0][0]))
            continue
        if rows:
            raise UsageError(f"{raw!r} matches {len(rows)} tracks; give more characters.")

        rows = conn.execute(
            """SELECT DISTINCT r.recording_id FROM recording r
                 JOIN asset a ON a.recording_id = r.recording_id
                WHERE a.path LIKE ?
             ORDER BY r.recording_id""",
            (f"%{raw}%",),
        ).fetchall()
        if len(rows) == 1:
            resolved.append(str(rows[0][0]))
        elif not rows:
            raise UsageError(f"No track matches {raw!r} by id, title or filename.")
        else:
            raise UsageError(f"{raw!r} matches {len(rows)} tracks; give more characters.")
    return resolved


def _header(tp: TrackProposals) -> str:
    name = Path(tp.path).name
    pool = tp.pool if tp.pool is not None else "not declared"
    return (
        f"{name}  |  {tp.bpm:.2f} BPM  {tp.beats_per_bar} beats/bar  bar {tp.bar_s:.3f} s"
        f"  |  {tp.n_bars_total} bars  |  {tp.n_candidates} candidates,"
        f" {tp.n_gated} gated, {tp.n_suppressed} suppressed  |  pool: {pool}"
    )


def _table(tp: TrackProposals) -> list[str]:
    if not tp.proposals:
        return ["  no loop cleared the gates"]
    lines = [
        "  #  bars  start      end        len      score  splice pulse  stab   rep    cool   seam     xf",
    ]
    for p in tp.proposals:
        lines.append(
            f"  {p.rank:<2d} {p.n_bars:<4d}  {p.start_s:<9.2f}  {p.end_s:<9.2f}  {p.duration_s:<7.2f}"
            f"  {p.score:<5.3f}  {p.subs.splice:<6.2f} {p.subs.pulse:<6.2f} {p.subs.stability:<6.2f}"
            f" {p.subs.repeat:<6.2f} {p.subs.cool:<6.2f} {p.metrics.edge_residue_db:>6.1f} dB"
            f"  {'~' if p.needs_crossfade else ' '}"
        )
    if tp.gated_by_reason:
        parts = ", ".join(f"{k} {v}" for k, v in sorted(tp.gated_by_reason.items()))
        lines.append(f"  gated: {parts}")
    if tp.written:
        lines.append(f"  wrote {len(tp.written)} slice(s) to {Path(tp.written[0]).parent}")
    return lines


def _run(argv: Sequence[str]) -> tuple[int, dict[str, Any], list[str]]:
    args = build_parser().parse_args(list(argv))
    cfg = Config.resolve(db_path=args.db)
    if not Path(cfg.db_path).is_file():
        raise UsageError(f"Database not found at {cfg.db_path}. Run `djset db init` first.")

    conn = db.connect(Path(cfg.db_path))
    try:
        db.check_schema(conn)
        ids = _resolve_ids(conn, args)
        scoring = Scoring()
        write_dir = Path(args.write_dir).expanduser() if args.write_dir else None
        results = [
            propose_for_track(
                conn,
                track_id,
                top=max(1, args.top),
                bar_lengths=_parse_bars(args.bars),
                scoring=scoring,
                pool=args.pool,
                write_dir=write_dir,
            )
            for track_id in ids
        ]
    finally:
        conn.close()

    for tp in results:
        if args.min_score > 0.0:
            tp.proposals = [p for p in tp.proposals if p.score >= args.min_score]

    human: list[str] = []
    for i, tp in enumerate(results):
        if i:
            human.append("")
        human.append(_header(tp))
        human.extend(_table(tp))
    if results:
        human.append("")
        human.append(_PROXY_NOTE)

    data = {
        "tracks": [tp.as_dict() for tp in results],
        "proxies": ["onset_variety", "spectral_surprise", "peak_crest"],
        "pool_declared": args.pool is not None,
    }
    return 0, data, human


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    json_mode = "--json" in raw
    try:
        code, data, human = _run(raw)
        if json_mode:
            payload = _envelope(
                ok=True,
                command="loops",
                schema_version=_SCHEMA_VERSION,
                data=data,
                warnings=[],
                errors=[],
            )
            sys.stdout.write(json.dumps(payload) + "\n")
        else:
            for line in human:
                sys.stdout.write(line + "\n")
        return code
    except DjsetError as exc:
        if not json_mode:
            sys.stderr.write(f"error[{exc.code}]: {exc}\n")
        else:
            sys.stdout.write(
                json.dumps(
                    _envelope(
                        ok=False,
                        command="loops",
                        schema_version=_SCHEMA_VERSION,
                        data=None,
                        warnings=[],
                        errors=[{"code": exc.code, "message": str(exc), "track_id": exc.track_id, "analyzer": exc.analyzer}],
                    )
                )
                + "\n"
            )
        return exc.exit_code
    except Exception as exc:  # noqa: BLE001 - the CLI contract is "never a traceback in JSON mode"
        traceback.print_exc(file=sys.stderr)
        if json_mode:
            sys.stdout.write(
                json.dumps(
                    _envelope(
                        ok=False,
                        command="loops",
                        schema_version=_SCHEMA_VERSION,
                        data=None,
                        warnings=[],
                        errors=[{"code": "internal", "message": str(exc) or type(exc).__name__, "track_id": None, "analyzer": None}],
                    )
                )
                + "\n"
            )
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
