from __future__ import annotations

import sys
from importlib import resources

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from war3_tool.core.logging import configure_logging
from war3_tool.core.registry import discover_tools
from war3_tool.core.theme import ThemeManager
from war3_tool.ui.main_window import MainWindow


def load_app_icon() -> QIcon:
    icon_file = resources.files("war3_tool.resources.icons").joinpath("app.ico")
    return QIcon(str(icon_file))


def main() -> int:
    configure_logging()

    app = QApplication(sys.argv)
    app.setApplicationName("魔兽工具箱")
    # app.setOrganizationName("war3_tool")
    app.setWindowIcon(load_app_icon())

    theme_manager = ThemeManager(app)
    theme_manager.apply()

    window = MainWindow(discover_tools(), theme_manager)
    window.resize(1120, 720)
    window.show()

    return app.exec()
