# music — an LLM-facing music bridge for YouTube Music

One CLI, one backend: `music yt` reads and curates **YouTube Music** through
`ytmusicapi`.

No daemon, no Electron, no browser automation. Every command is a one-shot
invocation. `--json` on any command for machine-readable output.

```
music --json yt playlists
```

---

## Install state

```
CLI      ~/.local/bin/music          (shim, on PATH)
code     ~/.config/music/music.py    (single file, stdlib + ytmusicapi only)
venv     ~/.config/music/venv        (Python 3.14.0, ytmusicapi 1.12.4)
auth     ~/.config/music/ytmusic_headers.json   (mode 600, local only, never committed)
dumps    ~/.config/music/library/    (JSON + markdown library snapshots)
```

Reinstalling the venv from scratch:

```sh
/usr/local/bin/python3 -m venv ~/.config/music/venv
~/.config/music/venv/bin/pip install ytmusicapi
```

---

## YouTube Music (`music yt`)

### Auth

Public commands (`music yt search`, `music yt playlist <public id>`) work
without authentication. Commands touching your personal library require a
local auth file stored at `~/.config/music/ytmusic_headers.json` (mode `600`,
kept outside version control). See the `ytmusicapi` documentation for setup
options.

### Commands

```sh
music yt status                       # auth state + account
music yt playlists                    # library playlists, with ids and counts
music yt playlist "Late Night"        # tracks in one playlist (name or id)
music yt search "boards of canada" --type songs --limit 10
music yt library                      # dump EVERYTHING to JSON + markdown
music yt create "Rainy Sunday" --tracks VIDEOID,VIDEOID
music yt add   "AI · Rainy Sunday" VIDEOID
music yt remove "AI · Rainy Sunday" VIDEOID
```

`music yt library` writes:

```
~/.config/music/library/ytmusic_library.json    full structured dump
~/.config/music/library/ytmusic_library.md      readable version, for an LLM to read
```

`music yt search` and `music yt playlist` on a public id work **without** auth.
Everything touching *your* library requires the local auth file.

### The hard rule

Existing playlists are never modified, reordered or deleted. `music yt add` and
`music yt remove` refuse any playlist whose title does not start with the AI
prefix (`AI · ` by default, override with `MUSIC_AI_PREFIX`). `music yt create`
adds the prefix automatically. That way anything an LLM made is obvious in the
YouTube Music UI, and nothing it did can damage a hand-built playlist.

---

## Verification

Proven with real output on this machine:

- `yt search`, `yt playlist <public id>`, `yt status` — live against YouTube Music
- `yt auth` — rejects a bad header block with the API's own error text
- `music.py` compiles clean; `music local` is rejected as an invalid backend
  (`choose from yt`), so no Apple/Music.app code path survives

Not yet exercised, because each needs the local auth file:

- `yt library`, `yt playlists`, `yt create/add/remove`

## Troubleshooting

**`music: not authenticated`** — no local auth file at
`~/.config/music/ytmusic_headers.json`.

**`music: no playlist matching "x"`** — playlist names are matched
case-insensitively and by substring; the id form always works.

**`music: refusing to ... playlist 'X'`** — the hard rule. Create a new
prefixed playlist instead.

**`music: could not load .../ytmusic_headers.json`** — the saved auth file is
corrupt or expired. Refresh it locally.
