# The GUI: a local web app, and three directions to pick from

Chris, 2026-12-11:

> "Let's start working on the gui. I haven't even opened this anywhere but here on conduit. Is it
> an app that lives on the computer? … I'd like to get it looking as good or better than what
> ChatGPT made."

The first front end this project has ever had. Everything so far has been reachable only through a
chat, which means the library, the ledger and the renders are real but invisible. This document
records the shape that was built, the three visual directions waiting on his eye, and the one
question still open: which of the three he wants.

---

## 0. Status — read this first

- **It is a local web app, not an installed application.** `djset serve --port 8777` starts a
  Python server on this machine; the UI is a static page in a browser. On the MacBook it is Chrome
  at `http://127.0.0.1:8777/`; on the iPhone it is Safari over Tailscale at the machine's tailnet
  address on the same port. Nothing is installed, signed, or submitted to anyone.
- **The three directions exist and are clickable, with real data.** `/design/a`, `/design/b`,
  `/design/c`. They are mockups in the honest sense — they read the real stores and render real
  values — but they do not yet write anything back to the ledger, the session or the renderer.
- **No dependency was added.** The server is `http.server` from the standard library. The front end
  is hand-written ES modules and CSS. There is no `npm`, no bundler, no `node_modules`, and no
  build step: the files the server sends are the files that were written.
- **The open question is which direction to build out.** Each one carries a different idea of what
  the tool is for (§3). Picking is Chris's call and it is a feel judgement, not a spec judgement.

---

## 1. What it is

One Python process serving two things:

- **`/api/bundle`** — one JSON document assembled from the stores: the library catalogue
  (`~/.local/share/djset/library/catalog.db`), the taste ledger (`taste/ledger.jsonl`), the six
  flavour definitions (`djset/effects/flavors/*.json`), and the current session record. Assembled
  in `djset/gui/data.py`.
- **`/api/peaks/<track_id>`** — a downsampled waveform envelope for one library track, decoded
  from its preview file on first request and cached in memory. This is what makes a tracklist look
  like music instead of a list of strings.
- **Static files** — per app: a stylesheet and a module under `static/<app>/`, plus the shell
  (`static/shared/shell.css`, `static/shared/chrome.js`), served as-is. The page markup itself is
  one template in `djset/gui/apps/page.py` and one fragment per app in `djset/gui/views/`.

`djset serve` is a normal CLI subcommand (`djset/cli.py`), so it starts the same way as
`djset render` or `djset loops`, and stops with Ctrl-C.

**The honesty rule the UI obeys:** where the data is missing, the field is `None` in the bundle and
a dash on the page. The pairings in the ledger have no audio left on this machine — the collection
those files came from is gone — so the pairing screens say so, in words, rather than drawing a
plausible waveform. A mockup that invents data cannot be judged, and a tool that invents data
cannot be trusted with a set.

---

## 2. Why a web app and not a desktop bundle

Because the same UI then works on the MacBook and on the iPhone with no second implementation, and
because a DJ's phone in a booth is the most useful second screen this tool will ever have.

The alternatives were considered and rejected on their costs:

- **Electron** — a 150 MB Chromium per install, a signing story, and an auto-update story, for a
  UI that is already HTML. It buys native menus and file dialogs that this tool does not need.
- **Tauri** — a Rust toolchain in the build path and a platform-specific bundle per OS, for the
  same result. The saving over Electron is install size on a machine that already has a browser.
- **A native macOS app** — Swift, and it dies the moment the answer is "I want it on the phone".

A local server also makes the phone case free: Tailscale already puts the iPhone on this machine's
network, so the GUI is one URL away with no app store, no TestFlight, no review.

The cost we accept: the server has to be running. That is one command, and it is the same command
that already owns the CLI.

---

## 3. The three directions

Same three screens in each — the crate, the pairing, the session — because they have to be
comparable. What differs is the **structure**, not the skin: each one is built around a different
answer to "what is this tool for".

### A — The Crate · `/design/a`

*A crate-first layout: the list is the interface.*

Genre facets down the left, a dense tracklist with inline waveforms in the middle, a build panel
that stays visible while you dig. It is the answer for a man who reads a crate by scanning it, and
who wants the pairing to stay in front of him while he looks for the next record. Highest
information density of the three; the closest to Serato or rekordbox in spirit.

### B — The Sleeve · `/design/b`

*Editorial, large-type, print for record culture: the verdict is the product.*

Serif display type, hairline rules, a lot of air, an oxblood accent. The pairing is set as a
**book spread** — two pages facing each other across a gutter, lead on the left, bed on the right
— and his keeper verdicts are set as **pull quotes**, because his words are the content, not a
comment field. Lowest density, highest ceremony. It is the answer for a tool whose real output is
a judgement, not a waveform.

