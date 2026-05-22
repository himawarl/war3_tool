from __future__ import annotations

from pathlib import Path

from war3_tool.core.config import config


def ensure_data_dir() -> Path:
    config.data_dir.mkdir(parents=True, exist_ok=True)
    return config.data_dir
