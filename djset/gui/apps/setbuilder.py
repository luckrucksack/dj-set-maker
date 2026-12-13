"""The set builder: order the set, re-derive the grid, admit what it lost.

One store, one truth. This app reads and writes the same project store the studio renders from,
so a set edited here is the set the studio sees — it does not keep a copy of its own.
"""

from __future__ import annotations

from . import page

NAME = "setbuilder"
ROUTE = "/set"
TITLE = "the set"
TAG = "set"
VIEW = "setbuilder"
CSS = ("/shared/shell.css", "/setbuilder/setbuilder.css")
JS = "/setbuilder/setbuilder.js"
BLURB = "the running order, the transitions, and the tracks it cannot play"


def html() -> str:
    return page.render(NAME, TITLE, TAG, VIEW, CSS, JS)
