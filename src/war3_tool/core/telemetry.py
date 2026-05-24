from __future__ import annotations

import json
import logging
import platform
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from war3_tool import __version__
from war3_tool.core.paths import ensure_data_dir

LOGGER = logging.getLogger(__name__)
INSTALL_ID_FILE_NAME = "anonymous_install.json"


class TelemetryEvent(StrEnum):
    START = "start"
    HEARTBEAT = "heartbeat"
    STOP = "stop"


@dataclass(frozen=True)
class AnonymousInstallIdStore:
    data_dir: Path | None = None

    @property
    def path(self) -> Path:
        base_dir = self.data_dir if self.data_dir is not None else ensure_data_dir()
        return base_dir / INSTALL_ID_FILE_NAME

    def get_or_create(self) -> str:
        existing_id = self._read_existing_id()
        if existing_id is not None:
            return existing_id

        install_id = str(uuid4())
        self._write_id(install_id)
        return install_id

    def _read_existing_id(self) -> str | None:
        try:
            raw_payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

        install_id = raw_payload.get("anonymous_install_id")
        if not isinstance(install_id, str):
            return None

        try:
            return str(UUID(install_id))
        except ValueError:
            return None

    def _write_id(self, install_id: str) -> None:
        payload = {
            "anonymous_install_id": install_id,
            "created_at": datetime.now(UTC).isoformat(),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_suffix(".tmp")
        temp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temp_path.replace(self.path)


@dataclass(frozen=True)
class UsageTelemetryClient:
    server_base_url: str | None
    timeout_seconds: float = 2.0

    def send_event(self, event: TelemetryEvent, anonymous_install_id: str) -> bool:
        if not self.server_base_url:
            return False

        payload = self._build_payload(event, anonymous_install_id)
        request = Request(
            self._event_url(event),
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                return 200 <= response.status < 300
        except (OSError, URLError) as exc:
            LOGGER.debug("Usage telemetry event failed: %s", exc)
            return False

    def _event_url(self, event: TelemetryEvent) -> str:
        return f"{self.server_base_url.rstrip('/')}/api/telemetry/{event.value}"

    def _build_payload(self, event: TelemetryEvent, anonymous_install_id: str) -> dict[str, Any]:
        return {
            "event": event.value,
            "anonymous_install_id": anonymous_install_id,
            "app_version": __version__,
            "os": platform.system(),
            "os_version": platform.version(),
            "timestamp": datetime.now(UTC).isoformat(),
        }


class UsageTelemetryService:
    def __init__(
        self,
        client: UsageTelemetryClient,
        store: AnonymousInstallIdStore | None = None,
    ) -> None:
        self._client = client
        self._store = store if store is not None else AnonymousInstallIdStore()
        self.anonymous_install_id = self._store.get_or_create()

    def start(self) -> bool:
        return self._client.send_event(TelemetryEvent.START, self.anonymous_install_id)

    def heartbeat(self) -> bool:
        return self._client.send_event(TelemetryEvent.HEARTBEAT, self.anonymous_install_id)

    def stop(self) -> bool:
        return self._client.send_event(TelemetryEvent.STOP, self.anonymous_install_id)
