"""Effects studio: a chainable rack, driven by data, with named flavors.

`docs/effects-survey.md` records the decision this package is built on: the professional
open-source racks are GPL (pedalboard, SuperCollider, Faust) or AGPL (JUCE), and the permissive
ones are hosts with no effects of their own. So the rack is built on scipy + librosa — already
dependencies — and nothing here imports a copyleft package.

Two rules the code keeps, both testable:

* **The chain is a value.** :class:`djset.effects.chain.Chain` is validated JSON; a flavor is a
  chain with a name; the same chain renders the same bytes.
* **The master bus is not optional.** Every render leaves at -13 LUFS / -1.0 dBTP whether or not
  the chain names a master stage.
"""

from __future__ import annotations

from .chain import Chain, ChainError, Module, Param, load_chain, module_docs, parse_chain
from .engine import RenderReport, RenderResult, render_chain
from .flavors import flavor_names, load_flavor, save_flavor, show_flavor

__all__ = [
    "Chain",
    "ChainError",
    "Module",
    "Param",
    "RenderReport",
    "RenderResult",
    "flavor_names",
    "load_chain",
    "load_flavor",
    "module_docs",
    "parse_chain",
    "render_chain",
    "save_flavor",
    "show_flavor",
]

__version__ = "0.1.0"
