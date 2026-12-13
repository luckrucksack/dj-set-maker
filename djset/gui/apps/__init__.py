"""The three apps the Console became, behind one launcher.

The split is in the code, not in the front door. Chris drives this from a phone over Tailscale and
has said his whole stack exists to lower his cognitive load; three servers on three ports would be
three things to start, three things to remember and three ways to be half up. So one process, one
port, three routes, and a landing page that names them.

Each app owns its module, its page fragment, its stylesheet and its module script. They share the
shell (`/shared/shell.css`, `/shared/chrome.js`) and the family skin, and no app imports another.
"""

from __future__ import annotations

from . import crate, setbuilder, studio
from .page import render

APPS = {app.NAME: app for app in (crate, studio, setbuilder)}

# Route -> app. `/set` is the set builder's public name; the module is `setbuilder` because `set`
# is a builtin and a module named that reads badly at every import site.
ROUTES = {app.ROUTE: app for app in APPS.values()}

LANDING = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>djset</title>
<meta name="color-scheme" content="dark">
<link rel="stylesheet" href="/skin.css">
<link rel="stylesheet" href="/shared/shell.css">
</head>
<body>
<div class="app launch-app">
  <div class="strip">
    <span class="logo">djset</span>
    <span class="tag">three apps, one port</span>
    <div class="strip-right"></div>
  </div>
  <div class="launch">
{cards}
  </div>
</div>
</body>
</html>
"""

CARD = """    <a class="lcard" href="{route}">
      <b>{title}</b>
      <span>{blurb}</span>
    </a>"""


def landing() -> str:
    cards = "\n".join(
        CARD.format(route=app.ROUTE, title=app.TITLE, blurb=app.BLURB)
        for app in (crate, studio, setbuilder)
    )
    return LANDING.format(cards=cards)


def page_for(route: str) -> str | None:
    app = ROUTES.get(route)
    return app.html() if app else None
