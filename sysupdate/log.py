"""Console + daily log file. Plain, short English messages."""

import logging
import sys
from datetime import datetime
from pathlib import Path

_LOGGER = None


def get(root: Path = None) -> logging.Logger:
    global _LOGGER
    if _LOGGER:
        return _LOGGER
    logger = logging.getLogger("sysupdate")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(console)

    if root:
        log_dir = Path(root) / "logs"
        log_dir.mkdir(exist_ok=True)
        file_handler = logging.FileHandler(
            log_dir / f"run-{datetime.now():%Y%m%d}.log", encoding="utf-8")
        file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(file_handler)

    # Make console output safe for Windows code pages.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    _LOGGER = logger
    return logger
