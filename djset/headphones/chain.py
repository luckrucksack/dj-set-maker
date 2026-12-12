"""The engine: profile in, audio out, numbers alongside.

Three stages, each independently switchable, in a fixed order:

``correction`` → ``crossfeed`` → ``externalize``

The order is not load-bearing mathematically — all three are linear and time-invariant, so the
composite response is the same in any order — it is load-bearing for the report, which can then
say what each stage did on its own. The one ordering decision that *does* matter is that
externalization is last and 100% wet: it replaces the direct path, so nothing may be summed after
it.

This module is a library. It takes numpy arrays and returns numpy arrays; it opens no files
except the ones a profile names, writes nothing, prints nothing, and knows nothing about a
command line. That is deliberate: the same object is the core of the standalone Mac app, and a
library with CLI habits baked in is a library that has to be forked to be reused.

**The bypass is real, not nominal.** ``Settings(bypass=True)`` returns the input array itself —
not a copy with a 0 dB gain applied, which would be the same thing until the day somebody adds a
rounding step. The test asserts ``out is x`` and that the digest is unchanged; the file-level A/B
additionally proves the written bypass file is byte-identical to the source.
"""

from __future__ import annotations

import math
import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np

from djset.core.units import db_to_gain
from djset.mix.dsp import limit, true_peak_db

from .crossfeed import PRESETS, Crossfeed
from .externalize import ExternalizeError, Externalizer, load_brir
from .filters import Correction, FIRCorrection, cascade_db, design_correction, fir_correction
from .modes import Assumed, Unmeasured, resolve
from .profiles import HeadphoneProfile, ProfileError, load_profile
from .report import HeadphoneReport, LevelReport, StageReport, audio_digest, clipped_samples, levels

__all__ = [
    "HeadphoneChain",
    "HeadphoneResult",
    "Settings",
    "render",
    "render_file",
]

#: Sample rates the correction is designed for at the moment a stage is prepared. Nothing is
#: hard-coded to 44.1 kHz: a 22 kHz preview gets a 22 kHz filter set, because that is the rate
#: it is actually played at.
DEFAULT_SR = 44100


@dataclass(frozen=True)
class Settings:
    """What to apply. Every field is a decision a caller can make, and none of them is hidden."""

    profile: str = "beats-studio-pro"
    correction: bool = True
    #: ``None`` or ``"off"`` disables it. The default is the mildest published Bauer setting.
    crossfeed: str | None = "bs2b"
    #: Path to a .sofa file or a BRIR directory. ``None`` means no externalization — the default,
    #: because a generic HRTF is wrong for half of listeners.
    externalize: str | None = None
    #: Override the profile's usable band (Hz).
    band_hz: float | None = None
    #: Override AutoEq's preamp (dB).
    preamp_db: float | None = None
    #: ``biquad`` (real-time friendly, minimum phase) or ``fir`` (AutoEq's own impulse response).
    mode: str = "biquad"
    #: ``match`` re-pins to the *input's* loudness so an A/B is fair; ``target`` pins to
    #: ``target_lufs``; ``none`` applies no gain at all (used to prove the chain is transparent).
    loudness: str = "match"
    target_lufs: float = -13.0
    ceiling_db: float = -1.0
    limiter: bool = True
    max_gr_db: float = 3.0
    #: Return the input untouched. The A/B's control arm.
    bypass: bool = False
    #: Which signal path the listener is on: ``bluetooth``, ``usb-c``, ``analog-3.5mm``, or
    #: ``None`` for "not stated". This is not decoration — see :mod:`.modes`. A curve measured over
    #: Bluetooth is not a measurement of the USB-C path, and the resolver refuses to pretend it is.
    connection: str | None = None
    #: The DSP profile selected on the earcup, where the device has them. The host cannot read
    #: this; it is a question for the person wearing the headphones.
    usb_profile: str | None = None
    #: The listener's noise-cancelling state, when they know it. A curve of a different ANC state
    #: is a stand-in, not a measurement.
    anc: str | None = None
    #: Apply the nearest curve for a connection nobody has measured, and say so in the report.
    #: Off by default: the honest default for "I have no measurement of this" is to stop.
    accept_unmeasured: bool = False

    def __post_init__(self) -> None:
        if self.mode not in ("biquad", "fir"):
            raise ValueError(f"mode must be 'biquad' or 'fir', got {self.mode!r}")
        if self.loudness not in ("match", "target", "none"):
            raise ValueError(
                f"loudness must be 'match', 'target' or 'none', got {self.loudness!r}"
            )
        if self.crossfeed not in (None, "off", *PRESETS):
            raise ValueError(
                f"unknown crossfeed preset {self.crossfeed!r}; choose from "
                f"{', '.join(PRESETS)} or 'off'"
            )
        if not -6.0 <= self.ceiling_db <= -0.1:
            raise ValueError(f"ceiling_db {self.ceiling_db} is outside -6.0..-0.1")

    @property
    def crossfeed_preset(self) -> str | None:
        if self.crossfeed in (None, "off"):
            return None
        return self.crossfeed


