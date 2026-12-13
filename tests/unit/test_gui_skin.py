"""The three apps' share of the family look: what each one consumes, and what none may re-own.

The family decision is that no app owns the aesthetic. Under that there is a second, narrower one:
three apps in this family share a shell — the crate lid, the inspector, the dock — and each owns
one centre panel. These tests hold both ends. The stylesheet tests are the ones that keep a split
from quietly reverting, because copying a token back into an app's sheet, or a shared component
into one app's sheet, is invisible without an assertion.

The last test is the rule from the brief itself: no view imports another view. Shared code moves
up into the shell, never sideways into a sibling.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from djset.gui import apps, server

STATIC = Path(__file__).resolve().parents[2] / "djset" / "gui" / "static"
APP_SHEETS = {
    "crate": STATIC / "crate" / "crate.css",
    "studio": STATIC / "studio" / "studio.css",
    "setbuilder": STATIC / "setbuilder" / "setbuilder.css",
}
APP_MODULES = {
    "crate": STATIC / "crate" / "crate.js",
    "studio": STATIC / "studio" / "studio.js",
    "setbuilder": STATIC / "setbuilder" / "setbuilder.js",
}


def test_the_skin_resolves_to_the_family_home_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DJ_SKIN", raising=False)
    assert server.skin_path() == Path.home() / ".hermes" / "share" / "skin" / "skin.css"


def test_the_skin_can_be_pointed_somewhere_else(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The override is what lets a test or a fork serve its own copy; without it the route could
    only ever be tested against whatever this machine happens to have installed."""
    monkeypatch.setenv("DJ_SKIN", str(tmp_path / "mine.css"))
    assert server.skin_path() == tmp_path / "mine.css"


@pytest.mark.parametrize("name", sorted(APP_SHEETS))
def test_no_app_sheet_carries_the_family_look(name: str) -> None:
    css = APP_SHEETS[name].read_text(encoding="utf-8")
    assert ":root" not in css, f"{name} redeclares the tokens the skin owns"
    for token in ("--panel:", "--ink:", "--led:", "--mono:", "--sans:"):
        assert token not in css, f"{token} is a family token and must not be redeclared in {name}"
    for rule in ("\n.strip {", "\n.logo {", "\n.chip {", "\n.panelhead {", "\n.main {"):
        assert rule not in css, f"{rule.strip()} is shared chrome and belongs in the skin"


@pytest.mark.parametrize("name", sorted(APP_SHEETS))
def test_no_app_sheet_carries_the_shared_shell(name: str) -> None:
    """The other direction: the shell's own components are not an app's to restyle."""
    css = APP_SHEETS[name].read_text(encoding="utf-8")
    for rule in ("\n.browser {", "\n.info {", "\n.dock {", "\n.brow {"):
        assert rule not in css, f"{rule.strip()} is the shell and belongs in shared/shell.css"


def test_the_shell_carries_what_more_than_one_app_renders() -> None:
    css = (STATIC / "shared" / "shell.css").read_text(encoding="utf-8")
    for rule in ("\n.browser {", "\n.info {", "\n.dock {", "\n.brow {", "\n.pairline {"):
        assert rule in css, f"{rule.strip()} is rendered by more than one app and belongs here"


@pytest.mark.parametrize(
    ("name", "own"),
    [
        ("crate", ".scopewrap {"),
        ("studio", ".mixer {"),
        ("setbuilder", ".strow {"),
    ],
)
def test_each_app_sheet_owns_its_centre_panel(name: str, own: str) -> None:
    assert f"\n{own}" in APP_SHEETS[name].read_text(encoding="utf-8")


def test_the_three_routes_are_registered() -> None:
    assert sorted(apps.ROUTES) == ["/crate", "/set", "/studio"]
    assert apps.page_for("/nope") is None


def test_each_page_loads_the_skin_then_the_shell_then_itself() -> None:
    for route, app in apps.ROUTES.items():
        html = app.html()
        order = [html.index(href) for href in ("/skin.css", "/shared/shell.css", app.CSS[1])]
        assert order == sorted(order), f"{route} loads its sheets out of order"


def test_a_page_ships_one_centre_panel() -> None:
    """The Console kept all three panels in the DOM and hid two. A page per app has one, so a
    regression that re-merges them shows up here as a count, not as a rumour."""
    for route, app in apps.ROUTES.items():
        html = app.html()
        assert html.count('class="view') == 1, f"{route} ships more than one centre panel"
        assert 'class="view on"' in html


def test_no_view_imports_another_view() -> None:
    """The rule from the brief. Each app imports the shell and nothing else; a view that needed
    another view's function would have to promote it into shared/chrome.js first."""
    for name, path in APP_MODULES.items():
        source = path.read_text(encoding="utf-8")
        imports = re.findall(r"^import .* from '([^']+)'", source, re.M)
        assert imports, f"{name} imports nothing, not even the shell"
        for spec in imports:
            assert spec == "/shared/chrome.js", f"{name} imports {spec}, which is not the shell"

    # and the shell never defines or calls a view: the app hands its render in at boot. Prose in
    # a comment may still name one — that is history, not coupling — so the check is on the code.
    chrome = (STATIC / "shared" / "chrome.js").read_text(encoding="utf-8")
    code = re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", chrome, flags=re.S))
    for fn in ("renderBrowse", "renderMix", "renderSet"):
        assert not re.search(rf"function {fn}\b", code), f"the shell defines {fn}"
        assert not re.search(rf"\b{fn}\(", code), f"the shell calls {fn}"


def test_the_dock_and_the_crate_lid_are_shell_not_studio() -> None:
    """Both were the studio's job before the split, which left the other two pages showing two
    dashes and an empty dock forever. They are chrome state, so the shell renders them."""
    chrome = (STATIC / "shared" / "chrome.js").read_text(encoding="utf-8")
    assert "#miniA" in chrome and "#miniB" in chrome
    assert "function renderBrowser" in chrome
