"""One page per app, built from one shell.

The three apps show the same chrome — the crate lid, the inspector, the transport dock, the status
strip — and differ only in the centre panel, the title, the stylesheet and the module. So the
template takes those four and nothing else, and a page cannot quietly grow its own shell.
"""

from __future__ import annotations

from pathlib import Path

VIEWS = Path(__file__).resolve().parent.parent / "views"

TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>djset — {title}</title>
<meta name="color-scheme" content="dark">
<!-- The family skin first: tokens, type scale, shell, status strip, panel grid, chip.
     Served from ~/.hermes/share/skin/skin.css, not from this app. -->
<link rel="stylesheet" href="/skin.css">
{css}
</head>
<body>
<div class="app" id="app">

  <div class="strip">
    <span class="logo">djset</span>
    <span class="tag">{tag}</span>
    <nav class="tabs" id="tabs">
      <button data-go="browse" class="{on_browse}">Browse</button>
      <button data-go="mix" class="{on_mix}">Mix</button>
      <button data-go="set" class="{on_set}">Set</button>
    </nav>
    <div class="strip-right" id="stripRight"></div>
  </div>

  <div class="main">

    <section class="browser">
      <div class="panelhead">Library <span id="libCount">—</span></div>
      <div class="bsearch">
        <svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="6.6" cy="6.6" r="4.4"/><path d="M10 10l4 4"/></svg>
        <input id="q" placeholder="FIND" autocomplete="off" spellcheck="false" aria-label="find a track">
      </div>
      <div class="bchips" id="bchips"></div>
      <div class="bhead" aria-hidden="true">
        <span>Title</span><span>BPM</span><span>Key</span>
      </div>
      <div class="blist" id="blist"></div>
    </section>

    <section class="center" id="center">

{view}

    </section>

    <aside class="info" id="info"></aside>
  </div>

  <div class="dock">
    <div class="mini" id="miniA"><span class="lbl">A</span><b>—</b></div>
    <div class="transport">
      <button id="play" class="tp" aria-label="play"><span class="tri">▶</span><span class="pause">❙❙</span></button>
      <div class="tinfo">
        <b id="npTitle">—</b>
        <span id="npArtist">—</span>
      </div>
      <div class="scrub" id="scrub"><div id="scrubfill"></div></div>
      <div class="clock" id="clock">0:00.0</div>
    </div>
    <div class="mini right" id="miniB"><b>—</b><span class="lbl">B</span></div>
    <div class="meter">
      <span class="lbl">Master</span>
      <div class="bars" id="meterBars"></div>
      <b id="meterVal">—</b>
    </div>
  </div>

</div>

<div class="toast" id="toast" role="status" aria-live="polite"></div>
<audio id="player" preload="none"></audio>
<script type="module" src="{js}"></script>
</body>
</html>
"""


def render(name: str, title: str, tag: str, view: str, css: tuple[str, ...], js: str) -> str:
    """The page for one app: its title, tag, stylesheets, module and centre panel."""
    panel = (VIEWS / f"{view}.html").read_text()
    links = "\n".join(f'<link rel="stylesheet" href="{href}">' for href in css)
    return TEMPLATE.format(
        title=title,
        tag=tag,
        css=links,
        js=js,
        view=panel.rstrip("\n"),
        on_browse="on" if name == "crate" else "",
        on_mix="on" if name == "studio" else "",
        on_set="on" if name == "setbuilder" else "",
    )