### C — The Console · `/design/c`

*An instrument panel: fixed modules, stencilled labels, colour as an indicator.*

Persistent browser rail, two decks with a channel strip between them, six LED program buttons for
the flavours, a transport dock along the bottom with a master meter. Monospace throughout, 1px
rules, no rounded corners, amber only where something is armed. Every module stays in the same
place on every screen, which is what a panel is for. Closest to Traktor in spirit.

---

## 4. What each mockup is actually rendering

Nothing in any of the three is lorem ipsum. Every figure traces to a store:

| On screen | Comes from |
| --- | --- |
| Track titles, artists, albums, genres | `library/catalog.db`, 170 tracks |
| Tempo, Camelot key, LUFS, true peak, LRA, crest, onset, articulation, pulse, width, stereo class | the per-track analysis rows in the same catalogue |
| Waveforms | the preview files on disk, decoded on request and cached |
| Keepers, rejects, and the quoted verdicts | `taste/ledger.jsonl` — 9 keepers, 15 rejects, verbatim |
| The six flavours | `djset/effects/flavors/*.json` — identity, pingpong-lounge, exotica-bright, tape-bed, radio-edit, dub-smear |
| The session: 41 tracks, 150 BPM master, 8-bar transitions, energy curve | the stored session record |
| Pairing figures: master tempo 125.44, bed lock 76.68 cents, −13.05 LUFS, −1.00 dBTP | the keeper record for slot 08 in the ledger |

Where a figure is genuinely absent — a track with no detected tempo, the pairings whose source
audio is gone — the page shows `—` or says the source is gone. Both are deliberate.

---

## 5. What was decided

**C is the app.** The Console is the only direction built for *driving* rather than browsing, and
the objects it is built around — decks, a channel strip, flavour buttons, a transport — are the
objects the pipeline actually has.

The other two were not wasted and are not kept. **A's facet rail is a panel inside C** (the library
browser). **B's pull-quote treatment of his verdicts is a typography rule inside C** (the inspector's
`iverdict` block, set in the serif face at a size nothing else gets). Three trees would have been
three places to fix the same bug, so `/design/a` and `/design/b` are deleted.

**Also decided:** local web app; stdlib server, no build chain; port 8777; real data or an honest
dash, never a stand-in; every write goes through the code path the CLI uses, so the GUI cannot
drift from it.

---

## 5a. What the measurements changed

The mockup looked right and was not an instrument. These are the things that only showed up when
the page was driven, and the numbers that decided them.

| Symptom | Measured | Cause | Fix |
| --- | --- | --- | --- |
| Deck preview stuck on NO SIGNAL on a cold load | 2,036 non-blank canvas pixels against 26,386 in a drawn one | `loadPeaks` returned a cached `null` from an `async` function, so a concurrent caller threw on `.then` and killed the re-render | cache the pending promise; an unhandled rejection now writes `boot failed` onto the page |
| Meter read −11.8 while nothing played | clock 0:00.0, deck NO SIGNAL, meter showing level | the bar was drawn from the track's measured LUFS, which is not a level | an AnalyserNode on the real output; silence draws an empty meter and `—` |
| Column headers invisible | `.bhead` box height 6px | `.browser` was a four-row grid with five children, so the header landed in an implicit row and collapsed | five explicit rows, 18px for the header |
| Deck title cut to "Dol" | title column starved by the artist column | `auto 1fr auto` gave the artist the flexible column | the title gets the flexible column, the artist truncates |
| Micro-labels below readable contrast | `--ink-3` 4.81:1 on the selected row, disabled PLAY 2.3:1, canvas placeholder 6.81:1 | three separate inks, none chosen against the surface it sat on | 7.07:1 / 5.4:1 / 8.47:1 — AAA for text this small, measured with the WCAG formula, not eyeballed |

**The inspector scrolls, and that is not cosmetic.** `.info` had `overflow-y: auto` but no
bounded height, so its grid row grew to the content's height and `.main`'s `overflow: hidden`
clipped it: the headphones block rendered, correct, and unreadable below the basis line — no
scrollbar, no way to reach the reason. Fixed with `grid-template-rows: minmax(0, 1fr)` on `.main`
and `min-height: 0` on the panel, which is what lets a grid child shrink below its content.
Measured after the fix: `#info` clientHeight 664 against scrollHeight 1444, `canScroll` true, and
all three earcup buttons inside the panel once scrolled to. At 1440x600: 482 against 1444, block
fully visible. At 390x844 the page scrolls instead, which is correct for a phone.

Phone, 390x844: `documentElement.scrollWidth` 390 with no element past the right edge, and the
transport bar sitting exactly on the bottom edge (top 760, height 84). Rows went from 30px to 42px
and chips from 24px to 32px because a thumb is not a cursor.

