"""Fitness function for the layer order in ``docs/architecture-plan.md``.

This is P8 of ``docs/software-survey-doctrine.md``: an architectural property that was a
paragraph in a plan is now a test, so it cannot drift back one convenient import at a time.

The rule, as the plan states it::

    core imports nothing from djset
    ingest -> analyze -> store -> mix|mashup -> mcp|cli
    a layer may import itself or a lower one; nothing below imports a surface

Two things in this test are deliberate, and both are honest deviations rather than
conveniences:

1. **``store`` is importable from ``ingest`` and ``analyze``.** The plan draws the arrow
   ingest -> analyze -> store, but the code contradicts it in five places: ``ingest/scan.py``
   writes what it scans into the store, and three ``analyze/`` modules read
   ``store.queries`` to find out what exists. The arrow describes a *reading* order; the
   store is a shared substrate underneath both. The allowance is one-directional and the
   test enforces that: ``store`` may not import ``ingest`` or ``analyze``.

2. **``__main__`` entry points may call the CLI.** ``loops/__main__.py`` and
   ``effects/__main__.py`` delegate to ``djset.cli``. That is a real inversion — a library
   package importing a surface — but the fix is moving dispatch into the CLI split
   (architecture-plan step 6), which is a job of its own. It is frozen here, by file and by
   count, so it cannot grow.

Everything else fails the test. A new edge that is not in ``DEBT`` is a violation, and so
is a *second* illegal import added to a file that already has one.
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DJSET = REPO / "djset"

# Lower number = lower layer. The plan's order, with `mix` and `mashup` as peers.
RANK = {
    "core": 0,
    "ingest": 1,
    "analyze": 2,
    "store": 3,
    "mix": 4,
    "mashup": 4,
    "mcp": 5,
    "cli": 5,
}

# Packages the plan does not place (they are being built or are dev tools). They are
# subject to the surface rule below but not to the rank rule, because assigning them a
# rank would be inventing architecture rather than enforcing it.
UNRANKED = {
    "bench", "effects", "lastfm", "library", "loops", "render", "surgery", "taste",
}

SURFACES = {"mcp", "cli"}
# Anything allowed to import a surface: the surfaces themselves and the dev harness.
SURFACE_CONSUMERS = {"mcp", "cli", "bench"}

# One-directional substrate allowances: (importer, imported) -> why.
SUBSTRATE = {
    ("ingest", "store"): "ingest writes what it scans; the arrow is a reading order",
    ("analyze", "store"): "analysis reads the store to know what exists",
}

# Frozen debt: (relative path, imported package) -> (count, reason).
DEBT = {
    ("loops/__main__.py", "cli"): (
        1, "entry point delegates to the CLI; dispatch belongs in cli (plan step 6)"
    ),
    ("effects/__main__.py", "cli"): (
        1, "entry point delegates to the CLI; dispatch belongs in cli (plan step 6)"
    ),
}


def _package_of(relative: str) -> str:
    parts = relative.split("/")
    if len(parts) == 1:
        return parts[0][:-3]  # top-level module: djset/cli.py -> "cli"
    return parts[0]


def _imports(path: Path) -> list[str]:
    """Every ``djset.<x>`` this file imports, at any nesting depth."""
    tree = ast.parse(path.read_text(), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "djset" or alias.name.startswith("djset."):
                    found.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import: already inside the package
                continue
            module = node.module or ""
            if module == "djset":
                # from djset import store  ->  djset.store
                found.extend(f"djset.{alias.name}" for alias in node.names)
            elif module.startswith("djset."):
                found.append(module)
    return found


def _target(imported: str) -> str | None:
    parts = imported.split(".")
    if len(parts) < 2:
        return None
    return parts[1]


def _edges() -> Counter[tuple[str, str, str]]:
    """(source file, source package, target package) for every cross-module import."""
    edges: Counter[tuple[str, str, str]] = Counter()
    for path in sorted(DJSET.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        relative = path.relative_to(DJSET).as_posix()
        source = _package_of(relative)
        for imported in _imports(path):
            target = _target(imported)
            if target is None or target == source:
                continue
            edges[(relative, source, target)] += 1
    return edges


EDGES = _edges()


def test_core_imports_nothing_from_djset():
    """`core` is the bottom of the order: pure functions, zero knowledge of the rest."""
    violations = [
        f"{relative} imports {target}"
        for (relative, source, target) in EDGES
        if source == "core"
    ]
    assert not violations, (
        "core/ must import nothing from djset/ (docs/architecture-plan.md, dependency rule):\n  "
        + "\n  ".join(sorted(violations))
    )


def test_layers_import_only_downward():
    """ingest -> analyze -> store -> mix|mashup -> mcp|cli, plus the two substrate allowances."""
    violations = []
    for (relative, source, target) in EDGES:
        if source not in RANK or target not in RANK:
            continue
        if (source, target) in SUBSTRATE:
            continue
        if RANK[target] > RANK[source]:
            violations.append(
                f"{relative}: {source} (rank {RANK[source]}) imports "
                f"{target} (rank {RANK[target]})"
            )
    assert not violations, (
        "layers may only import themselves or lower ones:\n  " + "\n  ".join(sorted(violations))
    )


def test_substrate_allowance_is_one_directional():
    """`store` is a substrate, not a dependent: it must not import what it serves."""
    violations = [
        f"{relative} imports {target}"
        for (relative, source, target) in EDGES
        if source == "store" and target in {"ingest", "analyze"}
    ]
    assert not violations, (
        "store/ must not import ingest/ or analyze/:\n  " + "\n  ".join(sorted(violations))
    )


def test_nothing_below_imports_a_surface():
    """Surfaces are leaves: only other surfaces (and the dev harness) may import them."""
    violations = []
    for (relative, source, target) in EDGES:
        if target not in SURFACES or source in SURFACE_CONSUMERS:
            continue
        count, reason = DEBT.get((relative, target), (0, ""))
        if count == 0:
            violations.append(f"{relative}: {source} imports the {target} surface")
    assert not violations, (
        "nothing below the surfaces may import mcp/ or cli/:\n  "
        + "\n  ".join(sorted(violations))
    )


def test_frozen_debt_has_not_grown():
    """Each allowed inversion is frozen by file and count, so it cannot quietly multiply."""
    grew = []
    for (relative, target), (allowed, reason) in DEBT.items():
        actual = EDGES.get((relative, _package_of(relative), target), 0)
        if actual > allowed:
            grew.append(f"{relative}: {actual} imports of {target}, {allowed} allowed ({reason})")
        elif actual < allowed:
            grew.append(
                f"{relative}: {actual} imports of {target}, but {allowed} are recorded — "
                "the debt shrank; lower the number in DEBT"
            )
    assert not grew, "frozen debt changed:\n  " + "\n  ".join(sorted(grew))


@pytest.mark.parametrize("package", sorted(RANK))
def test_ranked_packages_exist(package: str):
    """A rule about a package that no longer exists is a rule that has stopped working."""
    if package == "cli":
        assert (DJSET / "cli.py").exists()
    else:
        assert (DJSET / package).is_dir()
