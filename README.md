# djset

A recorded-mix production studio, not a live DJ tool: sequence a set from a library, shape each
transition, and render one continuous mix. A second mode builds mashups from separated stems.

**Repo:** https://github.com/luckrucksack/dj-set-maker — MIT.

```bash
git clone https://github.com/luckrucksack/dj-set-maker && cd dj-set-maker
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/python -m djset --help          # 14 command groups
.venv/bin/python -m pytest tests -q       # the suite is the spec
```

`ffmpeg` and `ffprobe` must be on `PATH`. No Apple Music, no Music.app, no AppleScript.

## Install

Base install (store, scan, probe):

```bash
pip install -e .
```

With neural analysis extras:

```bash
pip install -e ".[analyze]"
```

With test dependencies:

```bash
pip install -e ".[dev]"
```

## Commands

```bash
python -m djset db init
python -m djset scan tests/fixtures --json
python -m djset analyze --all --json
python -m djset show <track_id> --json
python -m djset models list --json
python -m pytest tests -q
DJSET_BENCH=1 python -m pytest tests/acceptance -q
python -m djset bench run --manifest bench/manifest.csv --json
python -m djset lastfm sync --user <name>   # once; then just `lastfm sync`
python -m djset lastfm status --json
```

Last.fm history lives outside the repo (`~/.local/share/djset/lastfm/`) — see
[docs/lastfm.md](docs/lastfm.md).
