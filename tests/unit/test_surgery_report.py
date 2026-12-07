"""The shared report writer, tested because this bug has now eaten three writers.

The failure mode is not a wrong number — it is losing a whole report after minutes of compute
to one un-serialisable scalar. It has happened three times: a bare `json.dumps` in the bench,
a `default=` hook that missed a value, and then the same bare `json.dumps` still sitting in the
ladder CLI because the first fix was applied to the site that reported it rather than to the
class. Hence a structural walk, one module, and a test that pins the specific type that keeps
getting through.

`type(np.True_).__name__ == "bool"` is the trap: the encoder says "Object of type bool is not
JSON serializable" and reads like a plain Python bool, so you go looking for a bool that is not
there.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from djset.surgery.report import dumps, plain, write_json


def test_numpy_bool_is_coerced_and_looks_like_a_plain_bool() -> None:
    assert type(np.True_).__name__ == "bool"
    assert not isinstance(np.True_, bool)
    assert plain(np.True_) is True
    assert plain(np.False_) is False


def test_scalars_nested_in_structures_are_coerced() -> None:
    payload = {
        "rows": [
            {"accepted": np.True_, "score": np.float64(1.5), "rung": np.int64(3)},
            {"accepted": np.False_, "score": np.float32(-2.25), "rung": np.int16(0)},
        ],
        "bands": np.array([1, 2, 3]),
        "pair": ("a", np.int64(1)),
    }
    out = plain(payload)
    assert out["rows"][0] == {"accepted": True, "score": 1.5, "rung": 3}
    assert out["rows"][1]["accepted"] is False
    assert out["bands"] == [1, 2, 3]
    assert out["pair"] == ["a", 1]
    # And the point of the exercise: it now round-trips.
    assert json.loads(json.dumps(out))["rows"][0]["rung"] == 3


def test_zero_dimensional_arrays_are_scalars() -> None:
    """`.tolist()` on a 0-d array returns a bare scalar, not a list — that broke this once."""
    assert plain(np.array(True)) is True
    assert plain(np.array(2.5)) == 2.5


def test_unknown_objects_raise_rather_than_being_stringified() -> None:
    """A report that quietly stringifies an unknown value is a wrong report."""
    with pytest.raises(TypeError, match="object"):
        plain({"x": object()})


def test_a_failed_write_leaves_no_partial_file(tmp_path: Path) -> None:
    """Serialise before touching the filesystem, so a crash cannot leave half a table."""
    target = tmp_path / "report.json"
    with pytest.raises(TypeError):
        write_json(target, {"ok": 1, "bad": object()})
    assert not target.exists()


def test_write_json_creates_parents_and_round_trips(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "report.json"
    write_json(target, [{"suppressed_db": np.float64(7.3), "converged": np.True_}])
    assert json.loads(target.read_text()) == [{"suppressed_db": 7.3, "converged": True}]


def test_dumps_returns_text_not_a_file() -> None:
    text = dumps({"ok": np.True_})
    assert isinstance(text, str)
    assert json.loads(text) == {"ok": True}


def test_the_ladder_cli_report_is_serialisable() -> None:
    """The regression this module exists for: `python -m djset.surgery --json`.

    That path called bare `json.dumps` on a payload containing `r.accepted`, a numpy bool, so
    it exited 1 with an empty report. It survived because every earlier attempt to exercise it
    failed on an argparse error first and never reached the writer.
    """
    import sys

    from djset.surgery import __main__ as cli

    # A payload shaped like the CLI's, with the values that actually broke it.
    payload = {
        "suppressed_db": 6.3,
        "rungs": [{"accepted": np.True_, "harm": [], "score_db": np.float64(3.32)}],
        "before": {"level_delta_db": np.float64(-0.0)},
    }
    assert json.loads(dumps(payload))["rungs"][0]["accepted"] is True
    # And the CLI module is the one that uses it, not a local copy.
    source = Path(cli.__file__).read_text()
    assert "report.dumps(" in source
    assert "json.dumps(" not in source
    assert sys.modules["djset.surgery.report"] is not None
