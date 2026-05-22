from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "src" / "war3_tool" / "tools"


def normalize_tool_id(raw_value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9_]+", "_", raw_value.strip().lower())
    value = re.sub(r"_+", "_", value).strip("_")
    if not value or value[0].isdigit():
        raise ValueError("tool_id 必须以字母或下划线开头，只能包含字母、数字、下划线。")
    return value


def create_tool(tool_id: str, title: str, description: str) -> Path:
    normalized_id = normalize_tool_id(tool_id)
    tool_dir = TOOLS_DIR / normalized_id
    if tool_dir.exists():
        raise FileExistsError(f"工具已存在: {tool_dir}")

    tool_dir.mkdir(parents=True)
    (tool_dir / "__init__.py").write_text(f'"""The {title} tool."""\n', encoding="utf-8")
    (tool_dir / "manifest.py").write_text(
        "\n".join(
            [
                "from war3_tool.core.tool import ToolManifest",
                "",
                "manifest = ToolManifest(",
                f'    id="{normalized_id}",',
                f'    title="{title}",',
                f'    description="{description}",',
                '    category="General",',
                "    order=100,",
                ")",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (tool_dir / "service.py").write_text(
        "\n".join(
            [
                "from __future__ import annotations",
                "",
                "",
                "def run() -> str:",
                f'    return "{title} 尚未实现。"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    (tool_dir / "panel.py").write_text(
        "\n".join(
            [
                "from __future__ import annotations",
                "",
                "from PySide6.QtWidgets import (",
                "    QLabel,",
                "    QPushButton,",
                "    QTextEdit,",
                "    QVBoxLayout,",
                "    QWidget,",
                ")",
                "",
                f"from war3_tool.tools.{normalized_id}.service import run",
                "",
                "",
                "def create_panel() -> QWidget:",
                "    panel = QWidget()",
                '    panel.setObjectName("toolPanel")',
                "    layout = QVBoxLayout(panel)",
                "    layout.setSpacing(12)",
                "",
                f'    title = QLabel("{title}")',
                '    title.setObjectName("panelTitle")',
                f'    description = QLabel("{description}")',
                '    description.setObjectName("panelDescription")',
                "    description.setWordWrap(True)",
                "",
                "    output = QTextEdit()",
                "    output.setReadOnly(True)",
                '    output.setPlaceholderText("工具输出区域")',
                "",
                '    run_button = QPushButton("运行")',
                "    run_button.clicked.connect(lambda: output.setPlainText(run()))",
                "",
                "    layout.addWidget(title)",
                "    layout.addWidget(description)",
                "    layout.addWidget(output, 1)",
                "    layout.addWidget(run_button)",
                "    return panel",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return tool_dir


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a War3 Tool module.")
    parser.add_argument("tool_id", help="工具目录名，例如 mpq_extract")
    parser.add_argument("title", help="工具显示名")
    parser.add_argument("--description", default="新工具模块。", help="工具描述")
    args = parser.parse_args()

    tool_dir = create_tool(args.tool_id, args.title, args.description)
    print(f"created: {tool_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
