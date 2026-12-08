from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass(slots=True)
class Config:
    """Runtime configuration resolved from CLI overrides and environment."""

    db_path: Path
    models_dir: Path
    jobs: int = 1
    sr: int = 22050

    @classmethod
    def resolve(
        cls,
        *,
        db_path: Path | str | None = None,
        models_dir: Path | str | None = None,
        jobs: int = 1,
        sr: int = 22050,
    ) -> Config:
        """Resolve paths from explicit overrides, environment variables, and defaults.

        The default database is the *project store*: it holds whatever was indexed into it,
        and nothing else. On this machine that is the 55 candidate files under
        ``~/Music/djset-candidates/``. The preview corpus in ``~/.local/share/djset/library/
        previews/`` (172 files) is a different population and is **not** in it, so a command
        run against the default store sees 55 tracks and answers as if that were everything.
        Preview work points ``--db`` at its own store (W16: ``library/previews-store.db``);
        ``djset library *`` is a third thing again, writing ``library/catalog.db``.
        """
        if db_path is not None:
            resolved_db = Path(db_path).expanduser()
        elif env_db := os.environ.get("DJSET_DB"):
            resolved_db = Path(env_db).expanduser()
        elif xdg_data_home := os.environ.get("XDG_DATA_HOME"):
            resolved_db = Path(xdg_data_home).expanduser() / "djset" / "library.db"
        else:
            resolved_db = Path.home() / ".local" / "share" / "djset" / "library.db"

        if models_dir is not None:
            resolved_models = Path(models_dir).expanduser()
        elif env_models := os.environ.get("DJSET_MODELS_DIR"):
            resolved_models = Path(env_models).expanduser()
        else:
            resolved_models = _REPO_ROOT / "models"

        return cls(
            db_path=resolved_db,
            models_dir=resolved_models,
            jobs=jobs,
            sr=sr,
        )
