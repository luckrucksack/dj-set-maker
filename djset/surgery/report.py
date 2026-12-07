"""One place that turns a report into JSON, so three writers cannot each find the bug.

There are three producers of JSON in this module's orbit — the ladder CLI's ``--json``, the
ground-truthed bench, and the corpus sweep — and two of them independently hit the same
failure: numpy scalars are not JSON serialisable. Worse, ``type(np.True_).__name__`` is
``"bool"``, so the encoder's message reads "Object of type bool is not JSON serializable" and
sends you looking for a plain Python bool that is not there. It cost a whole bench table twice.

Two design points, both learned the hard way:

* **Structural, not a ``default=`` hook.** A hook is only consulted for objects the encoder
  does not already know how to handle, and it cannot see inside a 0-d array. Walking the
  payload converts every leaf regardless of where it sits.
* **Serialise before touching the filesystem.** A report is minutes of compute; a writer that
  opens the file first leaves a truncated table behind when the payload turns out to be
  unserialisable.

Unknown objects raise with their type rather than being stringified, because a report that
quietly contains ``"<object at 0x...>"`` is worse than no report.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np


def plain(o: Any) -> Any:
    """Recursively coerce numpy scalars and arrays to JSON-native types."""
    if o is None or isinstance(o, (bool, int, float, str)):
        return o
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.ndarray):
        if o.ndim == 0:
            # `.tolist()` on a 0-d array returns a bare scalar, not a list.
            return plain(o.item())
        return [plain(x) for x in o.tolist()]
    if isinstance(o, dict):
        return {str(k): plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [plain(x) for x in o]
    item = getattr(o, "item", None)
    if callable(item):
        return plain(item())
    raise TypeError(f"not JSON serialisable: {type(o).__name__}")


def dumps(payload: Any, indent: int | None = 2) -> str:
    """Serialise a report to text. Raises before anything is written anywhere."""
    return json.dumps(plain(payload), indent=indent)


def write_json(path: Path, payload: Any, indent: int | None = 2) -> None:
    """Write a report, or raise before touching the file. Never a half-written table."""
    text = dumps(payload, indent=indent)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
