"""Connection modes: one headphone is not one filter when it has three different signal paths.

A correction curve is a measurement of a *configuration*, not of a model. For most headphones the
configuration is obvious enough that nobody writes it down, and for one headphone here it is not:
the Beats Studio Pro does something different when it is plugged in by USB-C.

**What the sources say.** Apple Support, *Listen to lossless audio on Beats Studio Pro*: "Beats
Studio Pro have a built-in digital-to-analog converter (DAC), so you can listen to lossless audio
when your headphones are connected to a device with a USB-C cable or 3.5 mm audio cable." Apple
Support, *Switch between EQ-optimized sound profiles*: "When using USB audio with Beats Studio Pro,
you can select between three distinct built-in sound profiles to better match your source audio …
you can use the system button on the right earcup to switch between three EQ-optimized sound
profiles: Beats Signature, Entertainment, and Conversation." SoundGuys, independently: "Though the
Bluetooth and wired analog connections don't offer many special features, users who take advantage
of the USB-C cable and listen to audio decoded within the headphones can try three additional EQ
presets by tapping the system button to cycle through them."

So over USB-C the headphones run their own DAC and one of three DSP profiles, chosen on the earcup
and downstream of anything a player sends. The response is a different curve from the Bluetooth one,
and different again depending on which of the three is selected. A single per-device correction is
wrong in two of the three connections.

**We have no measurement of those two.** Not "none yet, here is an estimate" — none, and the
catalogue says so per connection with the reason attached. This module's job is to make that
impossible to overlook: :func:`resolve` returns one of three types, and only two of them carry a
curve.

* :class:`Measured` — a measurement of the configuration you named.
* :class:`Assumed` — a measurement of a *different* configuration, used as a stand-in, with the
  configuration it was actually measured in carried in the value. Never a default; only produced
  when you asked for a connection this entry does not measure, or when you asked for none and the
  device is documented as connection-dependent.
* :class:`Unmeasured` — no curve. It carries the nearest curve under the name ``nearest`` and it
  has **no** ``profile`` attribute, so code that reaches for the bands of an unmeasured
  configuration fails at the line that does it rather than quietly applying the wrong curve.

That last property is the whole point. A comment saying "do not apply this over USB" is a wish; a
type where the attribute does not exist is a gate.

**Where the boundary is.** Detecting the connection needs the OS, and this is a library: it renders
audio and knows nothing about a command line. :func:`detect` is therefore best-effort and optional —
it reads ``kAudioDevicePropertyTransportType`` through ``system_profiler`` (the same CoreAudio
property, exposed as ``coreaudio_device_transport``), which is enough to tell Bluetooth from USB from
the 3.5 mm jack. The three USB EQ profiles are **not** readable by the host at all: Apple's own
instructions are to press the system button on the earcup and read the fuel-gauge lights. So that
one is a user-set toggle, the app must ask, and nothing here may guess it. When detection is
unavailable the caller passes the connection in, and the resolution says the connection came from
the caller rather than from the machine.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from typing import Any, ClassVar

__all__ = [
    "CONNECTIONS",
    "UNSTATED",
    "Assumed",
    "Detected",
    "Measured",
    "Resolution",
    "Unmeasured",
    "connection_from_transport",
    "describe",
    "detect",
    "normalise_connection",
    "resolve",
]

#: The signal paths this module distinguishes. ``UNSTATED`` is not one of them: it is the absence of
#: the information, which is a different claim from any of the three.
CONNECTIONS = ("bluetooth", "usb-c", "analog-3.5mm")

#: What a catalogue entry says when the publisher does not record which path the sweep went over.
UNSTATED = "unstated"

_ALIASES = {
    "bt": "bluetooth",
    "bluetooth-aac": "bluetooth",
    "bluetooth-sbc": "bluetooth",
    "bluetooth-ldac": "bluetooth",
    "wireless": "bluetooth",
    "usb": "usb-c",
    "usbc": "usb-c",
    "usb-c": "usb-c",
    "3.5mm": "analog-3.5mm",
    "3.5": "analog-3.5mm",
    "analog": "analog-3.5mm",
    "analogue": "analog-3.5mm",
    "aux": "analog-3.5mm",
    "wired": "analog-3.5mm",
    "cable": "analog-3.5mm",
}


def normalise_connection(value: str | None) -> str | None:
    """Accept what a person types: ``usb``, ``3.5mm``, ``bt``, ``wired``. ``None`` stays ``None``.

    ``None`` is meaningful and distinct from ``UNSTATED``: it means the caller did not say, which is
    a question about their configuration rather than a fact about the measurement.
    """
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text or text in ("auto", "detect", "default"):
        return None
    if text == UNSTATED:
        return UNSTATED
    if text in CONNECTIONS:
        return text
    if text in _ALIASES:
        return _ALIASES[text]
    raise ValueError(
        f"unknown connection {value!r}; choose from {', '.join(CONNECTIONS)}, or omit it"
    )


# --------------------------------------------------------------------------- results
class Resolution:
    """Base of the three answers. ``basis`` is what the caller branches on."""

    basis: ClassVar[str] = ""

    def as_dict(self) -> dict:  # pragma: no cover - overridden
        raise NotImplementedError


@dataclass(frozen=True)
class Measured(Resolution):
    """The curve is a measurement of the configuration that was asked about."""

    basis: ClassVar[str] = "measured"

    profile: Any
    connection: str
    basis_note: str = ""
    requested: str | None = None
    usb_profile: str | None = None
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "basis": self.basis,
            "device": getattr(self.profile, "name", None),
            "measured_in": self.connection,
            "requested": self.requested,
            "usb_profile": self.usb_profile,
            "why": self.basis_note,
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class Assumed(Resolution):
    """A measurement of a *different* configuration, used as a stand-in. Carries which one."""

    basis: ClassVar[str] = "assumed"

    profile: Any
    measured_in: str
    used_for: str | None
    reason: str
    requested: str | None = None
    usb_profile: str | None = None
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "basis": self.basis,
            "device": getattr(self.profile, "name", None),
            "measured_in": self.measured_in,
            "used_for": self.used_for,
            "requested": self.requested,
            "usb_profile": self.usb_profile,
            "why": self.reason,
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class Unmeasured(Resolution):
    """No curve for this configuration. Deliberately has no ``profile`` attribute."""

    basis: ClassVar[str] = "unmeasured"

    device_id: str
    requested: str | None
    reason: str
    measured_in: str | None = None
    nearest: Any = None
    usb_profiles: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "basis": self.basis,
            "device": self.device_id,
            "requested": self.requested,
            "measured_in": self.measured_in,
            "why": self.reason,
            "nearest_not_applied": None if self.nearest is None else getattr(self.nearest, "name", None),
            "usb_profiles": list(self.usb_profiles),
        }


def describe(resolution: "Resolution | dict[str, Any] | None") -> str:
    """One sentence saying what the curve is a measurement *of*.

    This line is printed by the CLI and by the GUI, so it lives with the types it names rather
    than in either caller: two formatters for one fact is how a page starts claiming a
    measurement the catalogue does not have. The words are fixed — "measured on bluetooth",
    "ASSUMED — measured on bluetooth, not usb-c", "NOT MEASURED on usb-c" — and a caller that
    wants different emphasis changes the styling, not the sentence.

    Accepts a :class:`Resolution` or its ``as_dict()``; ``None`` means no resolution was
    recorded, which is itself worth saying out loud.
    """
    if resolution is None:
        return "an unspecified configuration (no resolution recorded)"
    data = resolution.as_dict() if isinstance(resolution, Resolution) else dict(resolution)
    basis = data.get("basis")
    if basis == "measured":
        return f"measured on {data.get('measured_in')}"
    if basis == "assumed":
        used = data.get("used_for") or "a stated connection"
        return f"ASSUMED — measured on {data.get('measured_in')}, not {used}"
    return f"NOT MEASURED on {data.get('requested') or 'this connection'}"


# --------------------------------------------------------------------------- resolution
def _table(profile: Any) -> dict[str, dict]:
    table = getattr(profile, "connections", None) or {}
    table = {str(k): dict(v or {}) for k, v in dict(table).items()}
    if not table:
        # A profile that says nothing about signal paths has not claimed that they are all the
        # same; it has simply not recorded which one it measured. Reading that silence as "nothing
        # was measured" would refuse to correct every hand-built and third-party profile, which is
        # both wrong and would teach people to bypass the check. ``unstated`` is the same reading
        # the shipped catalogue uses for the 26 devices whose sweep path nobody wrote down.
        return {
            UNSTATED: {
                "measured": True,
                "basis": "the profile does not record which signal path it was measured over",
            }
        }
    return table


def _anc_note(profile: Any, anc: str | None) -> str | None:
    """A mismatch between the ANC state asked about and the one measured is an assumption."""
    if anc is None:
        return None
    measured = str(getattr(profile, "anc", "unstated"))
    asked = str(anc).strip().lower()
    if asked == measured:
        return None
    return (
        f"you asked about ANC {asked!r} and the measurement records {measured!r}; noise cancelling "
        f"changes the response, so this curve is not a measurement of that configuration"
    )


def resolve(
    profile: Any,
    connection: str | None = None,
    *,
    anc: str | None = None,
    usb_profile: str | None = None,
    accept_unmeasured: bool = False,
    unstated_reason: str | None = None,
) -> Measured | Assumed | Unmeasured:
    """What do we actually have for this device on this connection?

    ``connection=None`` means the caller did not say. That is answered differently for the two
    kinds of device, and the difference is the honest one: a device whose entry records no
    connection at all gets :class:`Measured` with ``connection='unstated'`` (there is no
    configuration to compare against), while a device documented as connection-dependent gets
    :class:`Assumed`, because "you did not say" is then a real assumption and not a formality.

    ``accept_unmeasured=True`` converts an :class:`Unmeasured` into an :class:`Assumed`, which is
    how a caller says "apply the nearest thing anyway, I know what I am doing". It never produces
    a :class:`Measured`, so the report still cannot claim a measurement that does not exist.

    ``unstated_reason`` is for a caller that passed ``connection=None`` for a reason of its own —
    the console asks macOS and gets "internal speakers", which is not the same situation as a
    command line the user simply did not add ``--connection`` to. Supplying it replaces the
    "no connection was specified" clause and drops the "name the connection" advice, because
    that advice is only addressable when the caller has a choice.
    """
    conn = normalise_connection(connection)
    table = _table(profile)
    measured_conns = [c for c, v in table.items() if v.get("measured")]
    usb_profiles = tuple(getattr(profile, "usb_profiles", ()) or ())

    if usb_profile is not None and usb_profiles and str(usb_profile) not in usb_profiles:
        raise ValueError(
            f"{getattr(profile, 'name', 'this device')} has no USB profile {usb_profile!r}; "
            f"the three Apple documents are: {', '.join(usb_profiles)}"
        )

    anc_note = _anc_note(profile, anc)

    def measured(conn_used: str, note: str, requested: str | None) -> Measured | Assumed:
        if anc_note:
            # Downgrade rather than lose the information: a curve of a different ANC state is a
            # stand-in too, and it must not be reported as a measurement of what was asked.
            return Assumed(
                profile=profile,
                measured_in=conn_used,
                used_for=requested,
                reason=anc_note,
                requested=requested,
                usb_profile=usb_profile,
            )
        return Measured(
            profile=profile,
            connection=conn_used,
            basis_note=note,
            requested=requested,
            usb_profile=usb_profile,
        )

    def unmeasured(requested: str | None, reason: str) -> Assumed | Unmeasured:
        nearest_in = measured_conns[0] if measured_conns else None
        if accept_unmeasured and nearest_in is not None:
            return Assumed(
                profile=profile,
                measured_in=nearest_in,
                used_for=requested,
                reason=reason + " Applied anyway because the caller accepted an unmeasured "
                "configuration: this is the nearest curve, not a measurement of this one.",
                requested=requested,
                usb_profile=usb_profile,
            )
        return Unmeasured(
            device_id=str(getattr(profile, "name", "")),
            requested=requested,
            reason=reason,
            measured_in=nearest_in,
            nearest=profile if nearest_in is not None else None,
            usb_profiles=usb_profiles,
        )

    # 1. Nothing asked for.
    if conn is None:
        if UNSTATED in measured_conns:
            note = table[UNSTATED].get("basis", "")
            return measured(UNSTATED, note, None)
        if len(measured_conns) == 1:
            only = measured_conns[0]
            name = getattr(profile, "name", "this device")
            if unstated_reason:
                reason = (
                    f"{unstated_reason}, and {name} does not sound the same on every one: "
                    f"this curve was measured over {only}."
                )
            else:
                reason = (
                    f"no connection was specified, and {name} does not sound the same on every "
                    f"one: this curve was measured over {only}. Name the connection to get an "
                    f"answer about the one you are using."
                )
            return Assumed(
                profile=profile,
                measured_in=only,
                used_for=None,
                reason=reason,
                requested=None,
                usb_profile=usb_profile,
            )
        if not measured_conns:
            return Unmeasured(
                device_id=str(getattr(profile, "name", "")),
                requested=None,
                reason="the catalogue entry records no measured connection at all",
                nearest=None,
                usb_profiles=usb_profiles,
            )
        return Unmeasured(
            device_id=str(getattr(profile, "name", "")),
            requested=None,
            reason=(
                "this device is measured over more than one connection "
                f"({', '.join(measured_conns)}); say which one you are using"
            ),
            nearest=None,
            usb_profiles=usb_profiles,
        )

    # 2. Asked for a connection this entry measures.
    if conn in measured_conns:
        return measured(conn, table[conn].get("basis", ""), conn)

    # 3. Asked for a connection the entry documents as unmeasured.
    if conn in table:
        return unmeasured(conn, str(table[conn].get("reason") or f"no measurement over {conn}"))

    # 4. Asked for a connection the entry says nothing about.
    if UNSTATED in measured_conns:
        return Assumed(
            profile=profile,
            measured_in=UNSTATED,
            used_for=conn,
            reason=(
                f"the catalogue does not record which connection this curve was measured over, and "
                f"you are on {conn}. Nothing here documents a per-connection difference for this "
                f"device — which is an absence of evidence, not evidence of none."
            ),
            requested=conn,
            usb_profile=usb_profile,
        )
    return unmeasured(conn, f"the catalogue says nothing about {conn} for this device")


# --------------------------------------------------------------------------- detection
@dataclass(frozen=True)
class Detected:
    """What the machine says about its own output path. Never a guess about the earcup."""

    device_name: str
    transport: str
    connection: str | None
    output_source: str = ""
    source: str = "system_profiler"
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "device": self.device_name,
            "transport": self.transport,
            "connection": self.connection,
            "output_source": self.output_source,
            "source": self.source,
            "note": self.note,
        }


def connection_from_transport(transport: str, output_source: str = "") -> str | None:
    """Map a CoreAudio transport value onto a connection, or ``None`` when it is not a headphone.

    ``coreaudio_device_type_builtin`` with an output source of "Headphones" is the 3.5 mm jack on a
    Mac; builtin with anything else is the internal speakers, which is not a headphone path and must
    not be reported as one.
    """
    t = str(transport).lower()
    if "bluetooth" in t:
        return "bluetooth"
    if "usb" in t:
        return "usb-c"
    if "builtin" in t or "built-in" in t:
        return "analog-3.5mm" if "headphone" in str(output_source).lower() else None
    return None


def detect(*, timeout: float = 8.0) -> Detected | None:
    """Ask macOS which transport the default output device is on.

    Returns ``None`` when the machine cannot be asked at all (not macOS, no ``system_profiler``, a
    timeout). A ``Detected`` with ``connection=None`` means it answered and the answer was "not a
    headphone path" — the internal speakers, or an aggregate device.

    This reads ``kAudioDevicePropertyTransportType`` through ``system_profiler`` rather than
    through ``pyobjc``, because the property is the same and the dependency is not: the repo has
    no Objective-C bridge and does not need one to answer this question.

    It cannot tell you *which* of the three Beats USB profiles is selected. Nothing on the host
    can: Apple's instructions are to press the system button on the earcup and read the fuel-gauge
    lights. That one is a question for the person wearing them.
    """
    try:
        out = subprocess.run(
            ["system_profiler", "SPAudioDataType", "-json"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0 or not out.stdout.strip():
        return None
    try:
        payload = json.loads(out.stdout)
    except json.JSONDecodeError:
        return None

    items: list[dict] = []
    for block in payload.get("SPAudioDataType") or []:
        items.extend(block.get("_items") or [])

    chosen = None
    for item in items:
        if str(item.get("coreaudio_default_audio_output_device", "")).lower() == "spaudio_yes":
            chosen = item
            break
    if chosen is None:
        return None

    transport = str(chosen.get("coreaudio_device_transport", ""))
    output_source = str(chosen.get("coreaudio_output_source", ""))
    return Detected(
        device_name=str(chosen.get("_name", "")),
        transport=transport,
        connection=connection_from_transport(transport, output_source),
        output_source=output_source,
        note="" if connection_from_transport(transport, output_source) else
        "the default output is not a headphone path (internal speakers or a virtual device)",
    )
