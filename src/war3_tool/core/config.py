from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppConfig:
    name: str = "War3 Tool"
    data_dir: Path = Path.home() / ".war3_tool"


config = AppConfig()
