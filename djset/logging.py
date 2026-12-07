from __future__ import annotations

import logging
import os
import sys


def configure(level: str | None = None) -> logging.Logger:
    """Configure djset logging to stderr using level, DJSET_LOG, or WARNING."""
    raw_level = level if level is not None else os.environ.get("DJSET_LOG", "WARNING")
    level_name = raw_level.strip().upper() or "WARNING"
    numeric_level = getattr(logging, level_name, None)
    if not isinstance(numeric_level, int):
        numeric_level = logging.WARNING

    logger = logging.getLogger("djset")
    logger.setLevel(numeric_level)

    for existing in list(logger.handlers):
        logger.removeHandler(existing)

    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(numeric_level)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    logger.addHandler(handler)
    return logger
