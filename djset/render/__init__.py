"""The single mastering pipeline, shared by both products.

Today this package holds one thing: the meter. Step 3 adds ``master.py`` beside it, at
which point ``mix/render.py`` and ``mashup/build.py`` stop each having their own loudness
path and call the same one.

The rule this package exists to enforce: **a render reports numbers it measured with the
same code the other product uses.** Three agents independently shipped three different
loudness/ceiling bugs in one night because each had its own meter; a shared meter makes
that class of disagreement impossible rather than unlikely.
"""

from __future__ import annotations

__all__: list[str] = []
