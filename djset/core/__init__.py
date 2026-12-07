"""Pure arithmetic: the bottom layer of the architecture.

Nothing in this package reads a file, opens a database, imports numpy, or imports
anything from the rest of ``djset``. Every function takes numbers and returns numbers.

That constraint is not tidiness. A conversion that needs a database to answer "what is
3:2 in cents" cannot be tested without a database, cannot be reused by the tutor, and
cannot be trusted by the renderer. Keep this package boring and every layer above it
becomes testable on its own.

Dependency rule (architecture plan, enforced in step 8): ``core`` imports nothing from
``djset``. The one current exception is ``core/camelot.py``, which re-exports the wheel
conversions from ``djset/camelot.py`` until that module moves in (step 1b). It is a
documented exception, not a licence.
"""

from __future__ import annotations

__all__: list[str] = []
