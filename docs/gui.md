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
- **Static files** — the three designs, each a directory of `index.html` + CSS + JS, served
  as-is.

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

## 5. What was decided, and what is still open

**Decided:** local web app; stdlib server; no build chain; port 8777; three directions as static
pages under one server; real data or an honest dash, never a stand-in.

**Open, and it is Chris's:** which direction to build out. The recommendation is to pick the
structure and then let the other two inform the details — the spread from B is worth keeping
wherever the pairing lives, and C's fixed module grid is worth keeping for anything that gets
driven in a dark room.

**Next, once he picks:** wire the chosen direction to write — verdicts to the ledger, session
edits to the store, a render button that calls the real pipeline — and retire the two that lose.

---

## 6. Running it

```
djset serve --port 8777
```

- `http://127.0.0.1:8777/design/a` — The Crate
- `http://127.0.0.1:8777/design/b` — The Sleeve
- `http://127.0.0.1:8777/design/c` — The Console

Port 8777 was chosen against the fleet already running on this machine: 9119 (Hermes gateway),
8420/8421 (TencentDB), 8080 (SearXNG), 30000 (Foundry). It collides with none of them.
