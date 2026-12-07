"""Text formatting for pairs of tracks, keys, ratios or anything else that gets joined.

One function, one format, tested once. A label is the kind of thing that gets written
inline at forty call sites and then drifts: "A over B" here, "A / B" there, "A->B" in a
log line. Chris's standard is ``vs.`` — so it is written down exactly once, in the layer
every surface already depends on.

Pure: strings in, string out, no imports.
"""

from __future__ import annotations

__all__ = ["pair_label"]

_SEPARATOR = " vs. "


def pair_label(lead: str, bed: str) -> str:
    """Render a pairing as ``"Lead vs. Bed"``.

    ``lead`` is the element that arrives, ``bed`` the one underneath it — the order the
    listener hears the introduction in. ``pair_label("Barracuda", "One of These Days")``
    gives ``"Barracuda vs. One of These Days"``.

    Both sides are stripped of surrounding whitespace and an empty side is a programming
    error, not something to paper over with a blank label.
    """
    a, b = str(lead).strip(), str(bed).strip()
    if not a or not b:
        raise ValueError(f"pair_label needs two non-empty names, got {lead!r}, {bed!r}")
    return f"{a}{_SEPARATOR}{b}"
