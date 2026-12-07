from __future__ import annotations

import abc
from dataclasses import dataclass
import hashlib
import json
from typing import Any, ClassVar

from djset.config import Config
from djset.types import AnalysisContext, Attribute, Provenance


@dataclass(frozen=True, slots=True)
class Availability:
    ok: bool
    reason: str | None = None


class Analyzer(abc.ABC):
    name: ClassVar[str]
    version: ClassVar[str]
    requires: ClassVar[tuple[str, ...]] = ()
    prefers: ClassVar[tuple[str, ...]] = ()
    attrs: ClassVar[tuple[str, ...]] = ()
    params: ClassVar[dict[str, Any]] = {}

    def availability(self, cfg: Config) -> Availability:
        return Availability(True)

    @abc.abstractmethod
    def run(self, ctx: AnalysisContext) -> dict[str, Attribute]:
        """Run analysis for a track and return attributes keyed by name."""


def params_hash(params: dict[str, Any]) -> str:
    """Return the first 16 hex chars of the SHA-256 of canonical JSON params."""
    payload = json.dumps(params, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def measured(
    name: str,
    value: Any,
    source: str,
    confidence: float | None = None,
) -> Attribute:
    """Construct a measured Attribute."""
    return Attribute(
        name=name,
        value=value,
        provenance=Provenance.MEASURED,
        source=source,
        confidence=confidence,
    )


def inferred(
    name: str,
    value: Any,
    source: str,
    confidence: float | None = None,
) -> Attribute:
    """Construct an inferred Attribute."""
    return Attribute(
        name=name,
        value=value,
        provenance=Provenance.INFERRED,
        source=source,
        confidence=confidence,
    )
