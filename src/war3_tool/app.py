from __future__ import annotations

import sys
from ctypes import windll
from importlib import resources

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from war3_tool.core.logging import configure_logging
from war3_tool.core.registry import discover_tools
from war3_tool.core.theme import ThemeManager
from war3_tool.ui.main_window import MainWindow

APP_USER_MODEL_ID = "war3_tool.desktop.toolbox"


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


def main() -> int:
    configure_logging()
    set_windows_app_user_model_id()

    app = QApplication(sys.argv)
    app.setApplicationName("魔兽工具箱")
    app.setOrganizationName("war3_tool")

    app_icon = load_app_icon()
    app.setWindowIcon(app_icon)

    theme_manager = ThemeManager(app)
    theme_manager.apply()

    window = MainWindow(discover_tools(), theme_manager)
    window.setWindowIcon(app_icon)
    window.resize(1120, 720)
    window.show()

    return app.exec()
