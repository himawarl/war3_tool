from __future__ import annotations

from PySide6.QtWidgets import QLabel, QPushButton, QTextEdit, QVBoxLayout, QWidget


def create_panel() -> QWidget:
    panel = QWidget()
    panel.setObjectName("toolPanel")
    layout = QVBoxLayout(panel)
    layout.setSpacing(12)

    title = QLabel("示例工具")
    title.setObjectName("panelTitle")

    description = QLabel("新工具可以复制 src/war3_tool/tools/example 的结构。")
    description.setObjectName("panelDescription")
    description.setWordWrap(True)

    output = QTextEdit()
    output.setReadOnly(True)
    output.setPlaceholderText("工具输出区域")

    run_button = QPushButton("运行示例")
    run_button.clicked.connect(lambda: output.setPlainText("示例工具运行完成。"))

    layout.addWidget(title)
    layout.addWidget(description)
    layout.addWidget(output, 1)
    layout.addWidget(run_button)
    return panel
