from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from war3_tool.core.theme import ThemeManager, ThemeMode
from war3_tool.core.tool import ToolSpec
from war3_tool.ui.dialogs import show_error


class MainWindow(QMainWindow):
    def __init__(self, tools: list[ToolSpec], theme_manager: ThemeManager) -> None:
        super().__init__()
        self.setWindowTitle("魔兽工具箱")
        self._tools = tools
        self._theme_manager = theme_manager
        self._nav = QListWidget()
        self._stack = QStackedWidget()
        self._theme_toggle = QCheckBox("深色模式")

        self.setCentralWidget(self._build_layout())
        self._load_tools()

    def _build_layout(self) -> QWidget:
        root = QWidget()
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(16, 18, 12, 18)
        sidebar_layout.setSpacing(14)

        title = QLabel("魔兽工具箱")
        title.setObjectName("appTitle")
        # subtitle = QLabel("Desktop toolkit")
        # subtitle.setObjectName("appSubtitle")

        self._theme_toggle.setObjectName("themeToggle")
        self._theme_toggle.setChecked(self._theme_manager.mode == ThemeMode.DARK)
        self._theme_toggle.toggled.connect(self._theme_manager.toggle_dark)

        self._nav.setObjectName("toolNav")
        self._nav.currentRowChanged.connect(self._stack.setCurrentIndex)

        sidebar_layout.addWidget(title)
        # sidebar_layout.addWidget(subtitle)
        sidebar_layout.addWidget(self._nav, 1)

        content = QFrame()
        content.setObjectName("content")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(24, 24, 24, 24)
        content_layout.setSpacing(14)

        toolbar_layout = QHBoxLayout()
        toolbar_layout.setContentsMargins(0, 0, 0, 0)
        toolbar_layout.addStretch(1)
        toolbar_layout.addWidget(self._theme_toggle)

        content_layout.addLayout(toolbar_layout)
        content_layout.addWidget(self._stack)

        root_layout.addWidget(sidebar, 0)
        root_layout.addWidget(content, 1)
        return root

    def _load_tools(self) -> None:
        if not self._tools:
            self._stack.addWidget(_empty_state())
            return

        for tool in self._tools:
            item = QListWidgetItem(tool.manifest.title)
            item.setToolTip(tool.manifest.description)
            item.setData(Qt.ItemDataRole.UserRole, tool.manifest.id)
            self._nav.addItem(item)
            try:
                self._stack.addWidget(tool.create_panel())
            except Exception as exc:
                show_error(
                    self,
                    "工具加载失败",
                    f"{tool.manifest.title} 加载失败，详情已写入日志。",
                    exc,
                )
                self._stack.addWidget(_tool_error_state(tool.manifest.title))

        self._nav.setCurrentRow(0)


def _empty_state() -> QWidget:
    widget = QWidget()
    layout = QVBoxLayout(widget)
    label = QLabel("No tools found.")
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(label)
    return widget


def _tool_error_state(title: str) -> QWidget:
    widget = QWidget()
    widget.setObjectName("toolPanel")
    layout = QVBoxLayout(widget)
    label = QLabel(f"{title} 加载失败")
    label.setObjectName("panelTitle")
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(label)
    return widget
