"""The local web front end: one stdlib server, three static design directions.

Nothing here is an install. `djset serve` starts a threaded ``http.server`` on
localhost, hands out the design pages as plain files, and answers a handful of
read-only JSON endpoints built from the stores this machine already has:

* ``~/.local/share/djset/library/catalog.db`` — the preview corpus (170 analysed
  30 s files) with the curation table beside it;
* ``library/previews/*.json`` — the per-file sidecars carrying the real
  artist / title / album / genre;
* ``~/.local/share/djset/library.db`` — the project store, i.e. the mix sets,
  projects and their real beat-aligned order;
* ``~/.local/share/djset/taste/ledger.jsonl`` — what he kept, rejected and said;
* ``djset/effects/flavors/*.json`` — the six shipped flavors.

The front end is deliberately dependency-free: no npm, no bundler, no framework.
The repository's own venv has no web framework installed and the brief says not
to add one for a static page, so the server is ``http.server`` and the pages are
ES modules the browser loads directly.
"""

__all__ = ["data", "server"]
