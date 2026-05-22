# War3 Tool

一个模块化 Python 桌面工具集。主程序提供窗口、导航和工具注册机制，每个子目录代表一个独立工具模块。

## 技术选择

- GUI：PySide6
- 项目布局：`src/` package layout
- 包管理：建议使用 `uv`
- 测试：pytest
- 格式化与检查：ruff
- 主题：默认深色，右上角可切换 Light/Dark，并保存选择
- 图标：内置 red panda 风格应用图标

## 本地运行

```powershell
uv sync --extra dev
uv run war3-tool
```

也可以直接运行模块：

```powershell
uv run python -m war3_tool
```

日志默认写入用户目录：

```text
~/.war3_tool/logs/war3_tool.log
```

## 新增工具

推荐使用脚本生成新工具：

```powershell
uv run python scripts/new_tool.py mpq_extract "MPQ 解包工具" --description "解包和查看 MPQ 资源。"
```

也可以复制 `src/war3_tool/tools/example`，改成新的工具目录：

```text
src/war3_tool/tools/my_tool/
  __init__.py
  manifest.py
  panel.py
```

其中 `manifest.py` 负责工具元信息，`panel.py` 暴露 `create_panel()` 返回 PySide6 的 `QWidget`。

## 打包

```powershell
uv run pyinstaller packaging/pyinstaller/war3_tool.spec
```

更多结构说明见 `docs/PROJECT_STRUCTURE.md`。
