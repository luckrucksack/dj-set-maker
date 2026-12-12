"""``djset headphones`` — what correction curves ship, what they do, and how to hear one.

The commands answer four questions a person actually has:

``list``        is my model in here, and over which link is its correction honest
``show``        what does that curve consist of
``curve``       what does it do to the spectrum, in dB, at the frequencies I name
``render``      apply it to a file and report what it measured
``detect``      which signal path is this machine playing out of right now

``render`` is the one that matters. It writes the corrected file, prints the measured report, and
with ``--ab`` also writes the untouched control arm beside it — a file *copy*, not a re-encode, so
the comparison is of the correction and not of the encoder.

Every command speaks the same JSON envelope as the rest of the CLI, so a caller does not need a
second parser for this corner of the tool.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from djset import headphones as hp


def _envelope(command: str, data, warnings=None, errors=None, json_mode=False, lines=None) -> int:
    if json_mode:
        print(
            json.dumps(
                {
                    "ok": not errors,
                    "command": f"headphones {command}",
                    "cli_version": "0.1.0",
                    "schema_version": 3,
                    "data": data,
                    "warnings": warnings or [],
                    "errors": errors or [],
                },
                indent=1,
                default=str,
            )
        )
    else:
        for line in lines or []:
            print(line)
        # A refusal with no message is worse than no refusal: it reads as a crash. Every error
        # this module raises is a sentence the person needs to read.
        for err in errors or []:
            print(f"! {err.get('code', 'error')}: {err.get('message', err)}")
    return 0 if not errors else 1


def _cmd_list(args) -> int:
    rows = hp.list_profiles()
    lines = [
        f"{len(rows)} headphone profile(s) — target {hp.target()}",
        f"curves: {hp.source()['name']} / {hp.source()['measurements']} ({hp.source()['licence']})",
        "",
        f"  {'model':<30} {'id':<26} {'band':>6}  {'anc':<11} {'measured on':<14} other paths",
    ]
    for r in sorted(rows, key=lambda r: str(r["name"])):
        conns = r.get("connections") or {}
        measured = [c for c, v in conns.items() if v.get("measured")]
        others = [c for c, v in conns.items() if not v.get("measured")]
        lines.append(
            f"  {str(r['display'])[:30]:<30} {str(r['name'])[:26]:<26} "
            f"{float(r['band_hz']) / 1000:6.1f}k  {str(r['anc'])[:11]:<11} "
            f"{(', '.join(measured) or '-'):<14} {(', '.join(others) or '-')}"
        )
    lines += [
        "",
        "band      = the highest frequency the correction is allowed to reach on that link.",
        "measured  = the signal path(s) the shipped curve is a measurement of.",
        "other     = paths the device has that this catalogue has NO measurement of, so nothing",
        "            is offered for them. `show MODEL --connection PATH` says why, per path.",
    ]
    return _envelope(
        "list",
        {"target": hp.target(), "source": hp.source(), "devices": rows},
        json_mode=args.json,
        lines=lines,
    )


def _resolve(model: str, args):
    try:
        return hp.load_profile(model), None
    except hp.ProfileError as exc:
        return None, [{"code": "unknown_model", "message": str(exc)}]


def _cmd_show(args) -> int:
    profile, errors = _resolve(args.model, args)
    if errors:
        return _envelope("show", None, errors=errors, json_mode=args.json)
    resolution = hp.resolve(
        profile, args.connection, anc=args.anc, usb_profile=args.usb_profile
    )
    correction = hp.design_correction(profile.parametric, args.sample_rate, band_hz=profile.band_hz)
    if resolution.basis == "measured":
        conn_line = f"measured on {resolution.connection}"
    elif resolution.basis == "assumed":
        conn_line = (
            f"ASSUMED — measured on {resolution.measured_in}, not "
            f"{resolution.used_for or 'a stated connection'}"
        )
    else:
        conn_line = f"NOT MEASURED on {resolution.requested or 'this connection'}"
    lines = [
        f"{profile.display}  [{profile.name}]",
        f"  connection {conn_line}",
        f"  transport {profile.transport}   band {profile.band_hz / 1000:.1f} kHz "
        f"({profile.band_source})",
        f"  anc       {profile.anc}",
        f"  source    {profile.rig or 'unstated'}",
        f"  preamp    {profile.parametric.preamp_db:+.1f} dB",
        f"  bands     {len(correction.applied)} applied, {len(correction.dropped)} dropped",
        f"  max boost {correction.max_boost_db:+.2f} dB at {correction.max_boost_hz:.0f} Hz "
        f"(the composite, not the largest single band)",
        "",
    ]
    for f in correction.applied:
        lines.append(f"    {f.kind:<3} {f.fc:8.1f} Hz  {f.gain_db:+6.2f} dB  Q {f.q:.2f}")
    for f, why in correction.dropped:
        lines.append(f"    {f.kind:<3} {f.fc:8.1f} Hz  dropped — {why}")
    if resolution.basis != "measured":
        lines += ["", f"  ! {resolution.as_dict()['why']}"]
    if resolution.basis == "unmeasured" and resolution.usb_profiles:
        lines.append(f"  ! selectable profiles on this path: {', '.join(resolution.usb_profiles)}")
    return _envelope(
        "show",
        {
            "profile": profile.as_dict(),
            "connection_resolution": resolution.as_dict(),
            "correction": correction.as_dict(),
        },
        json_mode=args.json,
        lines=lines,
    )


def _cmd_curve(args) -> int:
    """The response as numbers: what the correction does, in dB, at the frequencies asked for."""
    profile, errors = _resolve(args.model, args)
    if errors:
        return _envelope("curve", None, errors=errors, json_mode=args.json)
    freqs = [float(f) for f in (args.freqs or "20,50,100,200,500,1000,2000,4000,8000,16000").split(",")]
    correction = hp.design_correction(profile.parametric, args.sample_rate, band_hz=profile.band_hz)
    db = hp.cascade_db(correction.sos, freqs, args.sample_rate) + correction.preamp_db
    lines = [
        f"{profile.display} — {hp.target()}, preamp {correction.preamp_db:+.1f} dB, "
        f"band {profile.band_hz / 1000:.1f} kHz",
        "",
    ]
    for f, v in zip(freqs, db):
        bar = "#" * int(round(abs(v)))
        lines.append(f"  {f:8.0f} Hz  {v:+6.2f} dB  {'+' if v >= 0 else '-'}{bar}")
    return _envelope(
        "curve",
        {
            "profile": profile.name,
            "freqs_hz": freqs,
            "db": [round(float(v), 3) for v in db],
        },
        json_mode=args.json,
        lines=lines,
    )


def _cmd_presets(args) -> int:
    lines = ["crossfeed presets — each is (corner, crossfeed level), no channel blend:", ""]
    for name in hp.preset_names():
        p = hp.CROSSFEED_PRESETS[name]
        lines.append(f"  {name:<9} {p.fcut_hz:5.0f} Hz  {p.feed_db:4.1f} dB  delay {p.delay_ms:.2f} ms")
        lines.append(f"            {p.doc}")
    return _envelope(
        "presets",
        {n: hp.CROSSFEED_PRESETS[n].as_dict() for n in hp.preset_names()},
        json_mode=args.json,
        lines=lines,
    )


def _cmd_fetch(args) -> int:
    try:
        profile = hp.fetch_profile(args.model, transport=args.transport)
    except Exception as exc:  # noqa: BLE001 - network and catalogue both fail this way
        return _envelope(
            "fetch", None, errors=[{"code": "fetch_failed", "message": str(exc)}],
            json_mode=args.json,
        )
    return _envelope(
        "fetch",
        profile.as_dict(),
        json_mode=args.json,
        lines=[
            f"wrote {profile.name} → {profile.directory}",
            f"  {len(profile.parametric.filters)} bands, preamp "
            f"{profile.parametric.preamp_db:+.1f} dB, band {profile.band_hz / 1000:.1f} kHz",
        ],
    )


def _settings(args) -> hp.Settings:
    connection = args.connection
    if connection in (None, "auto"):
        # The render is the one command where a wrong guess writes a wrong file, so ask the OS.
        found = hp.detect()
        connection = found.connection if found is not None else None
    return hp.Settings(
        profile=args.profile,
        correction=not args.no_correction,
        crossfeed=args.crossfeed,
        externalize=args.externalize,
        band_hz=args.band,
        preamp_db=args.preamp,
        mode=args.mode,
        loudness=args.loudness,
        target_lufs=args.target_lufs,
        ceiling_db=args.ceiling,
        limiter=not args.no_limiter,
        bypass=args.bypass,
        connection=connection,
        usb_profile=args.usb_profile,
        anc=args.anc,
        accept_unmeasured=args.accept_unmeasured,
    )


def _cmd_render(args) -> int:
    settings = _settings(args)
    src = Path(args.source).expanduser()
    dst = Path(args.destination).expanduser()
    try:
        report = hp.render_file(src, dst, settings, sr=args.sample_rate, fmt=args.fmt)
    except (hp.ProfileError, hp.AutoEqError, hp.ExternalizeError, FileNotFoundError, ValueError) as exc:
        return _envelope(
            "render", None, errors=[{"code": "render_failed", "message": str(exc)}],
            json_mode=args.json,
        )

    data = report.as_dict()
    if args.report:
        Path(args.report).expanduser().write_text(json.dumps(data, indent=1) + "\n")

    ab_lines: list[str] = []
    ab_data = {}
    if args.ab:
        ab_dir = Path(args.ab).expanduser()
        ab_dir.mkdir(parents=True, exist_ok=True)
        stem = src.stem
        raw = ab_dir / f"{stem} (raw){src.suffix}"
        raw_report = hp.render_file(
            src, raw, hp.Settings(profile=args.profile, bypass=True), fmt=args.fmt
        )
        ab_data = {
            "processed": str(dst),
            "raw": str(raw),
            "raw_bit_identical_to_source": raw_report.bypass_bit_identical,
            "source_sha256": raw_report.digest_in,
        }
        ab_lines = [
            "",
            "A/B pair:",
            f"  {dst}   corrected",
            f"  {raw}   raw (byte-identical copy of the source: "
            f"{'yes' if raw_report.bypass_bit_identical else 'NO'})",
        ]

    if args.json:
        payload = dict(data)
        if ab_data:
            payload["ab"] = ab_data
        return _envelope("render", payload, warnings=data.get("warnings"), json_mode=True)

    lv = data["levels"]
    prof = data["profile"]
    lines = [
        f"{prof['display']}  [{prof['name']}]  →  {dst.name}",
        f"  transport {prof['transport']}, band {prof['band_applied_hz'] / 1000:.1f} kHz, "
        f"anc {prof['anc']}",
        f"  correction for {_conn_line(prof.get('connection_resolution'))}",
        "",
        f"  loudness   {_fmt(lv['lufs_in'])} → {_fmt(lv['lufs_out'])} LUFS",
        f"  true peak  {lv['true_peak_in']:+.2f} → {lv['true_peak_out']:+.2f} dBTP "
        f"(ceiling {lv['ceiling_db']:+.1f})",
        f"  gain       {lv['gain_db']:+.2f} dB re-pin"
        + (f", limiter {lv['limiter_gr_db']:+.2f} dB" if lv["limiter"] else ""),
        f"  headroom   {lv['headroom_in_db']:+.2f} dB available, "
        f"{lv['headroom_used_db']:+.2f} dB consumed by the correction",
    ]
    if data.get("correction") and data["correction"].get("enabled"):
        c = data["correction"]
        if c.get("mode") == "biquad":
            lines.append(
                f"  correction {c['filters_applied']} bands, max boost {c['max_boost_db']:+.2f} dB "
                f"at {c['max_boost_hz']:.0f} Hz"
            )
        else:
            lines.append(f"  correction FIR {c['taps']} taps ({c['native_sr']} Hz)")
    if data.get("crossfeed") and data["crossfeed"].get("enabled"):
        cf = data["crossfeed"]
        lines.append(
            f"  crossfeed  {cf['preset']} {cf['fcut_hz']:.0f} Hz {cf['crossfeed_db']:.1f} dB — "
            f"far ear {cf['ild_db']['100Hz']:+.1f} dB at 100 Hz, {cf['ild_db']['4000Hz']:+.1f} dB "
            f"at 4 kHz"
        )
    if data.get("externalize") and data["externalize"].get("enabled"):
        e = data["externalize"]
        lines.append(f"  binaural   {e['name']} ({e['licence']}), ITD {e['itd_ms']:.2f} ms")
    for w in data.get("warnings", []):
        lines.append(f"  ! {w}")
    lines += ab_lines
    lines += ["", f"  digest {data['digest_out'][:16]}"]
    return _envelope("render", data, warnings=data.get("warnings"), lines=lines)


def _fmt(v) -> str:
    return "  n/a" if v is None else f"{v:+.2f}"


def _conn_line(res) -> str:
    """One line saying what the correction is a measurement of. Never silently 'fine'."""
    if not res:
        return "an unspecified configuration (no resolution recorded)"
    if res["basis"] == "measured":
        return f"{res['measured_in']} (measured)"
    if res["basis"] == "assumed":
        return (
            f"{res['used_for'] or 'an unspecified connection'} — ASSUMED from a measurement over "
            f"{res['measured_in']}"
        )
    return f"{res['requested'] or 'this connection'} — NOT MEASURED"


def _cmd_detect(args) -> int:
    found = hp.detect()
    if found is None:
        return _envelope(
            "detect", None,
            errors=[{"code": "detect_unavailable", "message":
                     "this machine cannot be asked which transport the output is on; pass "
                     "--connection bluetooth|usb-c|analog-3.5mm to the render command instead"}],
            json_mode=args.json,
        )
    lines = [
        f"default output  {found.device_name}",
        f"  transport     {found.transport}",
        f"  connection    {found.connection or 'not a headphone path'}",
    ]
    if found.note:
        lines.append(f"  ! {found.note}")
    lines += [
        "",
        "This is what the OS reports. It cannot see which of the earcup's USB profiles is",
        "selected — Apple's own instructions are to press the system button and read the",
        "fuel-gauge lights. Pass that to a render with --usb-profile.",
    ]
    return _envelope("detect", found.as_dict(), json_mode=args.json, lines=lines)


def _add_connection_args(p, *, detect_default: bool) -> None:
    """The connection flags, identical on every command that resolves a curve.

    ``--connection auto`` asks the OS; ``--connection`` omitted on ``render`` also asks the OS,
    because the render is the one command where being wrong produces a wrong file. Omitting it on
    ``show`` does not: there the answer is printed, not applied.
    """
    p.add_argument(
        "--connection", default=("auto" if detect_default else None), metavar="PATH",
        help="bluetooth | usb-c | analog-3.5mm | auto (ask the OS). "
             "Omitted means 'not stated', which the resolver treats as an assumption.",
    )
    p.add_argument("--usb-profile", default=None, metavar="NAME",
                   help="the earcup's USB DSP profile (beats-signature|entertainment|conversation); "
                        "the host cannot read it, so it has to be said")
    p.add_argument("--anc", default=None, metavar="STATE",
                   help="your noise-cancelling state (on|off|transparency|unstated)")
    p.add_argument("--accept-unmeasured", action="store_true",
                   help="apply the nearest curve where none exists for this path, and say so")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="djset headphones", description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="models this repo ships a measured curve for")
    p_list.set_defaults(fn=_cmd_list)

    p_show = sub.add_parser("show", help="one model's bands, preamp, band and what survives")
    p_show.add_argument("model", metavar="MODEL")
    p_show.add_argument("--sample-rate", type=int, default=44100)
    _add_connection_args(p_show, detect_default=False)
    p_show.set_defaults(fn=_cmd_show)

    p_det = sub.add_parser("detect", help="which signal path the default output is on, per the OS")
    p_det.set_defaults(fn=_cmd_detect)

    p_curve = sub.add_parser("curve", help="the response in dB at chosen frequencies")
    p_curve.add_argument("model", metavar="MODEL")
    p_curve.add_argument("--freqs", default=None, help="comma-separated Hz (default: octave-ish)")
    p_curve.add_argument("--sample-rate", type=int, default=44100)
    p_curve.set_defaults(fn=_cmd_curve)

    p_pre = sub.add_parser("presets", help="the crossfeed designs, with their real parameters")
    p_pre.set_defaults(fn=_cmd_presets)

    p_fetch = sub.add_parser("fetch", help="download an AutoEq measurement into your profile dir")
    p_fetch.add_argument("model", metavar="MODEL")
    p_fetch.add_argument("--transport", default="wired", choices=sorted(hp.TRANSPORT_BANDS))
    p_fetch.set_defaults(fn=_cmd_fetch)

    p_render = sub.add_parser("render", help="apply a profile to a file and report what it measured")
    p_render.add_argument("source", metavar="IN")
    p_render.add_argument("destination", metavar="OUT")
    p_render.add_argument("--profile", "-p", default=hp.DEFAULT_PROFILE, metavar="PROFILE")
    p_render.add_argument("--crossfeed", default="bs2b", help="preset name, or 'off'")
    p_render.add_argument("--externalize", default=None, metavar="BRIR",
                          help=".sofa file or BRIR directory (off by default)")
    p_render.add_argument("--band", type=float, default=None, metavar="HZ",
                          help="override the profile's usable band")
    p_render.add_argument("--preamp", type=float, default=None, metavar="DB")
    p_render.add_argument("--mode", default="biquad", choices=("biquad", "fir"))
    p_render.add_argument("--loudness", default="match", choices=("match", "target", "none"))
    p_render.add_argument("--target-lufs", type=float, default=-13.0)
    p_render.add_argument("--ceiling", type=float, default=-1.0, metavar="DBTP")
    p_render.add_argument("--no-limiter", action="store_true")
    p_render.add_argument("--no-correction", action="store_true", help="crossfeed only")
    p_render.add_argument("--bypass", action="store_true",
                          help="the control arm: copy the file, apply nothing")
    p_render.add_argument("--ab", default=None, metavar="DIR",
                          help="also write the raw control arm into DIR")
    p_render.add_argument("--fmt", default="wav24", help="wav24 (default), wav32f, m4a …")
    p_render.add_argument("--sample-rate", type=int, default=None)
    p_render.add_argument("--report", default=None, metavar="JSON", help="write the report here")
    _add_connection_args(p_render, detect_default=True)
    p_render.set_defaults(fn=_cmd_render)

    args = ap.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    raise SystemExit(main())