@dataclass
class HeadphoneResult:
    audio: np.ndarray
    report: HeadphoneReport


class HeadphoneChain:
    """The three stages, prepared for one sample rate and one channel count."""

    def __init__(self, settings: Settings, *, profile: HeadphoneProfile | None = None) -> None:
        self.settings = settings
        self.profile = profile
        self.sr = DEFAULT_SR
        self.channels = 2
        self.correction: Correction | None = None
        self.fir: FIRCorrection | None = None
        self.crossfeed: Crossfeed | None = None
        self.externalizer: Externalizer | None = None
        self.notes: list[str] = []
        #: What the resolver concluded about this device on this connection. ``Measured``,
        #: ``Assumed`` or ``Unmeasured`` — see :mod:`.modes`.
        self.resolution = None
        self._zi: np.ndarray | None = None
        self._prepared = False

    # ------------------------------------------------------------------ setup
    @property
    def whole_buffer(self) -> bool:
        """A FIR convolution or a BRIR has to see the whole file; biquads do not."""
        return self.settings.mode == "fir" or self.settings.externalize is not None

    def prepare(self, sr: int, channels: int = 2) -> "HeadphoneChain":
        self.sr = int(sr)
        self.channels = int(channels)
        self.notes = []
        if self.profile is None:
            self.profile = load_profile(self.settings.profile)
        prof = self.profile

        try:
            from .catalogue import dominant_target

            common = dominant_target()
        except Exception:  # noqa: BLE001 - a note is never worth failing a render over
            common = ""
        if prof.target and common and prof.target != common:
            self.notes.append(
                f"measured against {prof.target} on {prof.rig or 'an unstated rig'}, not the "
                f"{common} target the other entries use — a different rig and target put these "
                f"band gains on a different scale, so do not compare them with the rest of the "
                f"catalogue."
            )
        if prof.anc in ("unverified", "unstated") and prof.transport.startswith("bluetooth"):
            self.notes.append(
                f"ANC state {prof.anc}: the measurement does not say whether this curve was taken "
                f"with noise cancelling on or off, and the two are different filters. Applying it "
                f"anyway — but this is the one assumption in this render worth checking."
            )
        # Which configuration are we correcting for? Resolved before a filter is built, because an
        # unmeasured connection has no curve to build and the answer has to come from the data
        # rather than from a comment asking people to be careful.
        resolution = resolve(
            prof,
            self.settings.connection,
            anc=self.settings.anc,
            usb_profile=self.settings.usb_profile,
            accept_unmeasured=self.settings.accept_unmeasured,
        )
        self.resolution = resolution
        if isinstance(resolution, Unmeasured):
            if self.settings.correction:
                raise ProfileError(
                    f"no measured correction for {prof.display} over "
                    f"{self.settings.connection or 'this configuration'}. {resolution.reason} "
                    f"Pass accept_unmeasured (CLI: --accept-unmeasured) to apply the nearest curve "
                    f"anyway — the report will then say that is what it did, and it will not claim "
                    f"a measurement."
                )
            self.notes.append(
                f"no correction applied and none available: {resolution.reason}"
            )
        elif isinstance(resolution, Assumed):
            self.notes.append(
                f"this correction is an assumption, not a measurement of your configuration: "
                f"measured over {resolution.measured_in}, applied for "
                f"{resolution.used_for or 'an unspecified connection'}. {resolution.reason}"
            )

        band = float(self.settings.band_hz if self.settings.band_hz is not None else prof.band_hz)
        if self.settings.band_hz is not None and self.settings.band_hz > prof.band_hz:
            self.notes.append(
                f"band raised to {band:g} Hz by the caller, above the profile's {prof.band_hz:g} Hz "
                f"({prof.transport}): correcting content the link may not carry"
            )

        if self.settings.correction:
            if self.settings.mode == "fir":
                if prof.fir_path is None:
                    raise ProfileError(
                        f"profile {prof.name!r} has no impulse response, so mode='fir' cannot "
                        f"run. Use mode='biquad', or fetch the FIR with `djset headphones fetch`."
                    )
                from .autoeq import read_fir

                ir, native = read_fir(prof.fir_path)
                self.fir = fir_correction(ir, native, self.sr, source=str(prof.fir_path))
                if self.fir.resampled:
                    self.notes.append(
                        f"impulse response resampled {self.fir.native_sr} Hz → {self.sr} Hz"
                    )
            else:
                self.correction = design_correction(
                    prof.parametric,
                    self.sr,
                    band_hz=band,
                    preamp_db=self.settings.preamp_db,
                    label=f"{prof.name}: ",
                )
                self.notes.extend(self.correction.notes)
                for spec, why in self.correction.dropped:
                    self.notes.append(f"dropped {spec.kind}@{spec.fc:g}Hz — {why}")

        preset = self.settings.crossfeed_preset
        if preset is not None:
            self.crossfeed = Crossfeed(preset)
            self.crossfeed.prepare(self.sr, self.channels)

        if self.settings.externalize is not None:
            brir = load_brir(self.settings.externalize, sr=self.sr)
            self.externalizer = Externalizer(brir)
            self.externalizer.prepare(self.sr, self.channels)
            self.notes.append(
                f"externalizing with {brir.name} ({brir.licence}, ITD {brir.itd_ms():.2f} ms)"
            )

        if self.correction is not None and self.correction.sos is not None:
            self._zi = np.zeros(
                (self.correction.sos.shape[0], 2, self.channels), dtype=np.float64
            )
        self._prepared = True
        return self

    # ------------------------------------------------------------------ DSP
    def process(self, x: np.ndarray) -> np.ndarray:
        """Apply the enabled stages. Returns float32 with the input's frame count."""
        if not self._prepared:
            raise RuntimeError("call prepare(sr, channels) before process()")
        y = np.asarray(x, dtype=np.float32)
        if y.ndim == 1:
            y = y[:, None]
        if y.shape[1] != self.channels:
            raise ValueError(f"expected {self.channels} channels, got {y.shape[1]}")
        n = y.shape[0]
        if n == 0:
            return y.copy()

        if self.correction is not None and self.correction.sos is not None:
            from scipy.signal import sosfilt

            filtered, self._zi = sosfilt(
                self.correction.sos, y.astype(np.float64), axis=0, zi=self._zi
            )
            y = np.asarray(filtered, dtype=np.float32)
            pre = self.correction.preamp_db
            if pre != 0.0:
                y = (y * np.float32(db_to_gain(pre))).astype(np.float32)
        elif self.fir is not None:
            from scipy.signal import fftconvolve

            channels = []
            for ch in range(y.shape[1]):
                conv = fftconvolve(y[:, ch].astype(np.float64), self.fir.ir)[:n]
                channels.append(conv)
            y = np.stack(channels, axis=1).astype(np.float32)
            pre = self.profile.parametric.preamp_db if self.profile else 0.0
            if self.settings.preamp_db is not None:
                pre = self.settings.preamp_db
            if pre != 0.0:
                y = (y * np.float32(db_to_gain(pre))).astype(np.float32)

        if self.crossfeed is not None:
            y = self.crossfeed.process(y)

        if self.externalizer is not None:
            y = self.externalizer.process(y)

        if y.shape[0] != n:  # pragma: no cover - a correction is not a reverb
            y = y[:n]
        return np.ascontiguousarray(y, dtype=np.float32)

    def tail_frames(self) -> int:
        """Frames of ring-out the stages owe after the input ends."""
        tail = 0
        if self.fir is not None:
            tail += self.fir.tail_frames()
        if self.externalizer is not None:
            tail += self.externalizer.tail_frames()
        return tail

    # ------------------------------------------------------------------ report pieces
    def correction_report(self) -> dict | None:
        if not self.settings.correction:
            return {"enabled": False}
        if self.fir is not None:
            return {"enabled": True, "mode": "fir", **self.fir.as_dict()}
        if self.correction is None:
            return None
        return {"enabled": True, "mode": "biquad", **self.correction.as_dict()}

    def crossfeed_report(self) -> dict | None:
        if self.crossfeed is None:
            return {"enabled": False}
        cf = self.crossfeed
        probe = (100.0, 1000.0, 4000.0)
        resp = cf.response(probe)
        out = {"enabled": True, **cf.preset.as_dict()}
        out["ild_db"] = {
            f"{hz:g}Hz": round(float(v), 2) for hz, v in zip(probe, resp["ild"])
        }
        out["mono_curve_db"] = {
            f"{hz:g}Hz": round(float(v), 2) for hz, v in zip(probe, resp["mono"])
        }
        return out

    def externalize_report(self) -> dict | None:
        if self.externalizer is None:
            return {"enabled": False}
        return {"enabled": True, **self.externalizer.as_dict()}


