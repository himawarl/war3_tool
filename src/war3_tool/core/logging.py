from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from war3_tool.core.paths import ensure_data_dir

LOG_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"


def configure_logging() -> None:
    log_dir = ensure_data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "war3_tool.log"

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    if any(isinstance(handler, RotatingFileHandler) for handler in root_logger.handlers):
        return

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=1_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(logging.Formatter(LOG_FORMAT))
    root_logger.addHandler(file_handler)
