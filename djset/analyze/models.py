from __future__ import annotations

import os
from pathlib import Path
import sqlite3
from typing import Any
import urllib.error
import urllib.request

from djset.config import Config
from djset.errors import LicenceNotAccepted, ModelMissing, UsageError
from djset.store.queries import get_model_licences, record_model_licence

_SKEY_URL = "https://raw.githubusercontent.com/deezer/skey/main/skey/models/skey.pt"
_USER_AGENT = "djset/0.1.0"
_FETCH_TIMEOUT_S = 60
_CHUNK_BYTES = 65536

MODELS: dict[str, dict[str, Any]] = {
    "skey": {
        "repo": "deezer/skey",
        "path": "skey/models/skey.pt",
        "target": "models/skey.pt",
        "clause": (
            "The MIT license does not apply to the model weights in skey.pt. "
            "You may use the model weights only for non-commercial research purposes."
        ),
    },
    "allin1": {
        "repo": "mir-aidj/all-in-one",
        "path": None,
        "target": "models/allin1",
        "clause": (
            "No licence is stated by the authors for the model weights. Personal use only."
        ),
    },
}


def _require_model(model_id: str) -> dict[str, Any]:
    """Return model metadata or raise UsageError for an unknown model_id."""
    if model_id not in MODELS:
        raise UsageError(f"Unknown model: {model_id!r}")
    return MODELS[model_id]


def model_path(cfg: Config, model_id: str) -> Path:
    """Return the local filesystem path for a model's weights."""
    meta = _require_model(model_id)
    return cfg.models_dir / Path(meta["target"]).name


def is_accepted(conn: sqlite3.Connection, model_id: str) -> bool:
    """Return True when a licence acceptance row exists for model_id."""
    return model_id in get_model_licences(conn)


def is_present(cfg: Config, model_id: str) -> bool:
    """Return True when the model file exists and is non-empty."""
    path = model_path(cfg, model_id)
    return path.is_file() and path.stat().st_size > 0


def status(cfg: Config, conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return presence, acceptance, and licence clause status for all models."""
    licences = get_model_licences(conn)
    return [
        {
            "model_id": model_id,
            "present": is_present(cfg, model_id),
            "accepted": model_id in licences,
            "clause": str(meta["clause"]),
        }
        for model_id, meta in MODELS.items()
    ]


def fetch_model(
    cfg: Config,
    conn: sqlite3.Connection,
    model_id: str,
    accept_licence: bool,
) -> Path:
    """Explicitly fetch model weights after licence acceptance and record it."""
    meta = _require_model(model_id)
    clause = str(meta["clause"])

    if not accept_licence:
        raise LicenceNotAccepted(clause)

    if model_id == "allin1":
        raise ModelMissing(
            "allin1 weights are distributed as a torch-hub bundle; not fetched by this build"
        )

    dest = model_path(cfg, model_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest.with_name(f"{dest.name}.part")

    request = urllib.request.Request(_SKEY_URL, headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=_FETCH_TIMEOUT_S) as response:
            with part_path.open("wb") as fh:
                while True:
                    chunk = response.read(_CHUNK_BYTES)
                    if not chunk:
                        break
                    fh.write(chunk)
        if not part_path.is_file() or part_path.stat().st_size <= 0:
            raise ModelMissing(f"Downloaded {model_id} model file is empty")
        os.replace(part_path, dest)
    except ModelMissing:
        part_path.unlink(missing_ok=True)
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        part_path.unlink(missing_ok=True)
        raise ModelMissing(f"Failed to download {model_id} model: {exc}") from exc
    except Exception as exc:
        part_path.unlink(missing_ok=True)
        raise ModelMissing(f"Failed to download {model_id} model: {exc}") from exc

    accepted_by = os.environ.get("USER", "unknown")
    record_model_licence(conn, model_id, clause, accepted_by)
    return dest