# --------------------------------------------------------------------------- render
def _as_stereo(x: np.ndarray) -> np.ndarray:
    a = np.asarray(x, dtype=np.float32)
    if a.ndim == 1:
        a = a[:, None]
    if a.ndim != 2:
        raise ValueError(f"audio must be 1-D or 2-D, got shape {a.shape}")
    if not np.all(np.isfinite(a)):
        raise ValueError("input contains NaN or inf; every stage would spread it")
    return a


def render(
    audio: np.ndarray,
    sr: int,
    settings: Settings,
    *,
    profile: HeadphoneProfile | None = None,
) -> HeadphoneResult:
    """Apply ``settings`` to ``audio`` and report what happened, in numbers.

    The re-pin is explicit rather than assumed: after the correction and the crossfeed, the
    material is measured, brought back to a stated loudness, and held under the true-peak
    ceiling. A correction that wanted more peak headroom than the material had is *reported*
    (``over_boost``) and handled — never left to clip.
    """
    x = _as_stereo(audio)
    sr = int(sr)
    digest_in = audio_digest(x)

    if settings.bypass:
        lvl = levels(x, sr)
        report = HeadphoneReport(
            profile={"name": settings.profile, "bypass": True},
            correction=None,
            crossfeed=None,
            externalize=None,
            levels=LevelReport(
                lufs_in=lvl["lufs"],
                lufs_out=lvl["lufs"],
                lufs_target=None,
                true_peak_in=lvl["true_peak_db"],
                true_peak_out=lvl["true_peak_db"],
                sample_peak_out=lvl["sample_peak_db"],
                gain_db=0.0,
                limiter_gr_db=0.0,
                limiter=False,
                ceiling_db=settings.ceiling_db,
                headroom_in_db=settings.ceiling_db - lvl["true_peak_db"],
                headroom_used_db=0.0,
                pre_limit_clip=lvl["clipped"],
                clipped_out=lvl["clipped"],
            ),
            warnings=(),
            bypass=True,
            bypass_bit_identical=True,
            sr=sr,
            frames=int(x.shape[0]),
            duration_s=x.shape[0] / sr,
            digest_in=digest_in,
            digest_out=digest_in,
        )
        return HeadphoneResult(x, report)

    profile = profile or load_profile(settings.profile)
    chain = HeadphoneChain(settings, profile=profile).prepare(sr, x.shape[1])

    y = chain.process(x)

    lvl_in = levels(x, sr)
    lvl_processed = levels(y, sr)
    headroom_in = settings.ceiling_db - lvl_in["true_peak_db"]
    headroom_used = lvl_processed["true_peak_db"] - lvl_in["true_peak_db"]
    pre_limit_clip = clipped_samples(y)

    warnings: list[str] = list(chain.notes)

    # ---------------------------------------------------------------- re-pin
    gain_db = 0.0
    if settings.loudness != "none" and lvl_processed["lufs"] is not None:
        if settings.loudness == "match" and lvl_in["lufs"] is not None:
            gain_db = float(lvl_in["lufs"]) - float(lvl_processed["lufs"])
        elif settings.loudness == "target":
            gain_db = float(settings.target_lufs) - float(lvl_processed["lufs"])
    out = y if gain_db == 0.0 else (y * np.float32(db_to_gain(gain_db))).astype(np.float32)

    tp_after = lvl_processed["true_peak_db"] + gain_db
    limiter_used = False
    gr_db = 0.0
    if tp_after > settings.ceiling_db + 1e-6:
        if settings.limiter:
            result = limit(out, sr, ceiling_db=settings.ceiling_db)
            out = np.asarray(result.audio, dtype=np.float32)
            gr_db = float(result.gain_reduction_db)
            tp_after = float(result.true_peak_db)
            limiter_used = True
            warnings.append(
                f"limiter engaged: {abs(gr_db):.2f} dB of gain reduction to hold "
                f"{settings.ceiling_db:.1f} dBTP"
            )
            if abs(gr_db) > settings.max_gr_db:
                warnings.append(
                    f"the correction needed {abs(gr_db):.2f} dB of gain reduction, over the "
                    f"{settings.max_gr_db:.1f} dB this render allows — the material is too hot "
                    f"for this profile at this loudness"
                )
        else:
            trim = settings.ceiling_db - tp_after
            out = (out * np.float32(db_to_gain(trim))).astype(np.float32)
            gain_db += trim
            tp_after = settings.ceiling_db
            warnings.append(
                f"limiter off: trimmed {abs(trim):.2f} dB to hold {settings.ceiling_db:.1f} dBTP"
            )

    if headroom_used > headroom_in + 0.05:
        warnings.append(
            f"over-boost: the correction consumed {headroom_used:.2f} dB of peak headroom and "
            f"only {headroom_in:.2f} dB was available (largest boost "
            f"{chain.correction.max_boost_db:+.2f} dB at {chain.correction.max_boost_hz:.0f} Hz)"
            if chain.correction is not None
            else f"over-boost: the correction consumed {headroom_used:.2f} dB of peak headroom "
            f"and only {headroom_in:.2f} dB was available"
        )
    if pre_limit_clip:
        warnings.append(
            f"{pre_limit_clip} samples passed full scale inside the correction; the re-pin and "
            f"the limiter brought them back, but this material is hot for this profile"
        )

    lvl_out = levels(out, sr, true_peak=tp_after)
    if (
        settings.loudness == "target"
        and lvl_out["lufs"] is not None
        and abs(lvl_out["lufs"] - settings.target_lufs) > 0.5
    ):
        warnings.append(
            f"loudness shortfall: {lvl_out['lufs']:.1f} LUFS against a "
            f"{settings.target_lufs:.1f} LUFS target — the ceiling stopped it, not the gain"
        )

    stages = _stage_reports(x, y, chain, sr)

    level_report = LevelReport(
        lufs_in=lvl_in["lufs"],
        lufs_out=lvl_out["lufs"],
        lufs_target=(
            settings.target_lufs if settings.loudness == "target" else lvl_in["lufs"]
        ),
        true_peak_in=lvl_in["true_peak_db"],
        true_peak_out=lvl_out["true_peak_db"],
        sample_peak_out=lvl_out["sample_peak_db"],
        gain_db=gain_db,
        limiter_gr_db=gr_db,
        limiter=limiter_used,
        ceiling_db=settings.ceiling_db,
        headroom_in_db=headroom_in,
        headroom_used_db=headroom_used,
        pre_limit_clip=pre_limit_clip,
        clipped_out=lvl_out["clipped"],
    )

    report = HeadphoneReport(
        profile={**profile.as_dict(), "band_applied_hz": round(
            float(settings.band_hz if settings.band_hz is not None else profile.band_hz), 1),
            "connection_resolution": chain.resolution.as_dict() if chain.resolution else None},
        correction=chain.correction_report(),
        crossfeed=chain.crossfeed_report(),
        externalize=chain.externalize_report(),
        levels=level_report,
        stages=tuple(stages),
        warnings=tuple(warnings),
        bypass=False,
        sr=sr,
        frames=int(out.shape[0]),
        duration_s=out.shape[0] / sr,
        digest_in=digest_in,
        digest_out=audio_digest(out),
    )
    return HeadphoneResult(out, report)


