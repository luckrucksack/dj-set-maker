"""How a mashup is named, in one place.

Chris asked for `vs.` instead of `over`, everywhere and permanently. "Everywhere" is the hard
part: the same pairing appears as a display title, a JSON field, a filename and a listing line,
and the way that drifts is that each of those formats the two labels itself. So the separator is
defined once, here, and everything that needs a name calls one of these three functions.

The slug and the label are deliberately different functions over the same inputs. A filename
cannot contain a full stop before the extension without confusing tools, and cannot contain a
slash at all, so the display form and the file form are not the same string — but they are built
from the same words in the same order, so a reader can always map one to the other.
"""

from __future__ import annotations

import re
import unicodedata

SEPARATOR = "vs."

# Words that must not be reduced to a single letter by the slug: an artist called "Air" would
# otherwise vanish into a leading "air-" prefix that looks like a stray word.
_KEEP = re.compile(r"[^a-z0-9]+")


def label(lead: str, bed: str) -> str:
    """The display title: 'Too Drunk to Fuck vs. Whip It'."""
    return f"{lead.strip()} {SEPARATOR} {bed.strip()}"


def slug_part(text: str) -> str:
    """Lowercase, ASCII-ish, hyphen-separated. 'Sigur Rós' -> 'sigur-ros'."""
    # Accents are folded rather than dropped: 'Sigur Rós' must not become 'sigur-r-s', which is
    # a different name, and the slug is the only handle a filename has on the title.
    folded = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in folded if not unicodedata.combining(ch))
    decomposed = (
        stripped.strip()
        .lower()
        .replace("&", " and ")
        .replace("'", "")
        .replace("\u2019", "")
    )
    return _KEEP.sub("-", decomposed).strip("-")


def slug(lead: str, bed: str) -> str:
    """The filename form: 'too-drunk-to-fuck-vs-whip-it'."""
    return f"{slug_part(lead)}-vs-{slug_part(bed)}"


def filename(lead: str, bed: str, keeper_id: str | None = None) -> str:
    """A render's filename, optionally prefixed with a keeper id: '001-...'."""
    body = f"{slug(lead, bed)}.wav"
    return f"{keeper_id}-{body}" if keeper_id else body


def title_from_label(lab: str) -> tuple[str, str]:
    """Split a label back into its two sides. Raises if it is not in the standard form.

    Parsing is worth having because the alternative — every caller splitting on " over " —
    is how a stale separator survives a rename.
    """
    if f" {SEPARATOR} " not in lab:
        raise ValueError(f"label is not in the standard form '<lead> {SEPARATOR} <bed>': {lab!r}")
    lead, bed = lab.split(f" {SEPARATOR} ", 1)
    return lead, bed
