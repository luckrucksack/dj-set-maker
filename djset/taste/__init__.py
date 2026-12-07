"""Taste learning: which of our heuristics actually predict what Chris keeps.

The ranker has been ordering pairings on tempo ratios, Camelot distance and a genre-distance
heuristic, and none of it had ever been checked against his ear. This package closes that
loop. It records every pairing he is shown, records his verdict when he gives one, and tests
each feature against the keep/reject split with an exact permutation test.

The point is not to flatter the existing weights. The point is to find out which of them are
real, and to delete the ones that are not.
"""

from __future__ import annotations

from .features import FEATURES, UNMEASURED, PairFeatures, extract
from .ledger import Event, State, append, default_path, implicit_rejects, read, replay
from .validate import (
    FeatureResult,
    ValidationReport,
    auc,
    holm,
    min_n_for_significance,
    permutation_p,
    power_floor,
    validate,
)

__all__ = [
    "FEATURES",
    "UNMEASURED",
    "PairFeatures",
    "extract",
    "Event",
    "State",
    "append",
    "default_path",
    "implicit_rejects",
    "read",
    "replay",
    "FeatureResult",
    "ValidationReport",
    "auc",
    "holm",
    "min_n_for_significance",
    "permutation_p",
    "power_floor",
    "validate",
]