def _stage_reports(x: np.ndarray, y: np.ndarray, chain: HeadphoneChain, sr: int) -> list[StageReport]:
    """Each stage measured on its own: what it did, not what the whole chain did."""
    reports: list[StageReport] = []
    prev = x
    cursor = x
    if chain.correction is not None or chain.fir is not None:
        sub = HeadphoneChain(
            replace(chain.settings, crossfeed=None, externalize=None), profile=chain.profile
        ).prepare(sr, x.shape[1])
        cursor = sub.process(x)
        reports.append(_stage("correction", prev, cursor))
        prev = cursor
    if chain.crossfeed is not None:
        sub = HeadphoneChain(
            replace(chain.settings, correction=False, externalize=None), profile=chain.profile
        ).prepare(sr, x.shape[1])
        assert sub.crossfeed is not None
        # Crossfeed on its own, applied to the corrected signal, so the change is attributable.
        cursor = sub.crossfeed.process(prev)
        reports.append(_stage("crossfeed", prev, cursor))
        prev = cursor
    if chain.externalizer is not None:
        sub = HeadphoneChain(
            replace(chain.settings, correction=False, crossfeed=None), profile=chain.profile
        ).prepare(sr, x.shape[1])
        assert sub.externalizer is not None
        cursor = sub.externalizer.process(prev)
        reports.append(_stage("externalize", prev, cursor))
    return reports


