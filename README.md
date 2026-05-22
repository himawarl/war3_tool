# War3 Tool

一个模块化 Python 桌面工具集。主程序提供窗口、导航和工具注册机制，每个子目录代表一个独立工具模块。

## 技术选择

- GUI：PySide6
- 项目布局：`src/` package layout
- 包管理：建议使用 `uv`
- 测试：pytest
- 格式化与检查：ruff
- 主题：默认深色，右上角可切换 Light/Dark，并保存选择

## 本地运行

```powershell
uv sync --extra dev
uv run war3-tool
```

也可以直接运行模块：

```powershell
uv run python -m war3_tool
```

## 新增工具

复制 `src/war3_tool/tools/example`，改成新的工具目录：

```text
src/war3_tool/tools/my_tool/
  __init__.py
  manifest.py
  panel.py
```

其中 `manifest.py` 负责工具元信息，`panel.py` 暴露 `create_panel()` 返回 PySide6 的 `QWidget`。

更多结构说明见 `docs/PROJECT_STRUCTURE.md`。
