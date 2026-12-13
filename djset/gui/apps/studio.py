"""The mashup studio: two decks, a flavor, a render, an A/B and a verdict.

It owns the decks, the mixer channel, the program strip and the pairing panel. A verdict written
here goes to the same ledger the set builder reads from.
"""

from __future__ import annotations

from . import page

NAME = "studio"
ROUTE = "/studio"
TITLE = "the studio"
TAG = "studio"
VIEW = "mix"
CSS = ("/shared/shell.css", "/studio/studio.css")
JS = "/studio/studio.js"
BLURB = "pair a lead with a bed, render it, judge it"


def html() -> str:
    return page.render(NAME, TITLE, TAG, VIEW, CSS, JS)
