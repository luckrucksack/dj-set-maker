# djset

Headless analysis core for a DJ library tool.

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
