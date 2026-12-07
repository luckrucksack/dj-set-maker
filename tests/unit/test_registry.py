from __future__ import annotations

import subprocess
import sys

import pytest

from djset.analyze import registry
from djset.analyze.base import Analyzer
from djset.errors import RegistryError


def test_registry_order_valid() -> None:
    """Test 21: every requires/prefers name precedes its consumer in ORDER."""
    registry.validate()
    order_index = {name: idx for idx, name in enumerate(registry.ORDER)}

    for name in registry.ORDER:
        cls = registry.ANALYZERS.get(name)
        if cls is None:
            continue
        for dep in (*cls.requires, *cls.prefers):
            assert dep in order_index
            assert order_index[dep] < order_index[name]

    class _BadConsumer(Analyzer):
        name = "tempo"
        version = "1.0.0"
        requires = ("cues",)
        attrs = ("bpm",)

    bad_map = dict(registry.ANALYZERS)
    bad_map["tempo"] = _BadConsumer
    with pytest.raises(RegistryError):
        registry.validate(bad_map)


def test_no_ui_imports() -> None:
    """Test 22: importing djset loads no UI/web frameworks into sys.modules."""
    forbidden = ("app", "tkinter", "pyside", "pyqt", "webview", "flask")
    script = (
        "import sys, djset, djset.cli, djset.bench, djset.analyze.registry, "
        "djset.store.db, djset.ingest.scan; "
        "print('\\n'.join(sorted(sys.modules.keys())))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=True,
    )
    loaded = [line.strip().lower() for line in proc.stdout.splitlines() if line.strip()]
    for mod_name in loaded:
        top = mod_name.split(".", 1)[0]
        for bad in forbidden:
            assert top != bad and not top.startswith(bad), f"Forbidden UI module loaded: {mod_name}"
