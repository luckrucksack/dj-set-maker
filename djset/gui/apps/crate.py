"""The crate browser: find a track, look at its scope, hear it.

It owns the scope — the deck preview, its waveform, the ruler and the readouts — and nothing else
on the page. The crate lid, the inspector and the dock are the shell's.
"""

from __future__ import annotations

from . import page

NAME = "crate"
ROUTE = "/crate"
TITLE = "the crate"
TAG = "crate"
VIEW = "browse"
CSS = ("/shared/shell.css", "/crate/crate.css")
JS = "/crate/crate.js"
BLURB = "the library, with a scope on whatever you point at"


def html() -> str:
    return page.render(NAME, TITLE, TAG, VIEW, CSS, JS)
