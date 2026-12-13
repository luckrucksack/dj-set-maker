"""The Console's half of the family look: what it consumes, and what it must not re-own.

The family decision is that no app owns the aesthetic. These tests hold the two ends of that:
the Console resolves the shared skin from one place, and its own stylesheet has stopped carrying
the tokens, the type scale, the shell or the panel grid. The second test is the one that keeps
the split from quietly reverting — copying a token back into console.css is the failure mode,
and it is invisible without an assertion.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from djset.gui import server

STATIC = Path(__file__).resolve().parents[2] / "djset" / "gui" / "static"


def test_the_skin_resolves_to_the_family_home_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DJ_SKIN", raising=False)
    assert server.skin_path() == Path.home() / ".hermes" / "share" / "skin" / "skin.css"


def test_the_skin_can_be_pointed_somewhere_else(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The override is what lets a test or a fork serve its own copy; without it the route could
    only ever be tested against whatever this machine happens to have installed."""
    monkeypatch.setenv("DJ_SKIN", str(tmp_path / "mine.css"))
    assert server.skin_path() == tmp_path / "mine.css"


def test_the_console_stylesheet_carries_no_look_of_its_own() -> None:
    css = (STATIC / "console.css").read_text(encoding="utf-8")
    assert ":root" not in css, "the colour tokens belong to the shared skin"
    for token in ("--panel:", "--ink:", "--led:", "--mono:", "--sans:"):
        assert token not in css, f"{token} is a family token and must not be redeclared here"
    for rule in ("\n.strip {", "\n.logo {", "\n.chip {", "\n.panelhead {", "\n.main {"):
        assert rule not in css, f"{rule.strip()} is shared chrome and belongs in the skin"


def test_the_console_still_owns_its_components() -> None:
    """The other direction of the same rule: the split must not have emptied the app."""
    css = (STATIC / "console.css").read_text(encoding="utf-8")
    for rule in ("\n.browser {", "\n.mixer {", "\n.dock {", "\n.strow {", "\n.info {"):
        assert rule in css, f"{rule.strip()} is a Console component and belongs here"


def test_the_page_asks_for_the_skin_first() -> None:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'href="/skin.css"' in html
    assert html.index("/skin.css") < html.index("console.css")
