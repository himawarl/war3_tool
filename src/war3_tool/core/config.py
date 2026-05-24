from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppConfig:
    name: str = "War3 Tool"
    data_dir: Path = Path.home() / ".war3_tool"
    telemetry_server_base_url: str | None = None
    telemetry_heartbeat_interval_ms: int = 60_000


config = AppConfig()
