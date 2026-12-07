"""Loop and break finding.

Given a track that has already been analysed, propose the bar-aligned windows that would make
good loops: windows whose seam will not click, whose beat is marked, whose level holds, whose
pattern repeats, and whose content is interesting.

The package imports nothing new. `docs/loop-tool-survey.md` records why: the beat grid we need is
already measured and stored by the `tempo` analyzer, librosa (ISC, already a dependency) supplies
every frame-level statistic, and the one thing no open-source tool provides — the seam
measurement — is what this package adds.

Two rules the code keeps:

* **No randomness.** There is no RNG anywhere on the scoring path, so two runs on the same track
  and database produce byte-identical output. Ties break on position, never on dict order.
* **Proxies are labelled.** "Cool" is not measurable. `spectral_surprise`, `onset_variety` and
  `peak_concentration` are *proxies* for it and the output says so, because a number presented as
  a verdict is a lie the moment somebody trusts it.
"""

from __future__ import annotations

from .grid import Grid, LoopWindow, enumerate_windows, grid_from_attribute
from .propose import LoopProposal, TrackProposals, propose_for_track
from .score import Scoring, rank

__all__ = [
    "Grid",
    "LoopProposal",
    "LoopWindow",
    "Scoring",
    "TrackProposals",
    "enumerate_windows",
    "grid_from_attribute",
    "propose_for_track",
    "rank",
]

__version__ = "0.1.0"