---

## 6. The headphone correction is a measurement of a configuration

`djset/headphones` used to treat a device as having one curve. It does not: a curve measures
device x connection x ANC, and for Beats Studio Pro the catalogue holds one measured
configuration (Bluetooth) and two that were never measured (USB-C, 3.5 mm). The CLI says so. The
page has to say the same thing, in the same words, or the inspector becomes a surface that shows
a fact about *his* headphones when it has a fact about *one configuration of* them.

**One sentence, one function.** `djset.headphones.describe(resolution)` returns

| basis | the line |
| --- | --- |
| measured | `measured on bluetooth` |
| assumed | `ASSUMED — measured on bluetooth, not usb-c` |
| unmeasured | `NOT MEASURED on usb-c` |

`djset headphones show` prints it and `GET /api/bundle` carries it. Before this there were two
formatters with different wording for the same fact (`bluetooth (measured)` in one, `measured on
bluetooth` in the other) — exactly the drift that lets a page drift away from the CLI. The words
are fixed; a caller that wants emphasis changes the styling, not the sentence.

**The connection comes from the resolver, not from JavaScript.** The server asks macOS
(`modes.detect()`, cached 30s) which transport the default output is on, and hands the answer to
`modes.resolve`. There is no second mapping of CoreAudio strings in the front end, and no manual
override in the UI: an override would be one more way to claim a measurement.

**Which device.** The stored choice, else the device the machine names (only when exactly one
catalogue entry matches), else **nothing at all** — the panel asks, with an empty picker, and
claims nothing until he picks. Falling back to the catalogue's first entry would put a real
HD 600 curve next to a pair of Beats.

**Weight is the point.** Measured is a plain line with a green rule; assumed is amber; unmeasured
is `--red-ink` at 600 weight behind a `!` with a red rule. Measured contrast, on the panel's own
background: 11.9:1 / 8.07:1 / 7.47:1. An unmeasured curve must not read like a detail.

**The live output is its own line.** `detected` says what macOS reports as the default output
right now, which is a fact about the cable rather than about the curve. It gets its own line
above the basis, and it is not folded into the reason:

| what the machine says | the line |
| --- | --- |
| a headphone path | `output now · Beats Studio Pro · bluetooth` (green) |
| internal speakers / a virtual device | `output now · MacBook Air Speakers — not a headphone path, so this correction is not reaching your headphones` (amber) |
| did not answer | `output now · the machine could not be asked which output is live` (italic, muted) |

Contrast measured on the panel background: 13.18 / 9.63 / 8.96. The line is deliberately
smaller than the basis and carries no left rule, so it cannot be read as a second verdict.

This also fixed a sentence that had become false: `modes.resolve(profile, None)` says *"no
connection was specified"*, which is right for a command line that omitted `--connection` and
wrong for a console that asked macOS and got speakers. `resolve(..., unstated_reason=...)` lets
the caller supply the true clause — the GUI passes "the machine reports MacBook Air Speakers as
the live output, which is not a headphone path" — and drops the "name the connection" advice,
which is not addressable from a page. The default is unchanged, so `djset headphones show` still
says what it always said.

There is no fuzzy match between the CoreAudio device name and the catalogue id. Naming
differences would make it cry wolf, and a warning that fires on `Beats Studio Pro` vs
`Beats Studio Pro (Chris)` is worse than no warning. The page shows both facts and lets him see
the mismatch.

**The three USB-C profiles are his setting, not a reading.** Beats Signature, Entertainment and
Conversation are chosen with the button on the earcup; the Mac cannot see which one is set. They
are buttons in the panel, labelled `USB-C only · EQ profile on the earcup — your setting, the Mac
cannot read it`, stored in `~/.local/share/djset/gui/settings.json`. Setting one does **not**
change the basis: the panel still says `NOT MEASURED on usb-c` afterwards, which is the whole
test.

**Nothing here gates anything.** No render and no verdict consults this block. The integration
test posts a verdict while the curve is unmeasured and checks the ledger line landed.

**Looking at the states you cannot plug in.** There are three bases and one machine, so the
panel was driven against a throwaway harness that imports `djset.gui.server` with a single
monkeypatch — `data.detected_output` returning a `Detected` for a chosen transport — and serves
on another port. The resolver, the catalogue and the page are the real ones; only the answer to
"which transport is the output on" is a fixture. Nothing in the product reads an override, because
an override in the UI would be one more way to claim a measurement.

---

## 7. Running it

```
djset serve --port 8777
```

- `http://127.0.0.1:8777/` — the console
- `/api/bundle` — the whole page state in one response
- `/api/audio/<track_id>` — the preview file, with Range support
- `/api/peaks/<track_id>` — decoded peaks, tempo grid, duration
- `POST /api/verdict`, `POST /api/session`, `POST /api/render` — the three writes
- `POST /api/headphones` — which device, and which earcup EQ profile he has set

