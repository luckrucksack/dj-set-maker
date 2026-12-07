"""Mix engine: sequence -> transitions -> timeline -> render.

Nothing in here is allowed to invent a value it did not measure. A transition that cannot
be justified from the material is reported as such rather than filled in.
"""

from djset.mix.dsp import Curve
from djset.mix.keylock import get_stretcher
from djset.mix.project import build_transitions, candidates_from_library, plan_placements, save_plan
from djset.mix.render import RenderResult, render
from djset.mix.sequence import Candidate, sequence
from djset.mix.timeline import BeatGrid, Placement, TempoMap, TempoSegment
from djset.mix.transition import Transition, harmonic_relation

__all__ = [
    "BeatGrid",
    "Candidate",
    "Curve",
    "Placement",
    "RenderResult",
    "TempoMap",
    "TempoSegment",
    "Transition",
    "build_transitions",
    "candidates_from_library",
    "get_stretcher",
    "harmonic_relation",
    "plan_placements",
    "render",
    "save_plan",
    "sequence",
]
