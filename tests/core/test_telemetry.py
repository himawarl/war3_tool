from pathlib import Path
from uuid import UUID

from war3_tool.core.telemetry import (
    AnonymousInstallIdStore,
    TelemetryEvent,
    UsageTelemetryClient,
)


def test_anonymous_install_id_is_created_and_reused(tmp_path: Path) -> None:
    store = AnonymousInstallIdStore(tmp_path)

    install_id = store.get_or_create()
    reused_install_id = store.get_or_create()

    assert UUID(install_id).version == 4
    assert reused_install_id == install_id


def test_invalid_anonymous_install_id_is_replaced(tmp_path: Path) -> None:
    store = AnonymousInstallIdStore(tmp_path)
    store.path.write_text('{"anonymous_install_id": "not-a-uuid"}', encoding="utf-8")

    install_id = store.get_or_create()

    assert UUID(install_id).version == 4
    assert install_id != "not-a-uuid"


def test_telemetry_client_is_noop_without_server_url() -> None:
    client = UsageTelemetryClient(server_base_url=None)

    assert client.send_event(TelemetryEvent.START, "00000000-0000-4000-8000-000000000000") is False
