"""The bench report writer, tested because it has eaten two bench tables.

The failure mode is not a wrong number — it is losing the whole table after minutes of
compute to one un-serialisable scalar, twice. The first crash was a bare `json.dumps`; the
second was a `default=` hook that missed a value. Hence a structural walk plus a test that
pins the specific type that got through.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys

import numpy as np
import pytest

_BENCH = Path(__file__).resolve().parents[2] / "bench" / "surgery_eval.py"


@pytest.fixture(scope="module")
def bench():
    spec = importlib.util.spec_from_file_location("surgery_eval_under_test", _BENCH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Must be registered before exec: @dataclass resolves annotations through
    # sys.modules[cls.__module__], and bench/ is not an importable package.
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return module


def test_numpy_bool_is_coerced_and_looks_like_a_plain_bool(bench) -> None:
    """`type(np.True_).__name__ == 'bool'`, which is exactly what made this confusing.

    The crash reported "Object of type bool is not JSON serializable" and read like a plain
    Python bool. It was a numpy bool whose class name is also "bool".
    """
    assert type(np.True_).__name__ == "bool"
    assert not isinstance(np.True_, bool)
    assert bench._plain(np.True_) is True
    assert bench._plain(np.False_) is False


def test_scalars_nested_in_structures_are_coerced(bench) -> None:
    payload = {
        "rows": [
            {"accepted": np.True_, "score": np.float64(1.5), "rung": np.int64(3)},
            {"accepted": np.False_, "score": np.float32(-2.25), "rung": np.int16(0)},
        ],
        "bands": np.array([1, 2, 3]),
        "pair": ("a", np.int64(1)),
    }
    out = bench._plain(payload)
    assert out["rows"][0] == {"accepted": True, "score": 1.5, "rung": 3}
    assert out["rows"][1]["accepted"] is False
    assert out["bands"] == [1, 2, 3]
    assert out["pair"] == ["a", 1]
    # And the point of the exercise: it now round-trips.
    assert json.loads(json.dumps(out))["rows"][0]["rung"] == 3


def test_zero_dimensional_arrays_are_scalars(bench) -> None:
    assert bench._plain(np.array(True)) is True
    assert bench._plain(np.array(2.5)) == 2.5


def test_unknown_objects_raise_rather_than_being_stringified(bench) -> None:
    """A report that quietly stringifies an unknown value is a wrong report."""
    with pytest.raises(TypeError, match="object"):
        bench._plain({"x": object()})


def test_a_failed_write_leaves_no_partial_file(bench, tmp_path: Path) -> None:
    """Serialise before touching the filesystem, so a crash cannot leave half a table."""
    target = tmp_path / "report.json"
    with pytest.raises(TypeError):
        bench._write_json(target, {"ok": 1, "bad": object()})
    assert not target.exists()


def test_write_json_creates_parents_and_round_trips(bench, tmp_path: Path) -> None:
    target = tmp_path / "nested" / "report.json"
    bench._write_json(target, [{"suppressed_db": np.float64(7.3), "converged": np.True_}])
    assert json.loads(target.read_text()) == [{"suppressed_db": 7.3, "converged": True}]
