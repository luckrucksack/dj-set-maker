"""Headphone tuning: correction EQ, crossfeed, and optional externalization.

A library, not a command. ``render(audio, sr, Settings(...))`` takes an array and returns an
array plus a measured report; nothing here opens a terminal, prints, or knows what a subcommand
is. The CLI in :mod:`djset.headphones.__main__` is a thin file-IO shell over this, and the
standalone Mac app will be a second one.

Two surfaces live here, and they are deliberately the same data:

* :mod:`djset.headphones.catalogue` — the vendored catalogue (``data/profiles.json``): which
  models ship, and their bands. ``devices()``, ``find()``, ``response()``.
* :mod:`djset.headphones.chain` — the engine: a profile becomes a filter set at the render's
  sample rate and band, then crossfeed, then optional externalization, then a measured re-pin.
  ``Settings``, ``render()``, ``render_file()``.

The catalogue entry is the *input* to the engine, not a parallel implementation: ``find()``
resolves a model, ``load_profile()`` turns it into a filter set, ``render()`` applies it. One
source of truth, so a curve added to the catalogue is a curve the engine can render.

The two things that make this safe to run on material you care about:

* **A bypass that is the input.** ``Settings(bypass=True)`` returns the array it was given, and
  the file path copies the file. An A/B whose control arm went through a gain stage is not an
  A/B.
* **A correction that reports its own cost.** The gain curve, the largest boost, the true peak
  and loudness on both sides, and the peak headroom the correction consumed. A profile that
  wants more headroom than the material has is reported as ``over_boost`` and handled, never
  left to clip.

Quick start::

    from djset.headphones import Settings, render, load_profile

    result = render(audio, 44100, Settings(profile="beats-studio-pro"))
    result.audio          # float32, same length as the input
    result.report.as_dict()
"""

from __future__ import annotations

from .autoeq import (
    AutoEqError,
    FilterSpec,
    GraphicCurve,
    ParametricSet,
    parse_graphic_eq,
    parse_parametric_eq,
    read_fir,
)
from .catalogue import (
    DEFAULT_TRANSPORT,
    KIND_MAP,
    TRANSPORT_BANDS,
    Profile,
    devices,
    find,
    find_or_none,
    response,
    source,
    target,
    to_filter_specs,
)
from .chain import HeadphoneChain, HeadphoneResult, Settings, render, render_file
from .crossfeed import PRESETS as CROSSFEED_PRESETS
from .crossfeed import Crossfeed, CrossfeedPreset, preset_names
from .externalize import BRIR, ExternalizeError, Externalizer, load_brir
from .filters import Correction, FIRCorrection, cascade_db, design_correction, octave_grid
from .modes import (
    CONNECTIONS,
    UNSTATED,
    Assumed,
    Detected,
    Measured,
    Resolution,
    Unmeasured,
    describe,
    detect,
    normalise_connection,
    resolve,
)
from .profiles import (
    DEFAULT_PROFILE,
    CatalogueEntry,
    HeadphoneProfile,
    ProfileError,
    catalogue_entries,
    default_profile_name,
    discover,
    fetch_profile,
    list_profiles,
    load_profile,
    profile_dirs,
    shipped_profile_dir,
    slugify,
    user_profile_dir,
)
from .report import HeadphoneReport, LevelReport, StageReport, audio_digest, levels

__all__ = [
    "CONNECTIONS",
    "UNSTATED",
    "Assumed",
    "AutoEqError",
    "BRIR",
    "CROSSFEED_PRESETS",
    "CatalogueEntry",
    "Correction",
    "Crossfeed",
    "Detected",
    "CrossfeedPreset",
    "DEFAULT_PROFILE",
    "DEFAULT_TRANSPORT",
    "ExternalizeError",
    "Externalizer",
    "FIRCorrection",
    "FilterSpec",
    "GraphicCurve",
    "HeadphoneChain",
    "HeadphoneProfile",
    "HeadphoneReport",
    "HeadphoneResult",
    "KIND_MAP",
    "LevelReport",
    "Measured",
    "ParametricSet",
    "Profile",
    "ProfileError",
    "Resolution",
    "Settings",
    "StageReport",
    "TRANSPORT_BANDS",
    "Unmeasured",
    "audio_digest",
    "cascade_db",
    "catalogue_entries",
    "default_profile_name",
    "design_correction",
    "detect",
    "devices",
    "discover",
    "fetch_profile",
    "find",
    "find_or_none",
    "levels",
    "list_profiles",
    "load_brir",
    "normalise_connection",
    "describe",
    "resolve",
    "load_profile",
    "octave_grid",
    "parse_graphic_eq",
    "parse_parametric_eq",
    "preset_names",
    "profile_dirs",
    "read_fir",
    "render",
    "render_file",
    "response",
    "shipped_profile_dir",
    "slugify",
    "source",
    "target",
    "to_filter_specs",
    "user_profile_dir",
]
