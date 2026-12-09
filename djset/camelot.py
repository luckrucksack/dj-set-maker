"""Legacy import path for the Camelot wheel. The implementation lives in
:mod:`djset.core.camelot` — this module only re-exports it.

Kept because six modules and two test files still import ``djset.camelot``
(``analyze/key.py``, ``mix/sequence.py``, ``mix/transition.py``, ``taste/features.py``,
``bench/run.py``, ``tests/mixlib.py``). Moving them is architecture-plan step 1b's cleanup,
not a rename: each one has to keep its own behaviour green.

Why the shim exists at all: the wheel was implemented *here* and ``core/camelot.py``
imported it, so the bottom layer of the dependency order depended on a module above it.
The implementation moved down on 2026-12-09 and this file became the alias. Do not add
logic here — new code imports :mod:`djset.core.camelot`.
"""

from __future__ import annotations

from djset.core.camelot import (
    camelot,
    key_from_camelot,
    transpose,
    wheel_distance,
    wheel_step,
)

__all__ = [
    "camelot",
    "key_from_camelot",
    "transpose",
    "wheel_distance",
    "wheel_step",
]
