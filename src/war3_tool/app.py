from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from war3_tool.core.registry import discover_tools
from war3_tool.core.theme import ThemeManager
from war3_tool.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("War3 Tool")
    app.setOrganizationName("war3_tool")

    theme_manager = ThemeManager(app)
    theme_manager.apply()

    window = MainWindow(discover_tools(), theme_manager)
    window.resize(1120, 720)
    window.show()

    return app.exec()