The old `/design/a` and `/design/b` paths 301 to `/`, so a bookmark does not become a 404.

### Three apps, one port

The Console became three apps — a crate browser at `/crate`, a mashup studio at `/studio`, a set
builder at `/set` — and `/` is a launcher that names them. The split is in the code, not in the
front door: one process, one port, three routes. Chris drives this from a phone over Tailscale, and
three servers would be three things to start and three ways to be half up.

Each app owns a module (`djset/gui/apps/crate.py`, `studio.py`, `setbuilder.py`), a page fragment
(`djset/gui/views/`), a stylesheet (`static/<app>/<app>.css`) and a module script
(`static/<app>/<app>.js`). They share two things and no more: the shell — the crate lid, the
inspector, the transport dock and their JavaScript — and the family skin. No app imports another;
the one hook a view fills is its own render, handed to `bootChrome`, and the shell never names a
view function. A test holds that, because "no view imports another view" is a rule that decays
silently.

The set builder reads and writes the same project store the studio renders from. It has no store
of its own: a set edited there is the set the studio sees, and a second copy would be a second
truth.

**What the split cost, measured.** `console.css` (1,080 lines) became `shared/shell.css` (193
rules), `crate/crate.css` (29), `studio/studio.css` (76) and `setbuilder/setbuilder.css` (46).
`console.js` (1,674 lines) became `shared/chrome.js` (849) and the three modules (62 / 502 / 326).
Two things turned out to be shared and were promoted rather than duplicated: the dock's A/B
minis, which the studio used to draw and which left the other two pages showing two dashes
forever, and `.pairline`, the inspector's ledger line, which was written for the studio's pairing
panel but renders on all three pages. Both were found by the diff, not by reading.

**The acceptance test is the same measurement as the skin lift.** Each of the three views was
captured in the old Console, then each new page was captured, and the two were diffed element by
element — computed style and box, only what is actually on screen (the Console kept all three
panels in the DOM and hid two, so counting hidden nodes would have compared panels nobody sees).

| view | elements before | elements after | style values that moved | boxes that moved |
| --- | --- | --- | --- | --- |
| crate browser | 1,754 | 1,754 | 2 | 5 |
| mashup studio | 1,827 | 1,827 | 2 | 5 |
| set builder | 2,669 | 2,669 | 2 | 5 |

The two values that moved on every page are the status strip's tag (`console` → `crate` /
`studio` / `set`) and the margin-left that follows from its new width, plus the five boxes the
narrower tag shifts with it. Nothing else moved anywhere, and the first run of the diff is what
caught the two promotions above: before them it showed 17 values on two pages and 38 boxes on the
studio.

The controls were driven for real as well, because a split can leave every pixel in place and wire
a button to nothing. The studio rendered Fischerspooner's *Emerge* over The Polyphonic Spree's
*Love My Way* from the page itself: `-13.02 LUFS · -1.00 dBTP · 125.00 BPM · stretch 3.2% · bed
lock 6.9 ms`, offered `prefer A` / `prefer B`, and wrote a `keep` line to the ledger. The set
builder listed 41 entries and 82 dead-entry rows, and moving a row up reordered the set and
re-derived the grid, with the toast naming the new count.

### The look is shared, not owned

`/skin.css` is not a file in this repository. The family skin lives at
`~/.hermes/share/skin/skin.css` and every app serves it at that path, resolving `$DJ_SKIN` first
so a test or a fork can point somewhere else. What the Console invented — the crate lid, the
scope, the decks and mixer, the set strip, the inspector, the transport dock — stayed in this
repo, and each page loads the skin before its own sheet.

That split is why `console.css` went from 1,246 to 1,101 lines while the skin holds 197: the
tokens, the type scale, the shell grid, the status strip, the panel grid, the panel header and
the chip moved out, and the family's other apps can now read the same file instead of reaching
into this repo's working tree for it.

The acceptance test was measured, not eyeballed. The live page was driven in headless Chrome
through the DevTools Protocol, and the computed style of every element was recorded twice — once
with the look still in `console.css`, once after it moved out — along with its box. 3,072
elements × 46 properties = 141,312 values, and every one of them is identical; 0 of 3,072 boxes
moved. The harness was proved able to see a change by serving a skin with two tokens altered,
which produced 5,835 differing values. A missing skin is loud rather than silent: the route
answers with an empty stylesheet carrying the reason and the terminal names the path it looked
for.

Port 8777 was chosen against the fleet already running on this machine: 9119 (Hermes gateway),
8420/8421 (TencentDB), 8080 (SearXNG), 30000 (Foundry). It collides with none of them.