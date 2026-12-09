"""Logging reflscan: ke konsol, dan ke satu file logs/{command}_{ts}.log per perintah."""

import logging
from datetime import datetime, timezone
from pathlib import Path

LOG_DIR = Path("logs")
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def get_logger(name: str = "reflscan") -> logging.Logger:
    """Logger anak; handler hanya dipasang sekali di induk `reflscan`."""
    root = logging.getLogger("reflscan")
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(handler)
        root.setLevel(logging.INFO)
        root.propagate = False
    return logging.getLogger(name)


def attach_command_log(command: str) -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = LOG_DIR / f"{command}_{ts}.log"

    root = logging.getLogger("reflscan")
    get_logger()
    for existing in list(root.handlers):
        if isinstance(existing, logging.FileHandler):
            root.removeHandler(existing)
            existing.close()

    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter(_FORMAT))
    root.addHandler(handler)
    return path