def _stage(name: str, before: np.ndarray, after: np.ndarray) -> StageReport:
    def peak(a: np.ndarray) -> float:
        return 20.0 * math.log10(max(float(np.max(np.abs(a))), 1e-9)) if a.size else -180.0

    def rms(a: np.ndarray) -> float:
        return 10.0 * math.log10(max(float(np.mean(np.square(a, dtype=np.float64))), 1e-18)) \
            if a.size else -180.0

    return StageReport(
        name=name,
        peak_db=peak(after),
        rms_db=rms(after),
        change_db=rms(after) - rms(before),
    )


# --------------------------------------------------------------------------- file path
def render_file(
    src: str | Path,
    dst: str | Path,
    settings: Settings,
    *,
    sr: int | None = None,
    fmt: str = "wav24",
    block_frames: int = 65536,
) -> HeadphoneReport:
    """Decode ``src``, render, write ``dst`` through the repo's export path, read it back.

    A bypass is a **file copy**, not a re-encode: the A/B control arm has to be the unprocessed
    file byte for byte, or the comparison is measuring the encoder. The report carries both
    sha256 digests and ``bypass_bit_identical`` is set from the actual comparison.
    """
    import hashlib

    import soundfile as sf

    from djset.decode import _probe_sr, decode_audio
    from djset.effects.engine import write_audio

    source = Path(src).expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"no such audio file: {source}")
    out_path = Path(dst).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if settings.bypass:
        # A bypass is a copy, so it keeps the source's container. Writing an m4a's bytes into a
        # file called .wav would produce a file that only some players read, which is the sort of
        # thing that makes an A/B quietly invalid.
        if out_path.suffix.lower() != source.suffix.lower():
            raise ValueError(
                f"a bypass copy keeps the source's format: {source.suffix!r} in, "
                f"{out_path.suffix!r} out. Name the output {source.stem}{source.suffix}."
            )
        shutil.copyfile(source, out_path)
        same = _sha256(source) == _sha256(out_path)
        # Measure by decoding, not by soundfile: an m4a copy is not a WAV and libsndfile will not
        # open it, while the ffmpeg path the rest of the pipeline uses will.
        read_sr = int(sr) if sr else (_probe_sr(out_path) or DEFAULT_SR)
        data = decode_audio(out_path, read_sr, channels=2)
        lvl = levels(data, read_sr)
        report = HeadphoneReport(
            profile={"name": settings.profile, "bypass": True},
            correction=None,
            crossfeed=None,
            externalize=None,
            levels=LevelReport(
                lufs_in=lvl["lufs"], lufs_out=lvl["lufs"], lufs_target=None,
                true_peak_in=lvl["true_peak_db"], true_peak_out=lvl["true_peak_db"],
                sample_peak_out=lvl["sample_peak_db"], gain_db=0.0, limiter_gr_db=0.0,
                limiter=False, ceiling_db=settings.ceiling_db,
                headroom_in_db=settings.ceiling_db - lvl["true_peak_db"],
                headroom_used_db=0.0, pre_limit_clip=lvl["clipped"], clipped_out=lvl["clipped"],
            ),
            bypass=True,
            bypass_bit_identical=same,
            sr=read_sr,
            frames=int(data.shape[0]),
            duration_s=data.shape[0] / read_sr,
            digest_in=_sha256(source),
            digest_out=_sha256(out_path),
            source=str(source),
            output=str(out_path),
        )
        return report

    rate = int(sr) if sr else (_probe_sr(source) or DEFAULT_SR)
    audio = decode_audio(source, rate, channels=2)
    result = render(audio, rate, settings)
    write_audio(result.audio, rate, out_path, fmt=fmt, project_id=f"hp-{settings.profile}")

    read_back, read_sr = sf.read(str(out_path), dtype="float32", always_2d=True)
    verified = levels(read_back, read_sr)
    report = replace(
        result.report,
        source=str(source),
        output=str(out_path),
        warnings=result.report.warnings
        + (
            f"read back: {verified['lufs']:.2f} LUFS, {verified['true_peak_db']:.2f} dBTP, "
            f"{verified['clipped']} clipped samples",
        ),
    )
    return report


def _sha256(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
