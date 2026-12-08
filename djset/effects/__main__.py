"""`djset effects` — apply a chain, list the rack, save and show flavors, test on a loop.

Same contract as the rest of the CLI: one JSON envelope in ``--json`` mode, human lines
otherwise, errors as ``error[code]: message`` on stderr with the project's exit codes. The
envelope is imported from :mod:`djset.cli` rather than re-implemented — two envelopes would be
two contracts, and the UI and the tutor both read this one.
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any, NoReturn, Sequence

import numpy as np

import djset
from djset.cli import _envelope
from djset.config import Config
from djset.errors import DjsetError, UsageError
from djset.store import db

from .chain import MODULE_SPECS, Chain, ChainError, load_chain, module_docs, parse_chain
from .engine import apply_file, render_chain
from .flavors import flavor_names, load_flavor, save_flavor, show_flavor

_SCHEMA_VERSION = db.SCHEMA_VERSION
_DATA_HOME = Path.home() / ".local" / "share" / "djset" / "effects"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


# --------------------------------------------------------------------------- parser
def build_parser() -> _Parser:
    p = _Parser(prog="djset effects", description="A chainable effects rack with named flavors.")
    p.add_argument("--json", action="store_true", help="Emit a JSON envelope to stdout")
    # --json is also accepted after the action (`effects apply x --json`), because that is where
    # people type it. SUPPRESS keeps a flag given before the action from being reset by the
    # subparser's default.
    common = _Parser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                        help="Emit a JSON envelope to stdout")
    sub = p.add_subparsers(dest="action", metavar="ACTION")

    apply_p = sub.add_parser("apply", help="Run a chain over an audio file", parents=[common])
    apply_p.add_argument("input", metavar="IN", help="Input audio file")
    apply_p.add_argument("-o", "--out", default=None, metavar="PATH", help="Output file")
    apply_p.add_argument("--flavor", default=None, metavar="NAME", help="Named flavor to apply")
    apply_p.add_argument("--chain", default=None, metavar="FILE", help="Chain JSON file")
    apply_p.add_argument("--sr", type=int, default=None, metavar="HZ", help="Decode rate (default: the file's own)")
    apply_p.add_argument("--format", default="wav24", metavar="FMT", help="Delivery format (default wav24)")
    apply_p.add_argument("--no-verify", action="store_true", help="Skip the pyloudnorm read-back")
    apply_p.set_defaults(command_name="effects apply")

    list_p = sub.add_parser("list", help="List the modules and their parameters", parents=[common])
    list_p.add_argument("module", nargs="?", default=None, metavar="MODULE", help="One module in detail")
    list_p.set_defaults(command_name="effects list")

    val_p = sub.add_parser("validate", help="Validate a chain JSON file", parents=[common])
    val_p.add_argument("chain", metavar="FILE")
    val_p.set_defaults(command_name="effects validate")

    flavors_p = sub.add_parser("flavors", help="List, show or save flavors", parents=[common])
    fsub = flavors_p.add_subparsers(dest="flavor_action", metavar="ACTION")
    fl = fsub.add_parser("list", help="List flavors", parents=[common])
    fl.set_defaults(command_name="effects flavors list")
    fs = fsub.add_parser("show", help="Show one flavor, parameter by parameter", parents=[common])
    fs.add_argument("name", metavar="NAME")
    fs.set_defaults(command_name="effects flavors show")
    fv = fsub.add_parser("save", help="Save a chain as a flavor", parents=[common])
    fv.add_argument("name", metavar="NAME")
    fv.add_argument("--chain", default=None, metavar="FILE", help="Chain JSON to save")
    fv.add_argument("--flavor", default=None, metavar="NAME", help="Copy an existing flavor")
    fv.add_argument("--description", default=None, metavar="TEXT")
    fv.add_argument("--force", action="store_true", help="Replace an existing user flavor")
    fv.set_defaults(command_name="effects flavors save")

    lab_p = sub.add_parser("loop-lab", help="Render a flavor over a loop from the library, tiled", parents=[common])
    lab_p.add_argument("track_id", metavar="TRACK_ID")
    lab_p.add_argument("--db", dest="db", default=None, metavar="PATH", help="Library database")
    lab_p.add_argument("--flavor", default="pingpong-lounge", metavar="NAME")
    lab_p.add_argument("--chain", default=None, metavar="FILE")
    lab_p.add_argument("--bars", type=int, default=2, metavar="N", help="Loop length in bars (default 2)")
    lab_p.add_argument("--repeat", type=int, default=4, metavar="N", help="Times to tile the loop (default 4)")
    lab_p.add_argument(
        "--xfade-ms", type=float, default=8.0, metavar="MS",
        help="Equal-power crossfade at each loop join (default 8 ms; 0 disables)",
    )
    lab_p.add_argument("--out", default=None, metavar="PATH", help="Output file")
    lab_p.add_argument("--format", default="wav24", metavar="FMT")
    lab_p.set_defaults(command_name="effects loop-lab")
    return p


# --------------------------------------------------------------------------- helpers
def _resolve_chain(args: argparse.Namespace) -> Chain:
    flavor = getattr(args, "flavor", None)
    path = getattr(args, "chain", None)
    if flavor and path:
        raise UsageError("give --flavor or --chain, not both")
    if not flavor and not path:
        raise UsageError(f"give --flavor NAME or --chain FILE (flavors: {', '.join(flavor_names())})")
    if flavor:
        return load_flavor(flavor)
    assert path is not None
    return load_chain(path)


def _db_path(cfg: Config, raw: str | None) -> Path:
    return Path(raw).expanduser() if raw else Path(cfg.db_path)


def _default_out(src: Path, label: str) -> Path:
    return _DATA_HOME / "out" / f"{src.stem}.{label}.wav"


def _fmt_db(value: float | None) -> str:
    return "  —  " if value is None else f"{value:6.1f}"


# --------------------------------------------------------------------------- commands
def _cmd_list(args: argparse.Namespace) -> dict[str, Any]:
    docs = module_docs()
    if args.module:
        if args.module not in MODULE_SPECS:
            raise UsageError(f"no module {args.module!r}. Modules: {', '.join(MODULE_SPECS)}")
        docs = [d for d in docs if d[0] == args.module]
    payload = [
        {
            "type": name,
            "doc": doc,
            "params": {
                key: {
                    "default": param.default,
                    "kind": param.kind,
                    "range": [param.lo, param.hi],
                    "choices": list(param.choices),
                    "unit": param.unit,
                    "doc": param.doc,
                }
                for key, param in params.items()
            },
        }
        for name, doc, params in docs
    ]
    if not args.json:
        for entry in payload:
            print(f"{entry['type']:10s} {entry['doc']}")
            for key, param in entry["params"].items():
                lo, hi = param["range"]
                shape = "|".join(param["choices"]) if param["choices"] else (
                    f"{lo:g}..{hi:g}" if lo is not None else param["kind"]
                )
                unit = f" {param['unit']}" if param["unit"] else ""
                print(f"    {key:13s} {shape}{unit}   default {param['default']!r}")
    return {"modules": payload}


def _cmd_validate(args: argparse.Namespace) -> dict[str, Any]:
    chain = load_chain(args.chain)
    data = {
        "valid": True,
        "path": args.chain,
        "fingerprint": chain.fingerprint(),
        "modules": [m.type for m in chain.modules],
        "master": chain.master_params(),
    }
    if not args.json:
        print(f"valid: {args.chain}")
        print(f"  fingerprint {chain.fingerprint()}")
        print(f"  modules     {' → '.join(data['modules']) or '(none)'}")
        print(f"  master      {json.dumps(chain.master_params())}")
    return data


def _cmd_apply(args: argparse.Namespace) -> dict[str, Any]:
    chain = _resolve_chain(args)
    src = Path(args.input).expanduser()
    label = chain.name or Path(args.chain).stem
    out = Path(args.out).expanduser() if args.out else _default_out(src, label)
    report = apply_file(
        src, out, chain, sr=args.sr, fmt=args.format, verify=not args.no_verify
    )
    data = report.as_dict()
    if not args.json:
        m = report.master
        print(f"chain   {chain.name or '(unnamed)'}  fp {report.chain_fingerprint}")
        print(f"in      {src}")
        # The delivery format the caller asked for (wav24), not the container's name (WAV):
        # bit depth and dither are the decisions this project makes at export, so the report
        # names them.
        print(f"out     {report.output}  ({args.format})")
        print(f"audio   {report.sr} Hz, {report.duration_s:.2f} s, {report.frames} frames")
        if report.modules:
            print("modules")
            for mod in report.modules:
                print(
                    f"  {mod.type:10s} peak {_fmt_db(mod.peak_db)} dB  rms {_fmt_db(mod.rms_db)} dB"
                    f"  change {mod.change_db:+6.1f} dB"
                )
        print("master")
        print(
            f"  loudness {_fmt_db(m.lufs_in)} → {_fmt_db(m.lufs_out)} LUFS"
            f" (target {m.lufs_target if m.lufs_target is not None else 'off'})"
        )
        print(
            f"  true peak {_fmt_db(m.true_peak_in)} → {_fmt_db(m.true_peak_out)} dBTP"
            f" (ceiling {m.ceiling_db:.1f})"
        )
        print(f"  gain {m.gain_db:+.2f} dB" + (f", limiter {abs(m.limiter_gr_db):.2f} dB GR" if m.limiter else ""))
        if report.verified:
            v = report.verified
            print(
                f"verified  pyloudnorm {_fmt_db(v['pyloudnorm_lufs'])} LUFS, "
                f"TP {_fmt_db(v['dsp_true_peak_db'])} dBTP, {v['clipped_samples']} clipped samples, "
                f"agreement {v['lufs_agreement_lu']} LU"
            )
        for warning in report.warnings:
            print(f"warning   {warning}")
    return data


def _cmd_flavors_list(args: argparse.Namespace) -> dict[str, Any]:
    items = []
    for name in flavor_names():
        info = show_flavor(name)
        items.append(
            {
                "name": name,
                "source": info["source"],
                "description": info["description"],
                "modules": [m["type"] for m in info["modules"]],
                "fingerprint": info["fingerprint"],
            }
        )
    if not args.json:
        for item in items:
            print(f"{item['name']:18s} {item['source']:7s} {' → '.join(item['modules'])}")
            if item["description"]:
                print(f"{'':18s} {item['description']}")
    return {"flavors": items}


def _cmd_flavors_show(args: argparse.Namespace) -> dict[str, Any]:
    info = show_flavor(args.name)
    if not args.json:
        print(f"{info['name']}  ({info['source']}: {info['path']})")
        if info["description"]:
            print(f"  {info['description']}")
        print(f"  fingerprint {info['fingerprint']}")
        for module in info["modules"]:
            print(f"  {module['type']:10s} {module['doc']}")
            for key, value in module["set"].items():
                print(f"      {key:13s} {value!r}")
        print(f"  master     {json.dumps(info['master'])}")
    return info


def _cmd_flavors_save(args: argparse.Namespace) -> dict[str, Any]:
    if args.chain and args.flavor:
        raise UsageError("give --chain or --flavor, not both")
    if not args.chain and not args.flavor:
        raise UsageError("give --chain FILE (a chain to save) or --flavor NAME (a flavor to copy)")
    chain = load_chain(args.chain) if args.chain else load_flavor(args.flavor)
    path = save_flavor(args.name, chain, description=args.description, overwrite=args.force)
    data = {"saved": True, "name": args.name, "path": str(path), "fingerprint": chain.fingerprint()}
    if not args.json:
        print(f"saved flavor {args.name!r} to {path}")
        print(f"  fingerprint {chain.fingerprint()}")
    return data


def _cmd_loop_lab(args: argparse.Namespace) -> dict[str, Any]:
    from djset.decode import decode_audio
    from djset.loops.propose import propose_for_track

    cfg = Config.resolve(db_path=args.db)
    path = _db_path(cfg, args.db)
    if not path.is_file():
        raise UsageError(f"database not found at {path}; run `djset db init` first")
    chain = _resolve_chain(args)
    conn = db.connect(path)
    try:
        props = propose_for_track(conn, args.track_id, top=1, bar_lengths=[args.bars])
    finally:
        conn.close()
    if not props.proposals:
        raise UsageError(f"no {args.bars}-bar loop passed the gates for {args.track_id}")
    loop = props.proposals[0]

    from .engine import _native_sr

    sr = _native_sr(Path(props.path))
    audio = decode_audio(Path(props.path), sr, channels=2)
    start = int(round(loop.start_s * sr))
    stop = int(round(loop.end_s * sr))
    segment = np.ascontiguousarray(audio[start:stop], dtype=np.float32)
    if segment.shape[0] < sr // 10:
        raise UsageError(f"loop window for {args.track_id} is only {segment.shape[0]} frames")

    repeat = max(1, int(args.repeat))
    xfade = int(round(float(args.xfade_ms) / 1000.0 * sr))
    tiled, joins = _tile(segment, repeat, xfade)
    result = render_chain(tiled, sr, chain)
    out = Path(args.out).expanduser() if args.out else (
        _DATA_HOME / "loops" / f"{props.track_id[:8]}-{chain.name or 'chain'}-{args.bars}bars.wav"
    )
    from .engine import write_audio

    write_audio(result.audio, sr, out, fmt=args.format, project_id=chain.fingerprint())

    seam = _seam_report(result.audio, joins)
    data = {
        "track_id": props.track_id,
        "bpm": round(props.bpm, 2),
        "bar_s": round(props.bar_s, 4),
        "bars": args.bars,
        "loop_s": round(loop.duration_s, 4),
        "loop_score": round(loop.score, 4),
        "repeats": repeat,
        "sr": sr,
        "out": str(out),
        "chain": {"name": chain.name, "fingerprint": result.report.chain_fingerprint},
        "master": result.report.master.as_dict(),
        "modules": [m.as_dict() for m in result.report.modules],
        "seams": seam,
        "xfade_ms": round(float(args.xfade_ms), 2),
        "warnings": list(result.report.warnings),
    }
    if not args.json:
        m = result.report.master
        print(f"track   {props.track_id[:8]}  {props.bpm:.1f} BPM  bar {props.bar_s:.3f} s")
        print(
            f"loop    {args.bars} bars = {loop.duration_s:.3f} s  score {loop.score:.3f}"
            f"  ×{repeat} = {loop.duration_s * repeat:.2f} s"
        )
        print(f"chain   {chain.name or '(unnamed)'}  fp {result.report.chain_fingerprint}")
        print(f"out     {out}")
        print(
            f"master  {_fmt_db(m.lufs_in)} → {_fmt_db(m.lufs_out)} LUFS, "
            f"TP {_fmt_db(m.true_peak_out)} dBTP"
            + (f", limiter {abs(m.limiter_gr_db):.2f} dB GR" if m.limiter else "")
        )
        print(
            f"seams   {seam['count']} joins, {args.xfade_ms:g} ms crossfade: "
            f"click {seam['worst_click_db']:+.1f} dB vs local transient, "
            f"step {seam['worst_step_db']:+.1f} dB vs local max "
            f"({'clean' if seam['clean'] else 'audible'})"
        )
        for warning in result.report.warnings:
            print(f"warning {warning}")
    return data


def _tile(seg: np.ndarray, repeats: int, xfade: int) -> tuple[np.ndarray, list[int]]:
    """Tile a loop with an equal-power crossfade at every join, and report where the joins are.

    Tiling raw audio always leaves a step at the join unless the loop's last sample happens to
    continue into its first — the loop finder ranks by how well a window loops, it does not
    guarantee sample continuity. A short cosine/sine crossfade is the standard fix; 8 ms is under
    the ear's click threshold and short enough not to smear a kick.
    """
    if repeats <= 1:
        return seg.copy(), []
    length = seg.shape[0]
    xfade = int(min(max(xfade, 0), length // 4))
    step = length - xfade
    total = length + (repeats - 1) * step
    out = np.zeros((total, seg.shape[1]), dtype=np.float32)
    out[:length] = seg
    theta = np.linspace(0.0, np.pi / 2.0, max(xfade, 1), endpoint=False)[:, None]
    fade_out, fade_in = np.cos(theta), np.sin(theta)
    joins: list[int] = []
    for i in range(1, repeats):
        start = i * step
        joins.append(int(start))
        if xfade > 0:
            out[start : start + xfade] = (
                out[start : start + xfade] * fade_out + seg[:xfade] * fade_in
            )
        out[start + xfade : start + length] = seg[xfade:]
    return out, joins


def _seam_report(audio: np.ndarray, joins: list[int], window: int = 220) -> dict[str, Any]:
    """Measure the joins two ways: a click test, and a step test.

    **Click test (the verdict).** A click is a transient: the second difference at the join
    (``x[k+1] - 2x[k] + x[k-1]``, a high-pass of the discontinuity) against the *median* second
    difference in the 10 ms around it. Below 0 dB the join is quieter than the material's own
    high-frequency motion, which is what "inaudible" means. Measured, not asserted: on this
    library a raw tile reads about +4 dB and an 8 ms equal-power crossfade about -6 dB.

    **Step test (the context).** The first difference at the join against the largest first
    difference in the same window. Under 0 dB the join does not move faster than the material
    already does.
    """
    if not joins or audio.shape[0] <= 2:
        return {"count": 0, "worst_click_db": 0.0, "worst_step_db": 0.0, "clean": True, "joins": []}
    details: list[dict[str, Any]] = []
    worst_click = -200.0
    worst_step = -200.0
    for k in joins:
        if not 2 <= k < audio.shape[0] - 1:
            continue
        lo, hi = max(1, k - window), min(audio.shape[0] - 1, k + window)
        step = float(np.max(np.abs(audio[k] - audio[k - 1])))
        steps = np.abs(np.diff(audio[lo:hi], axis=0))
        local_max = float(np.max(np.delete(steps, min(max(k - lo - 1, 0), steps.shape[0] - 1), axis=0)))
        second = float(np.max(np.abs(audio[k + 1] - 2.0 * audio[k] + audio[k - 1])))
        seconds = np.abs(audio[lo + 1 : hi - 1] - 2.0 * audio[lo : hi - 2] + audio[lo + 2 : hi])
        local_median = float(np.median(seconds)) if seconds.size else 0.0
        click_db = 20.0 * np.log10(max(second, 1e-9) / max(local_median, 1e-9))
        step_db = 20.0 * np.log10(max(step, 1e-9) / max(local_max, 1e-9))
        details.append(
            {"frame": int(k), "click_db": round(click_db, 2), "step_db": round(step_db, 2)}
        )
        worst_click = max(worst_click, click_db)
        worst_step = max(worst_step, step_db)
    return {
        "count": len(details),
        "worst_click_db": round(worst_click, 2),
        "worst_step_db": round(worst_step, 2),
        "clean": bool(worst_click < 0.0),
        "joins": details,
    }


# --------------------------------------------------------------------------- entry point
def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    json_mode = "--json" in raw
    parser = build_parser()
    try:
        args = parser.parse_args(raw)
        json_mode = bool(getattr(args, "json", json_mode))
        command = str(getattr(args, "command_name", "effects"))
        if not getattr(args, "action", None):
            parser.print_help()
            return 0
        if args.action == "apply":
            data = _cmd_apply(args)
        elif args.action == "list":
            data = _cmd_list(args)
        elif args.action == "validate":
            data = _cmd_validate(args)
        elif args.action == "flavors":
            action = getattr(args, "flavor_action", None)
            if action == "list":
                data = _cmd_flavors_list(args)
            elif action == "show":
                data = _cmd_flavors_show(args)
            elif action == "save":
                data = _cmd_flavors_save(args)
            else:
                raise UsageError("djset effects flavors: choose list, show or save")
        elif args.action == "loop-lab":
            data = _cmd_loop_lab(args)
        else:  # pragma: no cover - argparse rejects anything else
            raise UsageError(f"unknown action {args.action!r}")
        if json_mode:
            sys.stdout.write(
                json.dumps(
                    _envelope(
                        ok=True,
                        command=command,
                        schema_version=_SCHEMA_VERSION,
                        data=data,
                        warnings=[],
                        errors=[],
                    )
                )
                + "\n"
            )
        return 0
    except DjsetError as exc:
        if not json_mode:
            sys.stderr.write(f"error[{exc.code}]: {exc}\n")
        else:
            sys.stdout.write(
                json.dumps(
                    _envelope(
                        ok=False,
                        command="effects",
                        schema_version=_SCHEMA_VERSION,
                        data=None,
                        warnings=[],
                        errors=[{"code": exc.code, "message": str(exc)}],
                    )
                )
                + "\n"
            )
        return exc.exit_code
    except FileNotFoundError as exc:
        if not json_mode:
            sys.stderr.write(f"error[not-found]: {exc}\n")
        else:
            sys.stdout.write(
                json.dumps(
                    _envelope(
                        ok=False,
                        command="effects",
                        schema_version=_SCHEMA_VERSION,
                        data=None,
                        warnings=[],
                        errors=[{"code": "not-found", "message": str(exc)}],
                    )
                )
                + "\n"
            )
        return 1
    except Exception as exc:  # noqa: BLE001 - the CLI contract is "never a traceback in JSON mode"
        traceback.print_exc(file=sys.stderr)
        if json_mode:
            sys.stdout.write(
                json.dumps(
                    _envelope(
                        ok=False,
                        command="effects",
                        schema_version=_SCHEMA_VERSION,
                        data=None,
                        warnings=[],
                        errors=[{"code": "internal", "message": str(exc) or type(exc).__name__}],
                    )
                )
                + "\n"
            )
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
