from __future__ import annotations

import sys
from ctypes import windll
from importlib import resources
from pathlib import Path
from tempfile import gettempdir

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from war3_tool.core.config import config
from war3_tool.core.logging import configure_logging
from war3_tool.core.registry import discover_tools
from war3_tool.core.telemetry import UsageTelemetryClient, UsageTelemetryService
from war3_tool.core.theme import ThemeManager
from war3_tool.ui.main_window import MainWindow

APP_USER_MODEL_ID = "war3_tool.desktop.toolbox"
SINGLE_INSTANCE_LOCK_NAME = "war3_tool_single_instance.lock"


def load_app_icon() -> QIcon:
    icon_file = resources.files("war3_tool.resources.icons").joinpath("app.ico")
    return QIcon(str(icon_file))


def set_windows_app_user_model_id() -> None:
    if sys.platform != "win32":
        return

    try:
        windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except OSError:
        return


def acquire_single_instance_lock() -> QLockFile | None:
    lock_file = QLockFile(str(Path(gettempdir()) / SINGLE_INSTANCE_LOCK_NAME))
    lock_file.setStaleLockTime(30_000)
    if lock_file.tryLock(0):
        return lock_file
    return None


def main() -> int:
    configure_logging()
    set_windows_app_user_model_id()

    app = QApplication(sys.argv)
    app.setApplicationName("魔兽工具箱")
    app.setOrganizationName("war3_tool")

    instance_lock = acquire_single_instance_lock()
    if instance_lock is None:
        QMessageBox.information(None, "War3 Tool", "War3 Tool is already running.")
        return 0
    app.instance_lock = instance_lock

    app_icon = load_app_icon()
    app.setWindowIcon(app_icon)

    theme_manager = ThemeManager(app)
    theme_manager.apply()

    telemetry_service = UsageTelemetryService(
        UsageTelemetryClient(config.telemetry_server_base_url),
    )
    telemetry_service.start()
    app.aboutToQuit.connect(telemetry_service.stop)

    telemetry_timer = QTimer(app)
    telemetry_timer.setInterval(config.telemetry_heartbeat_interval_ms)
    telemetry_timer.timeout.connect(telemetry_service.heartbeat)
    telemetry_timer.start()
    app.telemetry_service = telemetry_service
    app.telemetry_timer = telemetry_timer

    window = MainWindow(discover_tools(), theme_manager)
    window.setWindowIcon(app_icon)
    window.resize(1120, 720)
    app.main_window = window
    window.show()

    return app.exec()
