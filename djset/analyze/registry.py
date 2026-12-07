from __future__ import annotations

from collections.abc import Mapping
from importlib import import_module

from djset.analyze.base import Analyzer
from djset.analyze.probe import ProbeAnalyzer
from djset.analyze.tempo import TempoAnalyzer
from djset.errors import RegistryError, UsageError

ORDER: tuple[str, ...] = (
    "probe",
    "tempo",
    "chords",
    "key",
    "structure",
    "cues",
    "energy",
)

_OPTIONAL_ANALYZERS: tuple[tuple[str, str], ...] = (
    ("djset.analyze.chords", "ChordsAnalyzer"),
    ("djset.analyze.key", "KeyAnalyzer"),
    ("djset.analyze.structure", "StructureAnalyzer"),
    ("djset.analyze.cues", "CuesAnalyzer"),
    ("djset.analyze.energy", "EnergyAnalyzer"),
)


def _load_analyzers() -> dict[str, type[Analyzer]]:
    """Populate the analyzer registry, lazily importing optional analyzers."""
    analyzers: dict[str, type[Analyzer]] = {
        ProbeAnalyzer.name: ProbeAnalyzer,
        TempoAnalyzer.name: TempoAnalyzer,
    }
    for module_name, class_name in _OPTIONAL_ANALYZERS:
        try:
            module = import_module(module_name)
        except ImportError:
            continue
        cls = getattr(module, class_name, None)
        if cls is not None:
            analyzers[cls.name] = cls
    return analyzers


ANALYZERS: dict[str, type[Analyzer]] = _load_analyzers()


def validate(analyzers: Mapping[str, type[Analyzer]] | None = None) -> None:
    """Validate ORDER membership, dependency precedence, and unique attribute claims."""
    registry = ANALYZERS if analyzers is None else analyzers
    order_index = {name: idx for idx, name in enumerate(ORDER)}
    claimed_attrs: dict[str, str] = {}

    for name, cls in registry.items():
        if name not in order_index:
            raise RegistryError(
                f"Analyzer {name!r} is not in ORDER",
                analyzer=name,
            )
        consumer_idx = order_index[name]

        for kind, deps in (("requires", cls.requires), ("prefers", cls.prefers)):
            for dep in deps:
                if dep not in order_index:
                    raise RegistryError(
                        f"Analyzer {name!r} {kind} unknown analyzer {dep!r}",
                        analyzer=name,
                    )
                if order_index[dep] >= consumer_idx:
                    raise RegistryError(
                        f"Analyzer {name!r} {kind} {dep!r}, which does not precede it in ORDER",
                        analyzer=name,
                    )

        for attr in cls.attrs:
            owner = claimed_attrs.get(attr)
            if owner is not None:
                raise RegistryError(
                    f"Attribute {attr!r} is claimed by both {owner!r} and {name!r}",
                    analyzer=name,
                )
            claimed_attrs[attr] = name


def resolve(names: list[str] | None = None) -> list[str]:
    """Return ordered analyzer names, expanding hard requirements transitively."""
    if names is None:
        return list(ORDER)

    order_set = set(ORDER)
    needed: set[str] = set()
    stack = list(names)

    while stack:
        current = stack.pop()
        if current not in order_set:
            raise UsageError(f"Unknown analyzer: {current!r}", analyzer=current)
        if current in needed:
            continue
        needed.add(current)
        analyzer_cls = ANALYZERS.get(current)
        if analyzer_cls is not None:
            for dep in analyzer_cls.requires:
                if dep not in needed:
                    stack.append(dep)

    return [name for name in ORDER if name in needed]


validate()
